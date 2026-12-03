"""Primitivas criptográficas do núcleo NxBr.

Padrões adotados:
- Assinatura Digital: Ed25519 (RFC 8032) com separação explícita de domínio
- Hash e Cadeia de Integridade: SHA-256 (FIPS 180-4)
- Cifragem Autenticada do Cofre: AES-256-GCM (NIST SP 800-38D) com AAD
- Derivação de Chave a partir do PIN: Argon2id (RFC 9106)
- Serialização Canônica: JSON determinístico UTF-8 sem ponto flutuante
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from typing import Any

from argon2.low_level import Type as Argon2Type
from argon2.low_level import hash_secret_raw
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .exceptions import (
    AuthenticationError,
    CryptoError,
    ProtocolError,
    SignatureVerificationError,
    WeakPinError,
)

# Separação explícita de domínio para impedir reutilização cross-protocol de assinaturas
DOMAIN_CERT = b"NXBR:v1:CERT:"
DOMAIN_CRL = b"NXBR:v1:CRL:"
DOMAIN_LOAD = b"NXBR:v1:LOAD:"
DOMAIN_CHARGE = b"NXBR:v1:CHARGE:"
DOMAIN_PAY = b"NXBR:v1:PAY:"
DOMAIN_SYNC = b"NXBR:v1:SYNC:"
DOMAIN_API = b"NXBR:v1:API:"
DOMAIN_GENESIS = b"NXBR:v1:GENESIS:"
DOMAIN_CHAIN = b"NXBR:v1:CHAIN:"
DOMAIN_SHORT_CHARGE = b"NXBR:v1:SHORT:CHARGE:"
DOMAIN_SHORT_PAY = b"NXBR:v1:SHORT:PAY:"
DOMAIN_FRAUD = b"NXBR:v1:FRAUD:"
DOMAIN_ANCHOR = b"NXBR:v1:ANCHOR:"

# Alfabeto Base32 de 32 caracteres sem caracteres ambíguos (sem 0, O, 1, I)
SHORT_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
assert len(SHORT_CODE_ALPHABET) == 32

MAX_QR_PACKET_BYTES = 16_384
PIN_PATTERN = re.compile(r"^\d{6}$")

# PINs triviais bloqueados por política de segurança financeira
FORBIDDEN_WEAK_PINS = frozenset(
    {
        "000000",
        "111111",
        "222222",
        "333333",
        "444444",
        "555555",
        "666666",
        "777777",
        "888888",
        "999999",
        "123456",
        "654321",
        "012345",
        "543210",
        "121212",
        "123123",
        "112233",
        "001122",
    }
)


@dataclass(frozen=True)
class KdfParams:
    """Parâmetros Argon2id (OWASP / RFC 9106)."""

    time_cost: int = 3
    memory_cost: int = 65536  # 64 MiB
    parallelism: int = 2
    hash_len: int = 32


PRODUCTION_KDF = KdfParams(time_cost=3, memory_cost=65536, parallelism=2, hash_len=32)


def _validate_canonical_value(value: Any) -> None:
    """Impede tipos não determinísticos ou float em payloads financeiros assinados."""
    if value is None or isinstance(value, (bool, str)):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        raise ProtocolError(
            "Valores float são proibidos no protocolo NxBr; use inteiros em centavos."
        )
    if isinstance(value, list):
        for item in value:
            _validate_canonical_value(item)
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise ProtocolError("Chaves JSON canônicas devem ser strings.")
            _validate_canonical_value(v)
        return
    raise ProtocolError(f"Tipo não suportado em payload canônico: {type(value).__name__}")


def canonical_json(obj: Any) -> bytes:
    """Serializa objeto em JSON canônico determinístico UTF-8."""
    _validate_canonical_value(obj)
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def payload_hash_hex(domain: bytes, payload: Any) -> str:
    return sha256_hex(domain + canonical_json(payload))


def genesis_hash(wallet_id: str) -> str:
    """Hash inicial determinístico da cadeia local de uma carteira."""
    return sha256_hex(DOMAIN_GENESIS + wallet_id.encode("utf-8"))


def advance_chain_hash(prev_hash: str, event_type: str, event_hash: str) -> str:
    """Avança a cadeia de hashes encadeada (hash-chain imutável)."""
    material = f"{prev_hash}|{event_type}|{event_hash}".encode("utf-8")
    return sha256_hex(DOMAIN_CHAIN + material)


def generate_nonce_hex(num_bytes: int = 16) -> str:
    if num_bytes < 16:
        raise CryptoError("Nonce deve ter pelo menos 128 bits (16 bytes).")
    return secrets.token_hex(num_bytes)


def generate_ed25519_keypair() -> tuple[bytes, bytes]:
    """Gera par de chaves Ed25519 (seed privada 32B, chave pública 32B)."""
    priv = Ed25519PrivateKey.generate()
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return priv_raw, pub_raw


def public_key_from_private(private_key_bytes: bytes) -> bytes:
    if len(private_key_bytes) != 32:
        raise CryptoError("Chave privada Ed25519 deve ter exatamente 32 bytes.")
    priv = Ed25519PrivateKey.from_private_bytes(private_key_bytes)
    return priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def ed25519_sign(private_key_bytes: bytes, domain: bytes, payload: Any) -> str:
    """Assina payload canônico com separação de domínio em Ed25519 (hex 64 bytes)."""
    if len(private_key_bytes) != 32:
        raise CryptoError("Chave privada Ed25519 inválida.")
    priv = Ed25519PrivateKey.from_private_bytes(private_key_bytes)
    message = domain + canonical_json(payload)
    return priv.sign(message).hex()


def ed25519_verify(
    public_key_hex: str, domain: bytes, payload: Any, signature_hex: str
) -> None:
    """Valida assinatura Ed25519 com separação de domínio. Lança erro se inválida."""
    try:
        pub_bytes = bytes.fromhex(public_key_hex)
        sig_bytes = bytes.fromhex(signature_hex)
    except ValueError as exc:
        raise SignatureVerificationError("Formato hexadecimal inválido na chave ou assinatura.") from exc

    if len(pub_bytes) != 32 or len(sig_bytes) != 64:
        raise SignatureVerificationError("Tamanho inválido de chave pública ou assinatura Ed25519.")

    try:
        pub = Ed25519PublicKey.from_public_bytes(pub_bytes)
        message = domain + canonical_json(payload)
        pub.verify(sig_bytes, message)
    except InvalidSignature as exc:
        raise SignatureVerificationError("Assinatura digital Ed25519 inválida.") from exc
    except Exception as exc:
        raise SignatureVerificationError(f"Falha ao verificar assinatura Ed25519: {exc}") from exc


def derive_short_code(domain: bytes, payload: Any) -> str:
    """Deriva código curto determinístico de 8 caracteres (XXXX-XXXX) a partir de SHA-256.

    40 bits (5 bytes) codificados em 8 caracteres de alfabeto Base32 sem ambiguidade.
    Nunca substitui a assinatura digital; serve para conferência visual e busca local.
    """
    digest = sha256_bytes(domain + canonical_json(payload))
    value_40bit = int.from_bytes(digest[:5], "big")
    chars = []
    for shift in range(35, -1, -5):
        idx = (value_40bit >> shift) & 0x1F
        chars.append(SHORT_CODE_ALPHABET[idx])
    code = "".join(chars)
    return f"{code[:4]}-{code[4:]}"


def validate_pin_format(pin: str, *, enforce_strong: bool = True) -> None:
    """Valida o PIN de 6 dígitos conforme política de segurança."""
    if not isinstance(pin, str) or not PIN_PATTERN.fullmatch(pin):
        raise WeakPinError("O PIN deve conter exatamente 6 dígitos numéricos.")
    if enforce_strong and pin in FORBIDDEN_WEAK_PINS:
        raise WeakPinError(
            "PIN muito fraco: não utilize sequências óbvias ou dígitos repetidos."
        )


def derive_kek_argon2id(
    pin: str, salt: bytes, params: KdfParams = PRODUCTION_KDF
) -> bytes:
    """Deriva chave AES-256 (32 bytes) via Argon2id resistente a GPU/ASIC."""
    if len(salt) < 16:
        raise CryptoError("Salt do KDF deve ter pelo menos 128 bits.")
    return hash_secret_raw(
        secret=pin.encode("utf-8"),
        salt=salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_cost,
        parallelism=params.parallelism,
        hash_len=params.hash_len,
        type=Argon2Type.ID,
    )


def aes_gcm_encrypt(key: bytes, plaintext: bytes, aad: bytes) -> dict[str, str]:
    """Cifra com AES-256-GCM usando nonce CSPRNG de 96 bits e AAD obrigatório."""
    if len(key) != 32:
        raise CryptoError("Chave AES-256-GCM deve ter 32 bytes.")
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, plaintext, aad)
    return {
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        "ciphertext": base64.urlsafe_b64encode(ct).decode("ascii"),
    }


def aes_gcm_decrypt(key: bytes, blob: dict[str, str], aad: bytes) -> bytes:
    """Decifra e autentica blob AES-256-GCM. Lança AuthenticationError em caso de falha."""
    if len(key) != 32:
        raise CryptoError("Chave AES-256-GCM deve ter 32 bytes.")
    try:
        nonce = base64.urlsafe_b64decode(blob["nonce"].encode("ascii"))
        ct = base64.urlsafe_b64decode(blob["ciphertext"].encode("ascii"))
    except Exception as exc:
        raise AuthenticationError("Estrutura cifrada do cofre corrompida.") from exc

    if len(nonce) != 12:
        raise AuthenticationError("Nonce AES-GCM inválido.")
    try:
        return AESGCM(key).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise AuthenticationError(
            "PIN incorreto ou dados do cofre adulterados."
        ) from exc


def compute_hmac_hex(key: bytes, domain: bytes, payload: Any) -> str:
    return hmac.new(key, domain + canonical_json(payload), hashlib.sha256).hexdigest()


def constant_time_equals(a: str | bytes, b: str | bytes) -> bool:
    if isinstance(a, str):
        a = a.encode("utf-8")
    if isinstance(b, str):
        b = b.encode("utf-8")
    return hmac.compare_digest(a, b)


def zeroize(buffer: bytearray) -> None:
    """Sobrescreve buffer mutável na memória com zeros após uso sensível."""
    for i in range(len(buffer)):
        buffer[i] = 0


def encode_qr_packet(prefix: str, payload: dict[str, Any]) -> str:
    """Codifica Token 1 (NX1.) ou Token 2 (NX2.) em payload compacto Base64URL para QR."""
    raw = canonical_json(payload)
    if len(raw) > MAX_QR_PACKET_BYTES:
        raise ProtocolError("Payload excede o limite máximo permitido para QR Code.")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    return f"{prefix}.{b64}"


def decode_qr_packet(encoded: str, expected_prefix: str) -> dict[str, Any]:
    """Decodifica pacote QR (NX1./NX2.) ou JSON bruto com proteção contra DoS."""
    text = encoded.strip()
    if len(text.encode("utf-8")) > MAX_QR_PACKET_BYTES * 2:
        raise ProtocolError("Pacote QR excede limite seguro de tamanho.")

    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProtocolError("JSON inválido no pacote recebido.") from exc
        if not isinstance(data, dict):
            raise ProtocolError("Payload deve ser um objeto JSON.")
        return data

    parts = text.split(".", 1)
    if len(parts) != 2 or parts[0] != expected_prefix:
        raise ProtocolError(
            f"Prefixo de pacote inválido; esperado '{expected_prefix}.'."
        )
    b64 = parts[1]
    pad = "=" * ((4 - len(b64) % 4) % 4)
    try:
        raw = base64.urlsafe_b64decode((b64 + pad).encode("ascii"))
        if len(raw) > MAX_QR_PACKET_BYTES:
            raise ProtocolError("Payload decodificado excede limite máximo.")
        data = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ProtocolError("Falha ao decodificar pacote QR.") from exc

    if not isinstance(data, dict):
        raise ProtocolError("Payload QR decodificado não é um objeto válido.")
    return data
