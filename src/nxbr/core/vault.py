"""Cofre criptográfico local (AES-256-GCM + Argon2id) e Âncora Anti-Rollback.

Em dispositivos móveis de produção (Android/iOS), `MonotonicAnchor` e o material
de chave do `EncryptedKeyVault` conectam-se ao StrongBox/TEE e Secure Enclave.
"""

from __future__ import annotations

import json
import os
import secrets
import tempfile
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .crypto import (
    DOMAIN_ANCHOR,
    PRODUCTION_KDF,
    KdfParams,
    aes_gcm_decrypt,
    aes_gcm_encrypt,
    compute_hmac_hex,
    constant_time_equals,
    derive_kek_argon2id,
    ed25519_sign,
    generate_ed25519_keypair,
    validate_pin_format,
    zeroize,
)
from .exceptions import (
    AuthenticationError,
    CryptoError,
    RollbackDetectedError,
    VaultWipedError,
)


@dataclass
class AnchorState:
    wallet_id: str
    device_id: str
    highest_seq_counter: int = 0
    last_chain_head: str = ""
    wiped: bool = False
    updated_at: int = 0


class MonotonicAnchor(ABC):
    """Interface da âncora monotônica resistente a rollback de backup.

    Em produção: mapeada para contador monotônico de hardware (RPMB / TEE / Secure Enclave).
    """

    @abstractmethod
    def read_state(self) -> AnchorState:
        ...

    @abstractmethod
    def assert_not_rolled_back(self, seq_counter: int, chain_head: str) -> None:
        ...

    @abstractmethod
    def commit(self, seq_counter: int, chain_head: str) -> None:
        ...

    @abstractmethod
    def mark_wiped(self) -> None:
        ...


class InMemoryMonotonicAnchor(MonotonicAnchor):
    """Âncora monotônica em memória para testes e simulações isoladas."""

    def __init__(self, wallet_id: str, device_id: str, initial_chain_head: str) -> None:
        self._state = AnchorState(
            wallet_id=wallet_id,
            device_id=device_id,
            highest_seq_counter=0,
            last_chain_head=initial_chain_head,
            wiped=False,
            updated_at=int(time.time()),
        )

    def read_state(self) -> AnchorState:
        return AnchorState(**self._state.__dict__)

    def assert_not_rolled_back(self, seq_counter: int, chain_head: str) -> None:
        if self._state.wiped:
            raise VaultWipedError(
                "Cofre deste dispositivo foi destruído permanentemente; restauração de backup bloqueada."
            )
        if seq_counter < self._state.highest_seq_counter:
            raise RollbackDetectedError(
                f"Rollback detectado! Contador do estado ({seq_counter}) é menor que a "
                f"âncora monotônica ({self._state.highest_seq_counter})."
            )
        if (
            seq_counter == self._state.highest_seq_counter
            and self._state.last_chain_head
            and not constant_time_equals(chain_head, self._state.last_chain_head)
        ):
            raise RollbackDetectedError(
                "Rollback ou adulteração de histórico detectado: chain_head diverge da âncora selada."
            )

    def commit(self, seq_counter: int, chain_head: str) -> None:
        if self._state.wiped:
            raise VaultWipedError("Não é possível gravar em âncora de cofre destruído.")
        if seq_counter < self._state.highest_seq_counter:
            raise RollbackDetectedError("Tentativa de regressão no contador monotônico.")
        self._state.highest_seq_counter = seq_counter
        self._state.last_chain_head = chain_head
        self._state.updated_at = int(time.time())

    def mark_wiped(self) -> None:
        self._state.wiped = True
        self._state.updated_at = int(time.time())


class FileMonotonicAnchor(MonotonicAnchor):
    """Âncora monotônica persistida fora do arquivo da carteira com selo HMAC-SHA256."""

    def __init__(
        self,
        anchor_path: Path,
        wallet_id: str,
        device_id: str,
        initial_chain_head: str,
        seal_key: bytes,
    ) -> None:
        if len(seal_key) != 32:
            raise CryptoError("Chave de selo da âncora deve ter 32 bytes.")
        self._path = Path(anchor_path)
        self._wallet_id = wallet_id
        self._device_id = device_id
        self._seal_key = seal_key
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._write_sealed(
                AnchorState(
                    wallet_id=wallet_id,
                    device_id=device_id,
                    highest_seq_counter=0,
                    last_chain_head=initial_chain_head,
                    wiped=False,
                    updated_at=int(time.time()),
                )
            )

    def _payload(self, state: AnchorState) -> dict[str, Any]:
        return {
            "wallet_id": state.wallet_id,
            "device_id": state.device_id,
            "highest_seq_counter": state.highest_seq_counter,
            "last_chain_head": state.last_chain_head,
            "wiped": state.wiped,
            "updated_at": state.updated_at,
        }

    def _write_sealed(self, state: AnchorState) -> None:
        body = self._payload(state)
        mac = compute_hmac_hex(self._seal_key, DOMAIN_ANCHOR, body)
        envelope = {"state": body, "mac": mac}
        # Escrita atômica via arquivo temporário + os.replace
        fd, tmp_name = tempfile.mkstemp(dir=str(self._path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(envelope, handle, sort_keys=True, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def read_state(self) -> AnchorState:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            body = raw["state"]
            mac = raw["mac"]
        except Exception as exc:
            raise RollbackDetectedError("Arquivo de âncora monotônica ausente ou corrompido.") from exc

        expected_mac = compute_hmac_hex(self._seal_key, DOMAIN_ANCHOR, body)
        if not constant_time_equals(expected_mac, mac):
            raise RollbackDetectedError("Violação de integridade detectada na âncora monotônica!")

        if body["wallet_id"] != self._wallet_id or body["device_id"] != self._device_id:
            raise RollbackDetectedError("Âncora monotônica pertence a outro dispositivo/carteira.")

        return AnchorState(**body)

    def assert_not_rolled_back(self, seq_counter: int, chain_head: str) -> None:
        state = self.read_state()
        if state.wiped:
            raise VaultWipedError(
                "Cofre deste dispositivo foi destruído permanentemente; restauração de backup bloqueada."
            )
        if seq_counter < state.highest_seq_counter:
            raise RollbackDetectedError(
                f"Rollback de backup bloqueado! Estado ({seq_counter}) < âncora ({state.highest_seq_counter})."
            )
        if (
            seq_counter == state.highest_seq_counter
            and state.last_chain_head
            and not constant_time_equals(chain_head, state.last_chain_head)
        ):
            raise RollbackDetectedError(
                "Rollback ou adulteração de ledger bloqueado: chain_head diverge da âncora."
            )

    def commit(self, seq_counter: int, chain_head: str) -> None:
        state = self.read_state()
        if state.wiped:
            raise VaultWipedError("Não é possível gravar em âncora destruída.")
        if seq_counter < state.highest_seq_counter:
            raise RollbackDetectedError("Tentativa de regressão no contador monotônico.")
        state.highest_seq_counter = seq_counter
        state.last_chain_head = chain_head
        state.updated_at = int(time.time())
        self._write_sealed(state)

    def mark_wiped(self) -> None:
        state = self.read_state()
        state.wiped = True
        state.updated_at = int(time.time())
        self._write_sealed(state)


class EncryptedKeyVault:
    """Cofre criptográfico da chave privada Ed25519 protegido por PIN (Argon2id + AES-256-GCM).

    Invariantes de segurança:
    - A chave privada NUNCA é mantida decifrada em atributos da classe.
    - AAD amarra o ciphertext ao par (wallet_id, device_id), impedindo transplante entre aparelhos.
    - 5 tentativas consecutivas de PIN incorreto destroem permanentemente o cofre (zeroization).
    """

    MAX_FAILED_ATTEMPTS = 5

    def __init__(
        self,
        *,
        wallet_id: str,
        device_id: str,
        public_key_hex: str,
        salt_hex: str,
        encrypted_privkey: dict[str, str] | None,
        kdf_params: KdfParams = PRODUCTION_KDF,
        failed_pin_attempts: int = 0,
        wiped: bool = False,
        anchor: MonotonicAnchor | None = None,
    ) -> None:
        self.wallet_id = wallet_id
        self.device_id = device_id
        self.public_key_hex = public_key_hex
        self.salt_hex = salt_hex
        self._encrypted_privkey = encrypted_privkey
        self.kdf_params = kdf_params
        self.failed_pin_attempts = failed_pin_attempts
        self.wiped = wiped
        self._anchor = anchor

    @classmethod
    def create(
        cls,
        *,
        wallet_id: str,
        device_id: str,
        pin: str,
        kdf_params: KdfParams = PRODUCTION_KDF,
        anchor: MonotonicAnchor | None = None,
        enforce_strong_pin: bool = True,
    ) -> "EncryptedKeyVault":
        """Gera novo par Ed25519 e sela a chave privada sob o PIN do usuário."""
        validate_pin_format(pin, enforce_strong=enforce_strong_pin)
        priv_raw, pub_raw = generate_ed25519_keypair()
        priv_buf = bytearray(priv_raw)
        salt = secrets.token_bytes(32)
        kek_buf = bytearray(derive_kek_argon2id(pin, salt, kdf_params))
        try:
            aad = cls._build_aad(wallet_id, device_id)
            blob = aes_gcm_encrypt(bytes(kek_buf), bytes(priv_buf), aad)
            return cls(
                wallet_id=wallet_id,
                device_id=device_id,
                public_key_hex=pub_raw.hex(),
                salt_hex=salt.hex(),
                encrypted_privkey=blob,
                kdf_params=kdf_params,
                failed_pin_attempts=0,
                wiped=False,
                anchor=anchor,
            )
        finally:
            zeroize(priv_buf)
            zeroize(kek_buf)

    @staticmethod
    def _build_aad(wallet_id: str, device_id: str) -> bytes:
        return f"NXBR:VAULT:v1|{wallet_id}|{device_id}".encode("utf-8")

    def attach_anchor(self, anchor: MonotonicAnchor) -> None:
        self._anchor = anchor

    def _wipe_now(self) -> None:
        self._encrypted_privkey = None
        self.wiped = True
        if self._anchor is not None:
            self._anchor.mark_wiped()

    def _unlock_private_key(self, pin: str) -> bytearray:
        if self.wiped or self._encrypted_privkey is None:
            raise VaultWipedError(
                "Cofre local destruído por segurança. Realize recuperação de identidade online."
            )
        if self._anchor is not None and self._anchor.read_state().wiped:
            self._wipe_now()
            raise VaultWipedError(
                "Cofre bloqueado permanentemente pela âncora do dispositivo."
            )

        salt = bytes.fromhex(self.salt_hex)
        kek_buf = bytearray(derive_kek_argon2id(pin, salt, self.kdf_params))
        try:
            aad = self._build_aad(self.wallet_id, self.device_id)
            raw_priv = aes_gcm_decrypt(bytes(kek_buf), self._encrypted_privkey, aad)
            self.failed_pin_attempts = 0
            return bytearray(raw_priv)
        except AuthenticationError:
            self.failed_pin_attempts += 1
            remaining = self.MAX_FAILED_ATTEMPTS - self.failed_pin_attempts
            if remaining <= 0:
                self._wipe_now()
                raise VaultWipedError(
                    "Limite de 5 tentativas de PIN atingido! Chave privada apagada (zeroization)."
                )
            raise AuthenticationError(
                f"PIN incorreto. Restam {remaining} tentativa(s) antes da autodestruição do cofre."
            )
        finally:
            zeroize(kek_buf)

    def sign_with_pin(self, pin: str, domain: bytes, payload: Any) -> str:
        """Decifra efemeramente a chave privada, assina e zera a memória imediatamente."""
        priv_buf = self._unlock_private_key(pin)
        try:
            return ed25519_sign(bytes(priv_buf), domain, payload)
        finally:
            zeroize(priv_buf)

    def change_pin(
        self, old_pin: str, new_pin: str, *, enforce_strong_pin: bool = True
    ) -> None:
        validate_pin_format(new_pin, enforce_strong=enforce_strong_pin)
        priv_buf = self._unlock_private_key(old_pin)
        new_salt = secrets.token_bytes(32)
        new_kek = bytearray(derive_kek_argon2id(new_pin, new_salt, self.kdf_params))
        try:
            aad = self._build_aad(self.wallet_id, self.device_id)
            self._encrypted_privkey = aes_gcm_encrypt(bytes(new_kek), bytes(priv_buf), aad)
            self.salt_hex = new_salt.hex()
            self.failed_pin_attempts = 0
        finally:
            zeroize(priv_buf)
            zeroize(new_kek)

    def to_dict(self) -> dict[str, Any]:
        return {
            "wallet_id": self.wallet_id,
            "device_id": self.device_id,
            "public_key_hex": self.public_key_hex,
            "salt_hex": self.salt_hex,
            "encrypted_privkey": self._encrypted_privkey,
            "kdf_params": {
                "time_cost": self.kdf_params.time_cost,
                "memory_cost": self.kdf_params.memory_cost,
                "parallelism": self.kdf_params.parallelism,
                "hash_len": self.kdf_params.hash_len,
            },
            "failed_pin_attempts": self.failed_pin_attempts,
            "wiped": self.wiped,
        }

    @classmethod
    def from_dict(
        cls, data: dict[str, Any], anchor: MonotonicAnchor | None = None
    ) -> "EncryptedKeyVault":
        kp = data["kdf_params"]
        return cls(
            wallet_id=data["wallet_id"],
            device_id=data["device_id"],
            public_key_hex=data["public_key_hex"],
            salt_hex=data["salt_hex"],
            encrypted_privkey=data["encrypted_privkey"],
            kdf_params=KdfParams(
                time_cost=kp["time_cost"],
                memory_cost=kp["memory_cost"],
                parallelism=kp["parallelism"],
                hash_len=kp["hash_len"],
            ),
            failed_pin_attempts=data.get("failed_pin_attempts", 0),
            wiped=data.get("wiped", False),
            anchor=anchor,
        )
