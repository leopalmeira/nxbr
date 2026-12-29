"""Serviço Central NxBr: PKI, Pix On/Off-Ramp, Conciliação Forense, Anti-Fraude e Roubo."""

from __future__ import annotations

import base64
import json
import hashlib
import hmac
import os
import re
import secrets
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from argon2.low_level import Type as Argon2Type, hash_secret_raw
from typing import Any

from ..core.crypto import (
    DOMAIN_API,
    constant_time_equals,
    ed25519_verify,
    ed25519_sign,
    sha256_hex,
)
from ..core.exceptions import (
    AccountFrozenError,
    AuthenticationError,
    DoubleSpendError,
    InsufficientFundsError,
    ProtocolError,
    ReplayAttackError,
    RevokedDeviceError,
)
from ..core.models import (
    FraudProof,
    LoadVoucher,
    OfflinePolicyLimits,
    PaymentToken,
    RevokedEntry,
    SignedCRL,
    SyncEnvelope,
    WalletCertificate,
)
from ..core.protocol import verify_payment_token, verify_sync_envelope
from .database import NxBrDatabase
from .security import RootCA

WITHDRAW_FEE_BPS = 0  # A NxBr não cobra tarifa própria de saque.


class NxBrServerService:
    """Motor central do servidor NxBr com conciliação criptográfica e detecção forense."""

    def __init__(
        self,
        db: NxBrDatabase | None = None,
        *,
        ca: RootCA | None = None,
        quarantine_seconds: int = 259_200,  # 72 horas padrão de quarentena em caso de roubo
    ) -> None:
        self.db = db or NxBrDatabase(":memory:")
        self.quarantine_seconds = quarantine_seconds
        self.ca = self._load_or_init_ca(ca)
        self._ensure_initial_crl()

    @staticmethod
    def _ca_encryption_key() -> bytes | None:
        raw = os.environ.get("NXBR_CA_ENCRYPTION_KEY", "").strip()
        if not raw:
            return None
        try:
            key = bytes.fromhex(raw)
        except ValueError as exc:
            raise RuntimeError("NXBR_CA_ENCRYPTION_KEY deve ser uma chave hexadecimal de 64 caracteres.") from exc
        if len(key) != 32:
            raise RuntimeError("NXBR_CA_ENCRYPTION_KEY deve conter exatamente 32 bytes (64 caracteres hex).")
        return key

    @classmethod
    def _seal_ca_key(cls, private_key: bytes, key: bytes) -> str:
        nonce = secrets.token_bytes(12)
        ciphertext = AESGCM(key).encrypt(nonce, private_key, b"NXBR:ROOT_CA:V1")
        return "enc:v1:" + base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")

    @classmethod
    def _unseal_ca_key(cls, stored: str, key: bytes) -> bytes:
        try:
            payload = base64.urlsafe_b64decode(stored.removeprefix("enc:v1:"))
            return AESGCM(key).decrypt(payload[:12], payload[12:], b"NXBR:ROOT_CA:V1")
        except Exception as exc:
            raise RuntimeError("Não foi possível abrir a chave Root CA. Verifique NXBR_CA_ENCRYPTION_KEY; inicialização bloqueada.") from exc

    def _load_or_init_ca(self, ca: RootCA | None) -> RootCA:
        encryption_key = self._ca_encryption_key()
        persistent = self.db.db_path != ":memory:"
        if persistent and encryption_key is None:
            raise RuntimeError(
                "Banco persistente bloqueado: configure NXBR_CA_ENCRYPTION_KEY (32 bytes em hexadecimal). "
                "A chave privada Root CA não será gravada em texto puro."
            )
        with self.db._lock:
            row = self.db.conn.execute("SELECT * FROM ca_state WHERE id = 1").fetchone()
            if row is not None:
                if ca is not None:
                    return ca
                stored = row["private_key_hex"]
                if stored.startswith("enc:v1:"):
                    if encryption_key is None:
                        raise RuntimeError("NXBR_CA_ENCRYPTION_KEY é obrigatória para abrir a Root CA.")
                    private_key = self._unseal_ca_key(stored, encryption_key)
                else:
                    # Migra o formato legado em texto puro assim que a chave de proteção for configurada.
                    private_key = bytes.fromhex(stored)
                    if encryption_key is not None:
                        self.db.conn.execute(
                            "UPDATE ca_state SET private_key_hex = ? WHERE id = 1",
                            (self._seal_ca_key(private_key, encryption_key),),
                        )
                        self.db.conn.commit()
                return RootCA(private_key)
            instance = ca or RootCA()
            stored_key = (
                self._seal_ca_key(bytes.fromhex(instance.private_key_hex_for_sealed_storage), encryption_key)
                if encryption_key is not None
                else instance.private_key_hex_for_sealed_storage
            )
            self.db.conn.execute(
                "INSERT OR REPLACE INTO ca_state (id, public_key_hex, private_key_hex, created_at) VALUES (1, ?, ?, ?)",
                (instance.public_key_hex, stored_key, int(time.time())),
            )
            self.db.conn.commit()
            return instance

    def _ensure_initial_crl(self) -> None:
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT crl_json FROM crl_history ORDER BY crl_version DESC LIMIT 1"
            ).fetchone()
            if row is None:
                crl = self.ca.sign_crl(crl_version=1, revoked=[])
                self.db.conn.execute(
                    "INSERT INTO crl_history (crl_version, crl_json, issued_at) VALUES (?, ?, ?)",
                    (crl.crl_version, crl.model_dump_json(), crl.issued_at),
                )
                self.db.conn.commit()

    def get_latest_crl(self) -> SignedCRL:
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT crl_json FROM crl_history ORDER BY crl_version DESC LIMIT 1"
            ).fetchone()
            assert row is not None
            return SignedCRL.model_validate_json(row["crl_json"])

    def _rebuild_and_bump_crl(self, *, now: int | None = None) -> SignedCRL:
        ts = int(time.time()) if now is None else int(now)
        cur = self.get_latest_crl()
        rows = self.db.conn.execute(
            """
            SELECT cert_serial, wallet_id, device_id, revoked_at, revoke_reason
            FROM certificates WHERE revoked = 1 ORDER BY revoked_at ASC
            """
        ).fetchall()
        entries = [
            RevokedEntry(
                cert_serial=r["cert_serial"],
                wallet_id=r["wallet_id"],
                device_id=r["device_id"],
                revoked_at=r["revoked_at"],
                reason=r["revoke_reason"],
            )
            for r in rows
        ]
        new_crl = self.ca.sign_crl(
            crl_version=cur.crl_version + 1, revoked=entries, now=ts
        )
        self.db.conn.execute(
            "INSERT INTO crl_history (crl_version, crl_json, issued_at) VALUES (?, ?, ?)",
            (new_crl.crl_version, new_crl.model_dump_json(), ts),
        )
        return new_crl

    # ------------------------------------------------------------------
    # NXBR VISUAL — saldo portador associado à identidade visual de um objeto
    # ------------------------------------------------------------------
    @staticmethod
    def _visual_payload_hash(image_b64: str) -> str:
        return sha256_hex(image_b64.encode("utf-8"))

    def _verify_visual_request(
        self, *, wallet_id: str, action: str, payload: dict[str, Any],
        signature_hex: str, timestamp: int, now: int,
    ) -> None:
        if abs(now - timestamp) > 300:
            raise AuthenticationError("Solicitação visual expirada; atualize a fotografia e tente novamente.")
        row = self.db.conn.execute(
            "SELECT active_public_key, status FROM wallets WHERE wallet_id = ?", (wallet_id,)
        ).fetchone()
        if row is None or row["status"] != "ACTIVE":
            raise AuthenticationError("Carteira inexistente, revogada ou indisponível.")
        if payload.get("action") != action or payload.get("wallet_id") != wallet_id:
            raise AuthenticationError("Assinatura visual não corresponde à operação.")
        ed25519_verify(row["active_public_key"], DOMAIN_API, payload, signature_hex)

    def _visual_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {
            **payload,
            "signature_hex": ed25519_sign(self.ca._private_key, DOMAIN_API, payload),
        }

    def create_visual_object(
        self, *, wallet_id: str, amount_cents: int, image_b64: str,
        points: list[dict], nonce: str, timestamp: int, signature_hex: str,
        now: int | None = None,
    ) -> dict[str, Any]:
        from .visual import decode_image, extract_fingerprint, match_fingerprint

        ts = int(time.time()) if now is None else int(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or not 0 < amount_cents <= 10_000_000:
            raise ProtocolError("Informe um valor entre R$ 0,01 e R$ 100.000,00.")
        if not re.fullmatch(r"[0-9a-f]{32,64}", nonce):
            raise ProtocolError("Nonce visual inválido.")
        if not re.fullmatch(r"[0-9a-f]{128}", signature_hex):
            raise ProtocolError("Assinatura visual inválida.")
        if not isinstance(points, list) or len(points) != 5:
            raise ProtocolError("São obrigatórios cinco pontos de referência.")
        image_hash = self._visual_payload_hash(image_b64)
        payload = {
            "action": "VISUAL_CREATE", "wallet_id": wallet_id,
            "amount_cents": amount_cents, "image_hash": image_hash,
            "points": points, "nonce": nonce, "timestamp": timestamp,
        }
        # Extração ocorre antes da transação; nenhum saldo é alterado se a foto falhar.
        try:
            image = decode_image(image_b64)
            fingerprint = extract_fingerprint(image, points)
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc

        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(
                    wallet_id=wallet_id, action="VISUAL_CREATE", payload=payload,
                    signature_hex=signature_hex, timestamp=timestamp, now=ts,
                )
                self.db.conn.execute(
                    "INSERT INTO visual_api_nonces (nonce, wallet_id, action, created_at) VALUES (?, ?, ?, ?)",
                    (nonce, wallet_id, "VISUAL_CREATE", ts),
                )
                wallet = self.db.conn.execute(
                    "SELECT server_balance_cents FROM wallets WHERE wallet_id = ?", (wallet_id,)
                ).fetchone()
                total_debit = amount_cents  # moeda visual sem taxa
                if wallet is None or wallet["server_balance_cents"] < total_debit:
                    raise InsufficientFundsError("Saldo confirmado insuficiente para reservar esse valor.")
                existing_objects = self.db.conn.execute(
                    "SELECT fingerprint_json FROM visual_objects WHERE status = 'ACTIVE' AND balance_cents > 0 LIMIT 1000"
                ).fetchall()
                for existing in existing_objects:
                    try:
                        existing_fingerprint = json.loads(existing["fingerprint_json"])
                    except Exception as exc:
                        raise ProtocolError("Existe uma identidade visual legada que precisa ser resgatada antes de criar novas moedas.") from exc
                    if existing_fingerprint.get("version") != 2:
                        raise ProtocolError("Existe uma moeda visual legada sem pontos de cadastro verificáveis. O titular deve resgatar seu saldo antes de criar novas moedas.")
                    try:
                        duplicate, _anchors, _features = match_fingerprint(existing_fingerprint, image)
                    except Exception:
                        duplicate = False
                    if duplicate:
                        raise ProtocolError("Este papel/objeto já possui uma identidade visual ativa. Não crie uma segunda reserva para a mesma peça.")
                object_id = "NVO-" + secrets.token_hex(12).upper()
                self.db.conn.execute(
                    """INSERT INTO visual_objects
                       (object_id, creator_wallet_id, balance_cents, status, fingerprint_json, image_b64, created_at, updated_at)
                       VALUES (?, ?, ?, 'ACTIVE', ?, ?, ?, ?)""",
                    (object_id, wallet_id, amount_cents, json.dumps(fingerprint, separators=(",", ":")), image_b64, ts, ts),
                )
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents = server_balance_cents - ? WHERE wallet_id = ?",
                    (total_debit, wallet_id),
                )
                self.db.append_audit(
                    event_type="VISUAL_VALUE_RESERVED", wallet_id=wallet_id,
                    ref_id=object_id, amount_cents=amount_cents,
                    details={"point_count": 5, "fingerprint_version": 1}, now=ts,
                )
                receipt_payload = {
                    "kind": "VISUAL_RESERVE", "receipt_id": "vrc_" + secrets.token_hex(12),
                    "object_id": object_id, "wallet_id": wallet_id,
                    "amount_cents": total_debit, "reserved_cents": amount_cents,
                    "fee_cents": 0, "remaining_cents": amount_cents, "issued_at": ts,
                }
                receipt = self._visual_receipt(receipt_payload)
                self.db.conn.commit()
                return {"status": "RESERVED", "object_id": object_id,
                        "balance_cents": amount_cents, "receipt": receipt}
            except Exception:
                self.db.conn.rollback()
                raise

    @staticmethod
    def _visual_pin_hash(pin: str, salt: bytes) -> bytes:
        return hash_secret_raw(
            secret=pin.encode("ascii"), salt=salt, time_cost=3,
            memory_cost=65_536, parallelism=1, hash_len=32, type=Argon2Type.ID,
        )

    def set_visual_payment_pin(
        self, *, wallet_id: str, pin: str, nonce: str, timestamp: int,
        signature_hex: str, now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if not re.fullmatch(r"\d{6}", pin):
            raise ProtocolError("A senha de pagamento deve conter seis dígitos.")
        if not re.fullmatch(r"[0-9a-f]{32,64}", nonce):
            raise ProtocolError("Nonce da senha de pagamento inválido.")
        payload = {"action": "VISUAL_PIN_SET", "wallet_id": wallet_id,
                   "pin": pin, "nonce": nonce, "timestamp": timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id, action="VISUAL_PIN_SET",
                    payload=payload, signature_hex=signature_hex, timestamp=timestamp, now=ts)
                self.db.conn.execute(
                    "INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",
                    (nonce, wallet_id, "VISUAL_PIN_SET", ts))
                exists = self.db.conn.execute(
                    "SELECT 1 FROM visual_payment_pins WHERE wallet_id=?", (wallet_id,)).fetchone()
                if exists:
                    raise ProtocolError("Senha de pagamento já cadastrada. A troca exige o PIN atual.")
                salt = secrets.token_bytes(16)
                digest = self._visual_pin_hash(pin, salt)
                self.db.conn.execute(
                    """INSERT INTO visual_payment_pins
                       (wallet_id,pin_salt,pin_hash,failed_attempts,locked_until,created_at,updated_at)
                       VALUES (?,?,?,0,0,?,?)""",
                    (wallet_id, salt, digest, ts, ts))
                self.db.append_audit(event_type="VISUAL_PAYMENT_PIN_CREATED",
                    wallet_id=wallet_id, ref_id=wallet_id, amount_cents=0,
                    details={"algorithm":"Argon2id","time_cost":3,"memory_kib":65536,"parallelism":1}, now=ts)
                self.db.conn.commit()
                return {"status":"PIN_CONFIGURED","wallet_id":wallet_id}
            except Exception:
                self.db.conn.rollback()
                raise

    def create_visual_payment_request(
        self, *, seller_wallet_id: str, amount_cents: int, image_b64: str,
        nonce: str, timestamp: int, signature_hex: str, now: int | None = None,
    ) -> dict[str, Any]:
        from .visual import decode_image, match_fingerprint
        ts = int(time.time()) if now is None else int(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or not 0 < amount_cents <= 10_000_000:
            raise ProtocolError("Informe um valor entre R$ 0,01 e R$ 100.000,00.")
        if not re.fullmatch(r"[0-9a-f]{32,64}", nonce):
            raise ProtocolError("Nonce do pedido visual inválido.")
        if not re.fullmatch(r"[0-9a-f]{128}", signature_hex):
            raise ProtocolError("Assinatura do vendedor inválida.")
        try:
            image = decode_image(image_b64)
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc
        image_hash = self._visual_payload_hash(image_b64)
        payload = {"action":"VISUAL_PAYMENT_REQUEST","wallet_id":seller_wallet_id,
                   "amount_cents":amount_cents,"image_hash":image_hash,
                   "nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=seller_wallet_id, action="VISUAL_PAYMENT_REQUEST",
                    payload=payload, signature_hex=signature_hex, timestamp=timestamp, now=ts)
                self.db.conn.execute(
                    "INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",
                    (nonce,seller_wallet_id,"VISUAL_PAYMENT_REQUEST",ts))
                rows = self.db.conn.execute(
                    """SELECT vo.object_id,vo.creator_wallet_id,vo.balance_cents,vo.fingerprint_json,
                              w.holder_name AS buyer_name
                       FROM visual_objects vo JOIN wallets w ON w.wallet_id=vo.creator_wallet_id
                       WHERE vo.status='ACTIVE' AND vo.balance_cents>0"""
                ).fetchall()
                matches=[]
                for row in rows:
                    try:
                        ok, anchors, features = match_fingerprint(json.loads(row["fingerprint_json"]), image)
                    except Exception:
                        continue
                    if ok:
                        matches.append((row,anchors,features))
                if len(matches) != 1:
                    raise ProtocolError("Objeto não reconhecido de forma inequívoca. Nenhum pedido foi criado.")
                row,anchors,features=matches[0]
                if row["creator_wallet_id"] == seller_wallet_id:
                    raise ProtocolError("O titular do objeto não pode cobrar a si próprio.")
                if int(row["balance_cents"]) < amount_cents:
                    raise InsufficientFundsError("Saldo disponível no objeto insuficiente.")
                request_id="NVP-"+secrets.token_hex(16).upper()
                expires=ts+120
                self.db.conn.execute(
                    """INSERT INTO visual_payment_requests
                       (request_id,object_id,buyer_wallet_id,seller_wallet_id,amount_cents,
                        anchors_matched,features_matched,status,created_at,expires_at)
                       VALUES (?,?,?,?,?,?,?,'PENDING',?,?)""",
                    (request_id,row["object_id"],row["creator_wallet_id"],seller_wallet_id,
                     amount_cents,anchors,features,ts,expires))
                self.db.append_audit(event_type="VISUAL_PAYMENT_REQUESTED",
                    wallet_id=seller_wallet_id,ref_id=request_id,amount_cents=amount_cents,
                    details={"object_id":row["object_id"],"buyer_wallet_id":row["creator_wallet_id"],
                             "expires_at":expires},now=ts)
                self.db.conn.commit()
                return {"status":"PENDING_APPROVAL","request_id":request_id,
                        "expires_at":expires,"amount_cents":amount_cents,
                        "buyer_name":row["buyer_name"]}
            except Exception:
                self.db.conn.rollback()
                raise

    def list_visual_payment_requests(self, *, buyer_wallet_id: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        with self.db._lock:
            self.db.conn.execute(
                "UPDATE visual_payment_requests SET status='EXPIRED' WHERE buyer_wallet_id=? AND status='PENDING' AND expires_at<=?",
                (buyer_wallet_id,ts))
            self.db.conn.commit()
            rows=self.db.conn.execute(
                """SELECT r.request_id,r.object_id,r.seller_wallet_id,r.amount_cents,
                          r.created_at,r.expires_at,w.holder_name AS seller_name
                   FROM visual_payment_requests r JOIN wallets w ON w.wallet_id=r.seller_wallet_id
                   WHERE r.buyer_wallet_id=? AND r.status='PENDING' AND r.expires_at>?
                   ORDER BY r.created_at DESC LIMIT 20""",(buyer_wallet_id,ts)).fetchall()
            return {"requests":[dict(row) for row in rows]}

    def get_visual_payment_request_status(self, *, request_id: str, wallet_id: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        with self.db._lock:
            row=self.db.conn.execute(
                """SELECT request_id,buyer_wallet_id,seller_wallet_id,amount_cents,status,
                          created_at,expires_at,transaction_id,buyer_receipt_json,seller_receipt_json
                   FROM visual_payment_requests WHERE request_id=?""",(request_id,)).fetchone()
            if row is None or wallet_id not in (row["buyer_wallet_id"],row["seller_wallet_id"]):
                raise AuthenticationError("Pedido inexistente ou não pertence à carteira autenticada.")
            if row["status"]=="PENDING" and int(row["expires_at"])<=ts:
                self.db.conn.execute("UPDATE visual_payment_requests SET status='EXPIRED' WHERE request_id=? AND status='PENDING'",(request_id,))
                self.db.conn.commit()
                row=self.db.conn.execute(
                    """SELECT request_id,buyer_wallet_id,seller_wallet_id,amount_cents,status,
                              created_at,expires_at,transaction_id,buyer_receipt_json,seller_receipt_json
                       FROM visual_payment_requests WHERE request_id=?""",(request_id,)).fetchone()
            result={"request_id":request_id,"status":row["status"],
                    "amount_cents":int(row["amount_cents"]),"expires_at":int(row["expires_at"]),
                    "transaction_id":row["transaction_id"]}
            if row["status"]=="APPROVED":
                receipt_json=row["seller_receipt_json"] if wallet_id==row["seller_wallet_id"] else row["buyer_receipt_json"]
                if receipt_json:
                    result["receipt"]=json.loads(receipt_json)
            return result

    def approve_visual_payment(
        self, *, buyer_wallet_id: str, request_id: str, pin: str, nonce: str,
        timestamp: int, signature_hex: str, now: int | None = None,
    ) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        if not re.fullmatch(r"\d{6}",pin):
            raise AuthenticationError("Senha de pagamento inválida.")
        if not re.fullmatch(r"[0-9a-f]{32,64}",nonce) or not re.fullmatch(r"[0-9a-f]{128}",signature_hex):
            raise AuthenticationError("Nonce ou assinatura da aprovação inválidos.")
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                request=self.db.conn.execute(
                    "SELECT * FROM visual_payment_requests WHERE request_id=?",(request_id,)).fetchone()
                if request is None or request["buyer_wallet_id"] != buyer_wallet_id:
                    raise AuthenticationError("Pedido inexistente ou pertencente a outra carteira.")
                if request["status"] != "PENDING":
                    raise ReplayAttackError("Pedido já utilizado, cancelado ou expirado.")
                if int(request["expires_at"]) <= ts:
                    self.db.conn.execute(
                        "UPDATE visual_payment_requests SET status='EXPIRED' WHERE request_id=?",(request_id,))
                    self.db.conn.commit()
                    raise ProtocolError("Pedido expirado. Solicite uma nova cobrança.")
                pin_row=self.db.conn.execute(
                    "SELECT * FROM visual_payment_pins WHERE wallet_id=?",(buyer_wallet_id,)).fetchone()
                if pin_row is None:
                    raise AuthenticationError("Cadastre uma senha de pagamento separada antes de aprovar.")
                if int(pin_row["locked_until"] or 0)>ts:
                    raise AuthenticationError("Senha de pagamento bloqueada temporariamente.")
                supplied=self._visual_pin_hash(pin,bytes(pin_row["pin_salt"]))
                if not hmac.compare_digest(bytes(pin_row["pin_hash"]),supplied):
                    failures=int(pin_row["failed_attempts"])+1
                    locked=ts+900 if failures>=5 else 0
                    self.db.conn.execute(
                        "UPDATE visual_payment_pins SET failed_attempts=?,locked_until=?,updated_at=? WHERE wallet_id=?",
                        (0 if locked else failures,locked,ts,buyer_wallet_id))
                    self.db.conn.commit()
                    raise AuthenticationError("Senha de pagamento incorreta.")
                signed_payload={
                    "action":"VISUAL_PAYMENT_APPROVE","wallet_id":buyer_wallet_id,
                    "request_id":request_id,"object_id":request["object_id"],
                    "seller_wallet_id":request["seller_wallet_id"],
                    "amount_cents":int(request["amount_cents"]),
                    "expires_at":int(request["expires_at"]),
                    "nonce":nonce,"timestamp":timestamp,
                }
                self._verify_visual_request(wallet_id=buyer_wallet_id,action="VISUAL_PAYMENT_APPROVE",
                    payload=signed_payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute(
                    "INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",
                    (nonce,buyer_wallet_id,"VISUAL_PAYMENT_APPROVE",ts))
                obj=self.db.conn.execute(
                    "SELECT creator_wallet_id,balance_cents,status FROM visual_objects WHERE object_id=?",
                    (request["object_id"],)).fetchone()
                seller=self.db.conn.execute(
                    "SELECT status FROM wallets WHERE wallet_id=?",(request["seller_wallet_id"],)).fetchone()
                if obj is None or obj["creator_wallet_id"]!=buyer_wallet_id or obj["status"]!="ACTIVE":
                    raise ProtocolError("Objeto não está disponível para esta aprovação.")
                amount=int(request["amount_cents"])
                if int(obj["balance_cents"])<amount:
                    raise InsufficientFundsError("Saldo do objeto insuficiente. Nenhum saldo foi alterado.")
                if seller is None or seller["status"]!="ACTIVE":
                    raise ProtocolError("Carteira do vendedor indisponível.")
                changed=self.db.conn.execute(
                    """UPDATE visual_objects SET balance_cents=balance_cents-?,
                       status=CASE WHEN balance_cents-?=0 THEN 'REDEEMED' ELSE status END,
                       updated_at=? WHERE object_id=? AND status='ACTIVE' AND balance_cents>=?""",
                    (amount,amount,ts,request["object_id"],amount)).rowcount
                if changed!=1:
                    raise InsufficientFundsError("Saldo do objeto mudou durante a aprovação. Nenhum crédito foi feito.")
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents=server_balance_cents+? WHERE wallet_id=?",
                    (amount,request["seller_wallet_id"]))
                remaining=int(obj["balance_cents"])-amount
                txid="NVT-"+secrets.token_hex(16).upper()
                self.db.conn.execute(
                    """INSERT INTO visual_transactions
                       (tx_id,object_id,seller_wallet_id,amount_cents,remaining_cents,
                        anchors_matched,features_matched,created_at,buyer_wallet_id,refunded_cents)
                       VALUES (?,?,?,?,?,?,?,?,?,0)""",
                    (txid,request["object_id"],request["seller_wallet_id"],amount,remaining,
                     0,0,ts,buyer_wallet_id))
                self.db.conn.execute(
                    """UPDATE visual_payment_requests SET status='APPROVED',approved_at=?,transaction_id=?
                       WHERE request_id=? AND status='PENDING'""",(ts,txid,request_id))
                self.db.conn.execute(
                    "UPDATE visual_payment_pins SET failed_attempts=0,locked_until=0,updated_at=? WHERE wallet_id=?",
                    (ts,buyer_wallet_id))
                self.db.append_audit(event_type="VISUAL_PAYMENT_SETTLED",
                    wallet_id=buyer_wallet_id,ref_id=txid,amount_cents=amount,
                    details={"object_id":request["object_id"],"seller_wallet_id":request["seller_wallet_id"],
                             "request_id":request_id},now=ts)
                buyer_receipt=self._visual_receipt({
                    "kind":"VISUAL_PAYMENT","receipt_id":"vpr_"+secrets.token_hex(12),
                    "wallet_id":buyer_wallet_id,"transaction_id":txid,"request_id":request_id,
                    "object_id":request["object_id"],"buyer_wallet_id":buyer_wallet_id,
                    "seller_wallet_id":request["seller_wallet_id"],"amount_cents":amount,
                    "remaining_cents":remaining,"issued_at":ts})
                seller_receipt=self._visual_receipt({
                    "kind":"VISUAL_CREDIT","receipt_id":"vpc_"+secrets.token_hex(12),
                    "wallet_id":request["seller_wallet_id"],"transaction_id":txid,
                    "request_id":request_id,"object_id":request["object_id"],
                    "customer_wallet_id":buyer_wallet_id,"gross_purchase_cents":amount,
                    "total_debit_cents":amount,"fee_cents":0,"amount_cents":amount,
                    "remaining_cents":remaining,"issued_at":ts})
                self.db.conn.execute(
                    """UPDATE visual_payment_requests SET buyer_receipt_json=?,seller_receipt_json=?
                       WHERE request_id=? AND status='APPROVED'""",
                    (json.dumps(buyer_receipt,separators=(",",":")),
                     json.dumps(seller_receipt,separators=(",",":")),request_id))
                self.db.conn.commit()
                return {"status":"APPROVED","transaction_id":txid,"amount_cents":amount,
                        "remaining_cents":remaining,"receipt":buyer_receipt}
            except Exception:
                if self.db.conn.in_transaction:
                    self.db.conn.rollback()
                raise

    def pay_with_visual_object(self, **_kwargs: Any) -> dict[str, Any]:
        """Liquidação direta legada desativada até existir aprovação no aparelho do titular."""
        raise ProtocolError(
            "Liquidação visual direta desativada: é obrigatória a aprovação assinada "
            "no aparelho do titular. Nenhum saldo foi alterado."
        )

    def preview_visual_object(
        self, *, amount_cents: int, image_b64: str,
    ) -> dict[str, Any]:
        """Identifica uma moeda visual e prepara a confirmação, sem revelar saldo nem debitar."""
        from .visual import decode_image, match_fingerprint

        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or not 0 < amount_cents <= 10_000_000:
            raise ProtocolError("Informe um valor de compra válido.")
        try:
            image = decode_image(image_b64)
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc
        with self.db._lock:
            rows = self.db.conn.execute(
                """SELECT vo.object_id, vo.balance_cents, vo.fingerprint_json, w.holder_name AS creator_name
                   FROM visual_objects vo JOIN wallets w ON w.wallet_id = vo.creator_wallet_id
                   WHERE vo.status = 'ACTIVE' AND vo.balance_cents > 0
                   ORDER BY vo.created_at DESC LIMIT 1000"""
            ).fetchall()
            matches = []
            for row in rows:
                try:
                    ok, anchors, features = match_fingerprint(json.loads(row["fingerprint_json"]), image)
                except Exception:
                    continue
                if ok:
                    matches.append((row, anchors, features))
            if not matches:
                raise ProtocolError("Objeto não reconhecido ou sem saldo disponível.")
            if len(matches) > 1:
                raise ProtocolError("Imagem ambígua: mais de um objeto foi reconhecido. Isole o objeto e tente novamente.")
            row, _anchors, _features = matches[0]
            fee_cents = 1  # taxa de 0,01 NXBR descontada do valor cobrado
            sufficient = amount_cents > fee_cents and int(row["balance_cents"]) >= amount_cents
            return {
                "status": "RECOGNIZED" if sufficient else "INSUFFICIENT_FUNDS",
                "recognized": True,
                "creator_name": row["creator_name"],
                "amount_cents": amount_cents,
                "sufficient_funds": sufficient,
                "fee_cents": fee_cents,
            }

    def inspect_visual_object(
        self, *, wallet_id: str, amount_cents: int, image_b64: str, nonce: str,
        timestamp: int, signature_hex: str, now: int | None = None,
    ) -> dict[str, Any]:
        """Reconhece a moeda e informa o saldo disponível sem realizar cobrança."""
        from .visual import decode_image, match_fingerprint

        ts = int(time.time()) if now is None else int(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or not 0 < amount_cents <= 10_000_000:
            raise ProtocolError("Informe um valor de compra válido.")
        if not re.fullmatch(r"[0-9a-f]{32,64}", nonce) or not re.fullmatch(r"[0-9a-f]{128}", signature_hex):
            raise ProtocolError("Nonce ou assinatura visual inválidos.")
        image_hash = self._visual_payload_hash(image_b64)
        payload = {
            "action": "VISUAL_INSPECT", "wallet_id": wallet_id,
            "amount_cents": amount_cents, "image_hash": image_hash,
            "nonce": nonce, "timestamp": timestamp,
        }
        try:
            image = decode_image(image_b64)
        except ValueError as exc:
            raise ProtocolError(str(exc)) from exc

        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(
                    wallet_id=wallet_id, action="VISUAL_INSPECT", payload=payload,
                    signature_hex=signature_hex, timestamp=timestamp, now=ts,
                )
                self.db.conn.execute(
                    "INSERT INTO visual_api_nonces (nonce, wallet_id, action, created_at) VALUES (?, ?, 'VISUAL_INSPECT', ?)",
                    (nonce, wallet_id, ts),
                )
                rows = self.db.conn.execute(
                    """SELECT vo.object_id, vo.creator_wallet_id, vo.balance_cents,
                              vo.status, vo.fingerprint_json, w.holder_name AS creator_name
                       FROM visual_objects vo
                       JOIN wallets w ON w.wallet_id = vo.creator_wallet_id
                       WHERE vo.status = 'ACTIVE' AND vo.balance_cents > 0
                       ORDER BY vo.created_at DESC LIMIT 1000"""
                ).fetchall()
                matches = []
                for row in rows:
                    try:
                        ok, anchors, features = match_fingerprint(json.loads(row["fingerprint_json"]), image)
                    except Exception:
                        continue
                    if ok:
                        matches.append((row, anchors, features))
                if not matches:
                    raise ProtocolError("Moeda não reconhecida ou sem saldo disponível.")
                if len(matches) > 1:
                    raise ProtocolError("Imagem ambígua: mais de uma moeda foi reconhecida. Isole a imagem e tente novamente.")
                row, anchors, features = matches[0]
                if row["creator_wallet_id"] == wallet_id:
                    raise ProtocolError("A carteira que criou a moeda não pode cobrar a própria moeda.")
                fee_cents = 1  # taxa de 0,01 NXBR descontada do valor cobrado
                sufficient = amount_cents > fee_cents and int(row["balance_cents"]) >= amount_cents
                self.db.conn.commit()
                return {
                    "status": "RECOGNIZED" if sufficient else "INSUFFICIENT_FUNDS",
                    "recognized": True,
                    "creator_name": row["creator_name"],
                    "amount_cents": amount_cents,
                    "fee_cents": fee_cents,
                    "seller_credit_cents": max(0, amount_cents - fee_cents),
                    "sufficient_funds": sufficient,
                }
            except Exception:
                self.db.conn.rollback()
                raise

    def get_visual_history(self, *, wallet_id: str, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if not re.fullmatch(r"[0-9a-f]{32,64}", nonce) or not re.fullmatch(r"[0-9a-f]{128}", signature_hex):
            raise ProtocolError("Nonce ou assinatura do histórico visual inválidos.")
        payload = {"action":"VISUAL_HISTORY","wallet_id":wallet_id,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id,action="VISUAL_HISTORY",payload=payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",(nonce,wallet_id,"VISUAL_HISTORY",ts))
                objects=self.db.conn.execute("SELECT object_id,balance_cents,status,created_at,updated_at FROM visual_objects WHERE creator_wallet_id=? ORDER BY created_at DESC",(wallet_id,)).fetchall()
                result=[]
                for obj in objects:
                    txs=self.db.conn.execute("""SELECT vt.tx_id,vt.amount_cents,vt.remaining_cents,vt.created_at,vt.seller_wallet_id,vt.buyer_wallet_id,vt.refunded_cents,w.holder_name AS seller_name FROM visual_transactions vt JOIN wallets w ON w.wallet_id=vt.seller_wallet_id WHERE vt.object_id=? ORDER BY vt.created_at DESC""",(obj["object_id"],)).fetchall()
                    result.append({"object_id":obj["object_id"],"balance_cents":obj["balance_cents"],"status":obj["status"],"created_at":obj["created_at"],"updated_at":obj["updated_at"],"transactions":[{"transaction_id":t["tx_id"],"amount_cents":t["amount_cents"],"fee_cents":0,"seller_credit_cents":t["amount_cents"],"remaining_cents":t["remaining_cents"],"seller_wallet_id":t["seller_wallet_id"],"seller_name":t["seller_name"],"buyer_wallet_id":t["buyer_wallet_id"],"refunded_cents":t["refunded_cents"],"refundable_cents":max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)),"created_at":t["created_at"]} for t in txs]})
                sales_rows=self.db.conn.execute("""SELECT vt.tx_id,vt.object_id,vt.amount_cents,vt.remaining_cents,vt.created_at,vt.buyer_wallet_id,vt.refunded_cents,vo.creator_wallet_id,b.holder_name AS buyer_name FROM visual_transactions vt JOIN visual_objects vo ON vo.object_id=vt.object_id LEFT JOIN wallets b ON b.wallet_id=vt.buyer_wallet_id WHERE vt.seller_wallet_id=? ORDER BY vt.created_at DESC""",(wallet_id,)).fetchall()
                sales=[{"transaction_id":t["tx_id"],"object_id":t["object_id"],"amount_cents":t["amount_cents"],"fee_cents":0,"seller_credit_cents":int(t["amount_cents"]),"buyer_wallet_id":t["buyer_wallet_id"],"buyer_name":t["buyer_name"] or "Comprador","refunded_cents":t["refunded_cents"] or 0,"refundable_cents":max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)),"created_at":t["created_at"]} for t in sales_rows]
                sales=[{**t,"refundable_cents":(max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)) if t["buyer_wallet_id"] else 0)} for t in sales]
                self.db.conn.commit()
                return {"wallet_id":wallet_id,"objects":result,"sales":sales,"queried_at":ts}
            except Exception:
                self.db.conn.rollback()
                raise

    def redeem_visual_balance(self, *, wallet_id: str, object_id: str, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        if not re.fullmatch(r"[0-9a-f]{32,64}",nonce) or not re.fullmatch(r"[0-9a-f]{128}",signature_hex):
            raise ProtocolError("Nonce ou assinatura para resgate inválidos.")
        payload={"action":"VISUAL_REDEEM","wallet_id":wallet_id,"object_id":object_id,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id,action="VISUAL_REDEEM",payload=payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",(nonce,wallet_id,"VISUAL_REDEEM",ts))
                obj=self.db.conn.execute("SELECT creator_wallet_id,balance_cents,status FROM visual_objects WHERE object_id=?",(object_id,)).fetchone()
                if obj is None or obj["creator_wallet_id"]!=wallet_id:
                    raise AuthenticationError("Esta imagem não pertence à carteira autenticada.")
                if obj["status"]!="ACTIVE" or int(obj["balance_cents"])<=0:
                    raise ProtocolError("Esta imagem não possui saldo disponível para resgate.")
                amount=int(obj["balance_cents"])
                self.db.conn.execute("UPDATE visual_objects SET balance_cents=0,status='REDEEMED',updated_at=? WHERE object_id=? AND status='ACTIVE'",(ts,object_id))
                if self.db.conn.execute("SELECT changes()").fetchone()[0]!=1:
                    raise ProtocolError("O saldo desta imagem já foi resgatado.")
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents+?,last_sync_at=? WHERE wallet_id=?",(amount,ts,wallet_id))
                rid="nvr_"+secrets.token_hex(12)
                self.db.append_audit(event_type="VISUAL_BALANCE_REDEEMED",wallet_id=wallet_id,ref_id=rid,amount_cents=amount,details={"object_id":object_id,"redeemed_to_wallet":True},now=ts)
                receipt=self._visual_receipt({"kind":"VISUAL_REDEEM","receipt_id":rid,"object_id":object_id,"wallet_id":wallet_id,"amount_cents":amount,"remaining_cents":0,"issued_at":ts})
                self.db.conn.commit()
                return {"status":"REDEEMED","object_id":object_id,"redeemed_cents":amount,"receipt":receipt}
            except Exception:
                self.db.conn.rollback()
                raise

    def refund_visual_payment(self, *, wallet_id: str, transaction_id: str, amount_cents: int, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        if isinstance(amount_cents,bool) or not isinstance(amount_cents,int) or amount_cents<=0: raise ProtocolError("Informe um valor válido para a devolução.")
        payload={"action":"VISUAL_REFUND","wallet_id":wallet_id,"transaction_id":transaction_id,"amount_cents":amount_cents,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id,action="VISUAL_REFUND",payload=payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",(nonce,wallet_id,"VISUAL_REFUND",ts))
                tx=self.db.conn.execute("SELECT * FROM visual_transactions WHERE tx_id=?",(transaction_id,)).fetchone()
                if tx is None or tx["seller_wallet_id"]!=wallet_id: raise AuthenticationError("Operação não pertence à carteira autenticada.")
                if not tx["buyer_wallet_id"]:
                    raise ProtocolError("Esta operação não possui uma carteira pagadora vinculada para receber a devolução.")
                refundable=int(tx["amount_cents"])-int(tx["refunded_cents"] or 0)
                if amount_cents>refundable: raise ProtocolError("Valor acima do disponível para devolução.")
                seller=self.db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?",(wallet_id,)).fetchone()
                if seller is None or int(seller["server_balance_cents"])<amount_cents: raise InsufficientFundsError("Saldo conciliado insuficiente para devolver.")
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents-?,last_sync_at=? WHERE wallet_id=?",(amount_cents,ts,wallet_id))
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents+?,last_sync_at=? WHERE wallet_id=?",(amount_cents,ts,tx["buyer_wallet_id"]))
                self.db.conn.execute("UPDATE visual_transactions SET refunded_cents=refunded_cents+? WHERE tx_id=?",(amount_cents,transaction_id))
                refund_id="nvrf_"+secrets.token_hex(12)
                self.db.conn.execute(
                    "INSERT INTO wallet_refunds (refund_id,original_transaction_id,original_transaction_type,sender_wallet_id,receiver_wallet_id,amount_cents,created_at) VALUES (?,?,?,?,?,?,?)",
                    (refund_id,transaction_id,"VISUAL_PAYMENT",wallet_id,tx["buyer_wallet_id"],amount_cents,ts),
                )
                self.db.append_audit(event_type="VISUAL_PAYMENT_REFUNDED",wallet_id=wallet_id,ref_id=refund_id,amount_cents=amount_cents,details={"transaction_id":transaction_id,"buyer_wallet_id":tx["buyer_wallet_id"]},now=ts)
                receipt=self._visual_receipt({"kind":"VISUAL_REFUND_DEBIT","receipt_id":refund_id,"transaction_id":transaction_id,"wallet_id":wallet_id,"buyer_wallet_id":tx["buyer_wallet_id"],"amount_cents":amount_cents,"issued_at":ts})
                self.db.conn.commit()
                return {"status":"REFUNDED","refund_id":refund_id,"transaction_id":transaction_id,"refunded_cents":amount_cents,"remaining_refundable_cents":refundable-amount_cents,"receipt":receipt}
            except Exception:
                self.db.conn.rollback()
                raise

    def get_wallet_history(self, *, wallet_id: str, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        payload = {"action": "WALLET_HISTORY", "wallet_id": wallet_id, "nonce": nonce, "timestamp": timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id, action="WALLET_HISTORY", payload=payload, signature_hex=signature_hex, timestamp=timestamp, now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)", (nonce,wallet_id,"WALLET_HISTORY",ts))
                rows = []
                transfers = self.db.conn.execute("""
                    SELECT t.transfer_id AS transaction_id, t.sender_wallet_id, t.receiver_wallet_id,
                           t.amount_cents, t.refunded_cents, t.created_at,
                           s.holder_name AS sender_name, r.holder_name AS receiver_name
                    FROM wallet_transfers t
                    JOIN wallets s ON s.wallet_id=t.sender_wallet_id
                    JOIN wallets r ON r.wallet_id=t.receiver_wallet_id
                    WHERE t.sender_wallet_id=? OR t.receiver_wallet_id=?
                    ORDER BY t.created_at DESC
                """, (wallet_id,wallet_id)).fetchall()
                for t in transfers:
                    incoming = t["receiver_wallet_id"] == wallet_id
                    rows.append({
                        "transaction_id": t["transaction_id"], "transaction_type": "WALLET_TRANSFER",
                        "type": "TRANSFER_IN" if incoming else "TRANSFER_OUT",
                        "counterparty": t["sender_name"] if incoming else t["receiver_name"],
                        "counterparty_wallet_id": t["sender_wallet_id"] if incoming else t["receiver_wallet_id"],
                        "sender_wallet_id": t["sender_wallet_id"], "receiver_wallet_id": t["receiver_wallet_id"],
                        "sender_name": t["sender_name"], "receiver_name": t["receiver_name"],
                        "amount_cents": int(t["amount_cents"]), "refunded_cents": int(t["refunded_cents"] or 0),
                        "refundable_cents": max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)) if incoming else 0,
                        "created_at": int(t["created_at"]), "status": "SETTLED",
                    })
                settled = self.db.conn.execute("""
                    SELECT x.tx_id AS transaction_id, x.sender_id, x.receiver_id, x.amount_cents,
                           x.refunded_cents, x.tx_timestamp, x.first_seen_at,
                           s.holder_name AS sender_name, r.holder_name AS receiver_name
                    FROM settled_transactions x
                    JOIN wallets s ON s.wallet_id=x.sender_id
                    JOIN wallets r ON r.wallet_id=x.receiver_id
                    WHERE (x.sender_id=? OR x.receiver_id=?) AND x.status='SETTLED'
                    ORDER BY x.tx_timestamp DESC
                """, (wallet_id,wallet_id)).fetchall()
                for t in settled:
                    incoming = t["receiver_id"] == wallet_id
                    rows.append({
                        "transaction_id": t["transaction_id"], "transaction_type": "QR_PAYMENT",
                        "type": "QR_RECEIVED" if incoming else "QR_SENT",
                        "counterparty": t["sender_name"] if incoming else t["receiver_name"],
                        "counterparty_wallet_id": t["sender_id"] if incoming else t["receiver_id"],
                        "sender_wallet_id": t["sender_id"], "receiver_wallet_id": t["receiver_id"],
                        "sender_name": t["sender_name"], "receiver_name": t["receiver_name"],
                        "amount_cents": int(t["amount_cents"]), "refunded_cents": int(t["refunded_cents"] or 0),
                        "refundable_cents": max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)) if incoming else 0,
                        "created_at": int(t["tx_timestamp"] or t["first_seen_at"]), "status": t["status"],
                    })
                visual = self.db.conn.execute("""
                    SELECT v.tx_id AS transaction_id, v.amount_cents, v.refunded_cents, v.created_at,
                           v.seller_wallet_id, v.buyer_wallet_id,
                           s.holder_name AS seller_name, b.holder_name AS buyer_name
                    FROM visual_transactions v
                    JOIN wallets s ON s.wallet_id=v.seller_wallet_id
                    LEFT JOIN wallets b ON b.wallet_id=v.buyer_wallet_id
                    WHERE v.seller_wallet_id=? OR v.buyer_wallet_id=?
                    ORDER BY v.created_at DESC
                """, (wallet_id,wallet_id)).fetchall()
                for t in visual:
                    incoming = t["seller_wallet_id"] == wallet_id
                    rows.append({
                        "transaction_id": t["transaction_id"], "transaction_type": "VISUAL_PAYMENT",
                        "type": "VISUAL_RECEIVED" if incoming else "VISUAL_SENT",
                        "counterparty": (t["buyer_name"] or "Comprador") if incoming else t["seller_name"],
                        "counterparty_wallet_id": t["buyer_wallet_id"] if incoming else t["seller_wallet_id"],
                        "sender_wallet_id": t["buyer_wallet_id"], "receiver_wallet_id": t["seller_wallet_id"],
                        "sender_name": t["buyer_name"] or "Comprador", "receiver_name": t["seller_name"],
                        "amount_cents": int(t["amount_cents"]), "refunded_cents": int(t["refunded_cents"] or 0),
                        "refundable_cents": max(0,int(t["amount_cents"])-int(t["refunded_cents"] or 0)) if incoming and t["buyer_wallet_id"] else 0,
                        "created_at": int(t["created_at"]), "status": "SETTLED",
                    })
                refunds = self.db.conn.execute("""
                    SELECT f.refund_id, f.original_transaction_id, f.original_transaction_type,
                           f.sender_wallet_id, f.receiver_wallet_id, f.amount_cents, f.created_at,
                           s.holder_name AS sender_name, r.holder_name AS receiver_name
                    FROM wallet_refunds f
                    JOIN wallets s ON s.wallet_id=f.sender_wallet_id
                    JOIN wallets r ON r.wallet_id=f.receiver_wallet_id
                    WHERE f.sender_wallet_id=? OR f.receiver_wallet_id=?
                    ORDER BY f.created_at DESC
                """, (wallet_id,wallet_id)).fetchall()
                for f in refunds:
                    outgoing = f["sender_wallet_id"] == wallet_id
                    rows.append({
                        "transaction_id": f["refund_id"], "original_transaction_id": f["original_transaction_id"],
                        "transaction_type": "WALLET_REFUND", "type": "REFUND_SENT" if outgoing else "REFUND_RECEIVED",
                        "counterparty": f["receiver_name"] if outgoing else f["sender_name"],
                        "counterparty_wallet_id": f["receiver_wallet_id"] if outgoing else f["sender_wallet_id"],
                        "sender_wallet_id": f["sender_wallet_id"], "receiver_wallet_id": f["receiver_wallet_id"],
                        "sender_name": f["sender_name"], "receiver_name": f["receiver_name"],
                        "amount_cents": int(f["amount_cents"]), "refunded_cents": 0, "refundable_cents": 0,
                        "created_at": int(f["created_at"]), "status": "SETTLED",
                    })
                rows.sort(key=lambda item: item["created_at"], reverse=True)
                self.db.conn.commit()
                return {"wallet_id": wallet_id, "transactions": rows, "queried_at": ts}
            except Exception:
                self.db.conn.rollback()
                raise

    def refund_wallet_transaction(self, *, wallet_id: str, transaction_type: str, transaction_id: str,
                                  amount_cents: int, nonce: str, timestamp: int, signature_hex: str,
                                  now: int | None = None) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ProtocolError("Informe um valor válido para a devolução.")
        payload = {"action":"WALLET_REFUND","wallet_id":wallet_id,"transaction_type":transaction_type,
                   "transaction_id":transaction_id,"amount_cents":amount_cents,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id, action="WALLET_REFUND", payload=payload,
                                            signature_hex=signature_hex, timestamp=timestamp, now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",
                                     (nonce,wallet_id,"WALLET_REFUND",ts))
                if transaction_type == "WALLET_TRANSFER":
                    tx = self.db.conn.execute("SELECT * FROM wallet_transfers WHERE transfer_id=?", (transaction_id,)).fetchone()
                    if tx is None or tx["receiver_wallet_id"] != wallet_id:
                        raise AuthenticationError("Somente a carteira que recebeu pode devolver esta transferência.")
                    sender_id, receiver_id = tx["sender_wallet_id"], tx["receiver_wallet_id"]
                    refunded = int(tx["refunded_cents"] or 0)
                    total = int(tx["amount_cents"])
                    table, id_col = "wallet_transfers", "transfer_id"
                elif transaction_type == "QR_PAYMENT":
                    tx = self.db.conn.execute("SELECT * FROM settled_transactions WHERE tx_id=? AND status='SETTLED'", (transaction_id,)).fetchone()
                    if tx is None or tx["receiver_id"] != wallet_id:
                        raise AuthenticationError("Somente a carteira que recebeu pode devolver este pagamento.")
                    sender_id, receiver_id = tx["sender_id"], tx["receiver_id"]
                    refunded = int(tx["refunded_cents"] or 0)
                    total = int(tx["amount_cents"])
                    table, id_col = "settled_transactions", "tx_id"
                else:
                    raise ProtocolError("Tipo de operação não permite devolução por este fluxo.")
                remaining = total - refunded
                if amount_cents > remaining:
                    raise ProtocolError("O valor informado supera o saldo disponível para devolução.")
                receiver = self.db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?", (receiver_id,)).fetchone()
                if receiver is None or int(receiver["server_balance_cents"]) < amount_cents:
                    raise InsufficientFundsError("Saldo disponível insuficiente na carteira que recebeu.")
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents-?,last_sync_at=? WHERE wallet_id=?", (amount_cents,ts,receiver_id))
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents+?,last_sync_at=? WHERE wallet_id=?", (amount_cents,ts,sender_id))
                self.db.conn.execute(f"UPDATE {table} SET refunded_cents=refunded_cents+? WHERE {id_col}=?", (amount_cents,transaction_id))
                refund_id = "nwrf_" + secrets.token_hex(12)
                self.db.conn.execute(
                    "INSERT INTO wallet_refunds (refund_id,original_transaction_id,original_transaction_type,sender_wallet_id,receiver_wallet_id,amount_cents,created_at) VALUES (?,?,?,?,?,?,?)",
                    (refund_id,transaction_id,transaction_type,receiver_id,sender_id,amount_cents,ts),
                )
                self.db.append_audit(event_type="WALLET_TRANSACTION_REFUNDED",wallet_id=wallet_id,ref_id=refund_id,
                                     amount_cents=amount_cents,details={"transaction_id":transaction_id,
                                     "transaction_type":transaction_type,"sender_wallet_id":sender_id},now=ts)
                self.db.conn.commit()
                return {"status":"REFUNDED","refund_id":refund_id,"transaction_id":transaction_id,
                        "refunded_cents":amount_cents,"remaining_refundable_cents":remaining-amount_cents,
                        "sender_wallet_id":sender_id,"receiver_wallet_id":receiver_id,"issued_at":ts}
            except Exception:
                self.db.conn.rollback()
                raise

    def get_wallet_balance_snapshot(self, *, wallet_id: str, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        payload={"action":"WALLET_BALANCE_SYNC","wallet_id":wallet_id,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id,action="WALLET_BALANCE_SYNC",payload=payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",(nonce,wallet_id,"WALLET_BALANCE_SYNC",ts))
                row=self.db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?",(wallet_id,)).fetchone()
                receipt=self._visual_receipt({"kind":"WALLET_BALANCE_SYNC","receipt_id":"nxb_"+secrets.token_hex(12),"wallet_id":wallet_id,"amount_cents":int(row["server_balance_cents"]),"issued_at":ts})
                self.db.conn.commit()
                return {"receipt":receipt}
            except Exception:
                self.db.conn.rollback()
                raise

    def get_or_create_wallet_numeric_code(self, wallet_id: str, *, now: int | None = None) -> dict[str, Any]:
        """Retorna um identificador público numérico de 10 dígitos para facilitar transferências."""
        ts = int(time.time()) if now is None else int(now)
        with self.db._lock:
            wallet = self.db.conn.execute(
                "SELECT wallet_id, holder_name, status FROM wallets WHERE wallet_id = ?",
                (wallet_id,),
            ).fetchone()
            if wallet is None or wallet["status"] != "ACTIVE":
                raise ProtocolError("Carteira não encontrada ou indisponível.")
            row = self.db.conn.execute(
                "SELECT numeric_code FROM wallet_numeric_codes WHERE wallet_id = ?",
                (wallet_id,),
            ).fetchone()
            if row is None:
                for _ in range(30):
                    code = str(secrets.randbelow(9_000_000_000) + 1_000_000_000)
                    try:
                        self.db.conn.execute(
                            "INSERT INTO wallet_numeric_codes (numeric_code, wallet_id, created_at) VALUES (?, ?, ?)",
                            (code, wallet_id, ts),
                        )
                        self.db.conn.commit()
                        row = {"numeric_code": code}
                        break
                    except Exception as exc:
                        if "UNIQUE" not in str(exc).upper():
                            self.db.conn.rollback()
                            raise
                if row is None:
                    raise ProtocolError("Não foi possível gerar um código numérico. Tente novamente.")
            return {"numeric_code": row["numeric_code"], "holder_name": wallet["holder_name"]}

    def lookup_wallet_by_numeric_code(self, numeric_code: str) -> dict[str, Any]:
        if not isinstance(numeric_code, str) or not re.fullmatch(r"\d{10}", numeric_code):
            raise ProtocolError("Informe o código numérico de usuário com 10 dígitos.")
        with self.db._lock:
            row = self.db.conn.execute(
                """SELECT w.wallet_id, w.holder_name, w.status, c.numeric_code
                   FROM wallet_numeric_codes c
                   JOIN wallets w ON w.wallet_id = c.wallet_id
                   WHERE c.numeric_code = ?""",
                (numeric_code,),
            ).fetchone()
            if row is None or row["status"] != "ACTIVE":
                raise ProtocolError("Usuário não encontrado ou indisponível.")
            return {"wallet_id": row["wallet_id"], "holder_name": row["holder_name"],
                    "numeric_code": row["numeric_code"]}

    def lookup_wallet_public(self, wallet_id: str) -> dict[str, Any]:
        with self.db._lock:
            row=self.db.conn.execute("SELECT wallet_id,holder_name,status FROM wallets WHERE wallet_id=?",(wallet_id,)).fetchone()
            if row is None or row["status"]!="ACTIVE": raise ProtocolError("Código de carteira não encontrado ou indisponível.")
            return {"wallet_id":row["wallet_id"],"holder_name":row["holder_name"]}

    def transfer_wallet_balance(self, *, wallet_id: str, receiver_wallet_id: str, amount_cents: int, nonce: str, timestamp: int, signature_hex: str, now: int | None = None) -> dict[str, Any]:
        ts=int(time.time()) if now is None else int(now)
        if isinstance(amount_cents,bool) or not isinstance(amount_cents,int) or amount_cents<=0: raise ProtocolError("Valor de transferência inválido.")
        payload={"action":"WALLET_TRANSFER","wallet_id":wallet_id,"receiver_wallet_id":receiver_wallet_id,"amount_cents":amount_cents,"nonce":nonce,"timestamp":timestamp}
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                self._verify_visual_request(wallet_id=wallet_id,action="WALLET_TRANSFER",payload=payload,signature_hex=signature_hex,timestamp=timestamp,now=ts)
                self.db.conn.execute("INSERT INTO visual_api_nonces (nonce,wallet_id,action,created_at) VALUES (?,?,?,?)",(nonce,wallet_id,"WALLET_TRANSFER",ts))
                if receiver_wallet_id==wallet_id: raise ProtocolError("Não é possível transferir para a própria carteira.")
                sender=self.db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?",(wallet_id,)).fetchone()
                receiver=self.db.conn.execute("SELECT wallet_id,holder_name,status FROM wallets WHERE wallet_id=?",(receiver_wallet_id,)).fetchone()
                if receiver is None or receiver["status"]!="ACTIVE": raise ProtocolError("Carteira de destino não encontrada.")
                if sender is None or int(sender["server_balance_cents"])<amount_cents: raise InsufficientFundsError("Saldo conciliado insuficiente. Sincronize antes.")
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents-?,last_sync_at=? WHERE wallet_id=?",(amount_cents,ts,wallet_id))
                self.db.conn.execute("UPDATE wallets SET server_balance_cents=server_balance_cents+?,last_sync_at=? WHERE wallet_id=?",(amount_cents,ts,receiver_wallet_id))
                transfer_id="nxt_"+secrets.token_hex(12)
                self.db.conn.execute("INSERT INTO wallet_transfers (transfer_id,sender_wallet_id,receiver_wallet_id,amount_cents,created_at) VALUES (?,?,?,?,?)",(transfer_id,wallet_id,receiver_wallet_id,amount_cents,ts))
                self.db.append_audit(event_type="WALLET_TRANSFER_SETTLED",wallet_id=wallet_id,ref_id=transfer_id,amount_cents=amount_cents,details={"receiver_wallet_id":receiver_wallet_id},now=ts)
                receipt=self._visual_receipt({"kind":"WALLET_TRANSFER_DEBIT","receipt_id":transfer_id,"wallet_id":wallet_id,"receiver_wallet_id":receiver_wallet_id,"amount_cents":amount_cents,"issued_at":ts})
                self.db.conn.commit()
                return {"status":"SETTLED","transfer_id":transfer_id,"receiver_name":receiver["holder_name"],"amount_cents":amount_cents,"receipt":receipt}
            except Exception:
                self.db.conn.rollback()
                raise

    def get_visual_fee_pool(self) -> dict[str, Any]:
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT balance_cents, updated_at FROM network_fee_pool WHERE id = 1"
            ).fetchone()
            return {"balance_cents": row["balance_cents"], "updated_at": row["updated_at"]}

    def get_visual_object(self, object_id: str) -> dict[str, Any]:
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT object_id, creator_wallet_id, balance_cents, status, created_at, updated_at FROM visual_objects WHERE object_id = ?",
                (object_id,),
            ).fetchone()
            if row is None:
                raise ProtocolError("Identidade visual não encontrada.")
            return dict(row)

    # ------------------------------------------------------------------
    # 1. Cadastro de Carteira (KYC Simulado + Emissão de Certificado)
    # ------------------------------------------------------------------
    def register_wallet(
        self,
        *,
        holder_name: str,
        document: str,
        role: str,
        device_id: str,
        public_key_hex: str,
        wallet_id: str | None = None,
        limits: OfflinePolicyLimits | None = None,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if role not in ("CLIENT", "MERCHANT", "SUPPLIER"):
            raise ProtocolError("Perfil inválido; use CLIENT, MERCHANT ou SUPPLIER.")

        try:
            pub_bytes = bytes.fromhex(public_key_hex)
        except ValueError as exc:
            raise ProtocolError("Chave pública hexadecimal inválida.") from exc
        if len(pub_bytes) != 32:
            raise ProtocolError("Chave pública Ed25519 deve ter 32 bytes (64 chars hex).")

        prefix = {"CLIENT": "USER", "MERCHANT": "LOJA", "SUPPLIER": "FORN"}[role]
        wid = wallet_id or f"NXBR-{prefix}-{secrets.token_hex(3).upper()}"
        recovery_code = f"REC-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
        doc_hash = sha256_hex(f"NXBR:DOC:{document.strip()}".encode("utf-8"))
        rec_hash = sha256_hex(f"NXBR:REC:{wid}:{recovery_code}".encode("utf-8"))

        with self.db._lock:
            existing = self.db.conn.execute(
                """
                SELECT wallet_id FROM wallets
                WHERE wallet_id = ? OR active_device_id = ? OR active_public_key = ?
                """,
                (wid, device_id, public_key_hex),
            ).fetchone()
            if existing is not None:
                raise ProtocolError(
                    "Carteira, dispositivo ou chave pública já cadastrados (vínculo único obrigatório)."
                )

            cert = self.ca.issue_certificate(
                wallet_id=wid,
                holder_name=holder_name.strip(),
                role=role,
                device_id=device_id,
                public_key_hex=public_key_hex,
                limits=limits,
                now=ts,
            )
            self.db.conn.execute(
                """
                INSERT INTO wallets
                    (wallet_id, holder_name, document_hash, role, status,
                     active_device_id, active_cert_serial, active_public_key,
                     recovery_secret_hash, server_balance_cents, quarantined_cents,
                     quarantine_release_at, last_sync_at, created_at)
                VALUES (?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, 0, 0, 0, ?, ?)
                """,
                (
                    wid,
                    holder_name.strip(),
                    doc_hash,
                    role,
                    device_id,
                    cert.cert_serial,
                    public_key_hex,
                    rec_hash,
                    ts,
                    ts,
                ),
            )
            self.db.conn.execute(
                """
                INSERT INTO certificates
                    (cert_serial, wallet_id, device_id, public_key, cert_json, issued_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    cert.cert_serial,
                    wid,
                    device_id,
                    public_key_hex,
                    cert.model_dump_json(),
                    cert.issued_at,
                    cert.expires_at,
                ),
            )
            self.db.append_audit(
                event_type="WALLET_REGISTERED",
                wallet_id=wid,
                ref_id=cert.cert_serial,
                amount_cents=0,
                details={"role": role, "device_id": device_id},
                now=ts,
            )
            # Crédito experimental concedido uma única vez, somente ao e-mail
            # configurado no ambiente do servidor. Nenhuma credencial é armazenada.
            test_voucher = None
            test_email = os.environ.get("NXBR_TEST_ACCOUNT_EMAIL", "").strip().lower()
            test_amount = int(os.environ.get("NXBR_TEST_CREDIT_CENTS", "1000000"))
            if os.environ.get("NXBR_ENABLE_TEST_CREDIT", "").lower() == "true" and test_email and document.strip().lower() == test_email:
                if test_amount != 1_000_000:
                    raise ProtocolError("O crédito de teste deve permanecer limitado a 10.000 NXBR.")
                existing_grant = self.db.conn.execute(
                    "SELECT load_id FROM test_credit_grants WHERE identity_hash = ?", (doc_hash,)
                ).fetchone()
                if existing_grant is None:
                    load_id = "test_" + secrets.token_hex(12)
                    pix_txid = "NXBRTEST" + secrets.token_hex(10).upper()
                    test_voucher = self.ca.issue_load_voucher(
                        load_id=load_id, pix_txid=pix_txid, wallet_id=wid,
                        amount_cents=test_amount, now=ts,
                    )
                    self.db.conn.execute(
                        "INSERT INTO test_credit_grants (wallet_id, identity_hash, amount_cents, load_id, voucher_json, granted_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (wid, doc_hash, test_amount, load_id, test_voucher.model_dump_json(), ts),
                    )
                    self.db.conn.execute(
                        "UPDATE wallets SET server_balance_cents = server_balance_cents + ? WHERE wallet_id = ?",
                        (test_amount, wid),
                    )
                    self.db.append_audit(
                        event_type="TEST_CREDIT_GRANTED",
                        wallet_id=wid,
                        ref_id=load_id,
                        amount_cents=test_amount,
                        details={"classification": "NON_REDEEMABLE_TEST_CREDIT", "one_time": True},
                        now=ts,
                    )
            self.db.conn.commit()
            return {
                "wallet_id": wid,
                "certificate": cert,
                "crl": self.get_latest_crl(),
                "ca_public_key": self.ca.public_key_hex,
                "recovery_code": recovery_code,
                "test_credit_voucher": test_voucher,
            }

    def claim_test_credit(self, wallet_id: str, *, now: int | None = None) -> LoadVoucher:
        """Entrega/recupera o voucher único da conta de teste configurada no ambiente."""
        ts = int(time.time()) if now is None else int(now)
        if os.environ.get("NXBR_ENABLE_TEST_CREDIT", "").lower() != "true":
            raise ProtocolError("Crédito de teste desabilitado.")
        email = os.environ.get("NXBR_TEST_ACCOUNT_EMAIL", "").strip().lower()
        amount = int(os.environ.get("NXBR_TEST_CREDIT_CENTS", "1000000"))
        if not email or amount != 1_000_000:
            raise ProtocolError("Crédito de teste não está habilitado.")
        identity_hash = sha256_hex(f"NXBR:DOC:{email}".encode("utf-8"))
        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                wallet = self.db.conn.execute(
                    "SELECT wallet_id, document_hash, status FROM wallets WHERE wallet_id = ?",
                    (wallet_id,),
                ).fetchone()
                if wallet is None or wallet["document_hash"] != identity_hash:
                    raise AuthenticationError("Esta carteira não está autorizada a receber o crédito de teste.")
                if wallet["status"] != "ACTIVE":
                    raise AccountFrozenError("Carteira indisponível para receber crédito.")
                grant = self.db.conn.execute(
                    "SELECT voucher_json FROM test_credit_grants WHERE identity_hash = ?",
                    (identity_hash,),
                ).fetchone()
                if grant is not None:
                    self.db.conn.commit()
                    return LoadVoucher.model_validate_json(grant["voucher_json"])
                load_id = "test_" + secrets.token_hex(12)
                pix_txid = "NXBRTEST" + secrets.token_hex(10).upper()
                voucher = self.ca.issue_load_voucher(
                    load_id=load_id, pix_txid=pix_txid, wallet_id=wallet_id,
                    amount_cents=amount, now=ts,
                )
                self.db.conn.execute(
                    "INSERT INTO test_credit_grants (wallet_id, identity_hash, amount_cents, load_id, voucher_json, granted_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (wallet_id, identity_hash, amount, load_id, voucher.model_dump_json(), ts),
                )
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents = server_balance_cents + ? WHERE wallet_id = ?",
                    (amount, wallet_id),
                )
                self.db.append_audit(
                    event_type="TEST_CREDIT_GRANTED",
                    wallet_id=wallet_id,
                    ref_id=load_id,
                    amount_cents=amount,
                    details={"classification": "NON_REDEEMABLE_TEST_CREDIT", "one_time": True},
                    now=ts,
                )
                self.db.conn.commit()
                return voucher
            except Exception:
                self.db.conn.rollback()
                raise

    # ------------------------------------------------------------------
    # 2. Carga Pix Simulada (On-Ramp -> Emissão de LoadVoucher Assinado)
    # ------------------------------------------------------------------
    def create_pix_load(
        self, wallet_id: str, amount_cents: int, *, now: int | None = None
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ProtocolError("Valor de carga Pix deve ser inteiro positivo em centavos.")
        if amount_cents > 10_000_000:
            raise ProtocolError("Valor excede teto de carga sandbox (R$ 100.000,00).")

        with self.db._lock:
            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (wallet_id,)
            ).fetchone()
            if wallet is None:
                raise ProtocolError("Carteira não encontrada.")
            if wallet["status"] == "FROZEN_FRAUD":
                raise AccountFrozenError("Conta congelada por fraude; cargas bloqueadas.")

            load_id = f"lod_{secrets.token_hex(8)}"
            pix_txid = f"NXBRPIX{secrets.token_hex(10).upper()}"
            pix_copy_paste = (
                f"00020126580014br.gov.bcb.pix0136nxbr-custodia-sandbox@nxbr.local"
                f"520400005303986540{amount_cents / 100:.2f}5802BR5914NXBR CUSTODIA"
                f"6009SAO PAULO62290525{pix_txid}6304NXBR"
            )
            self.db.conn.execute(
                """
                INSERT INTO pix_loads
                    (load_id, pix_txid, wallet_id, amount_cents, status, pix_copy_paste, created_at)
                VALUES (?, ?, ?, ?, 'PENDING_PIX', ?, ?)
                """,
                (load_id, pix_txid, wallet_id, amount_cents, pix_copy_paste, ts),
            )
            self.db.conn.commit()
            return {
                "load_id": load_id,
                "pix_txid": pix_txid,
                "wallet_id": wallet_id,
                "amount_cents": amount_cents,
                "status": "PENDING_PIX",
                "pix_copy_paste": pix_copy_paste,
            }

    def redeem_one_time_credit_code(
        self, *, wallet_id: str, code: str, now: int | None = None
    ) -> LoadVoucher:
        """Resgata o código global de crédito promocional uma única vez no servidor."""
        configured = os.environ.get("NXBR_ONE_TIME_CREDIT_CODE", "").strip()
        if not configured:
            raise ProtocolError("Resgate por código ainda não foi configurado.")
        supplied = code.strip().upper()
        if not supplied or not secrets.compare_digest(supplied, configured.upper()):
            raise AuthenticationError("Código de crédito inválido.")
        ts = int(time.time()) if now is None else int(now)
        code_hash = sha256_hex(supplied.encode("utf-8"))
        load_id = "code_" + secrets.token_hex(12)
        pix_txid = "NXBRCODE" + secrets.token_hex(10).upper()
        amount_cents = 100_000  # 1.000 NXBR = R$ 1.000,00

        with self.db._lock:
            self.db.conn.execute("BEGIN IMMEDIATE")
            try:
                used = self.db.conn.execute(
                    "SELECT wallet_id, load_id FROM redeemed_credit_codes WHERE code_hash = ?", (code_hash,)
                ).fetchone()
                if used is not None:
                    if used["wallet_id"] != wallet_id:
                        raise ReplayAttackError("Este código de crédito já foi utilizado em outra carteira.")
                    existing = self.db.conn.execute(
                        "SELECT voucher_json FROM pix_loads WHERE load_id = ?", (used["load_id"],)
                    ).fetchone()
                    if existing is None or not existing["voucher_json"]:
                        raise ReplayAttackError("O código já foi consumido e o voucher não está disponível.")
                    self.db.conn.commit()
                    return LoadVoucher.model_validate_json(existing["voucher_json"])
                wallet = self.db.conn.execute(
                    "SELECT status FROM wallets WHERE wallet_id = ?", (wallet_id,)
                ).fetchone()
                if wallet is None:
                    raise ProtocolError("Carteira não encontrada.")
                if wallet["status"] != "ACTIVE":
                    raise AccountFrozenError("Carteira indisponível para receber crédito.")
                voucher = self.ca.issue_load_voucher(
                    load_id=load_id,
                    pix_txid=pix_txid,
                    wallet_id=wallet_id,
                    amount_cents=amount_cents,
                    now=ts,
                )
                self.db.conn.execute(
                    """INSERT INTO redeemed_credit_codes
                       (code_hash, wallet_id, load_id, amount_cents, redeemed_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (code_hash, wallet_id, load_id, amount_cents, ts),
                )
                self.db.conn.execute(
                    """INSERT INTO pix_loads
                       (load_id, pix_txid, wallet_id, amount_cents, status,
                        pix_copy_paste, voucher_json, created_at, confirmed_at)
                       VALUES (?, ?, ?, ?, 'CONFIRMED', 'CREDIT_CODE', ?, ?, ?)""",
                    (load_id, pix_txid, wallet_id, amount_cents,
                     voucher.model_dump_json(), ts, ts),
                )
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents = server_balance_cents + ?, last_sync_at = ? WHERE wallet_id = ?",
                    (amount_cents, ts, wallet_id),
                )
                self.db.append_audit(
                    event_type="NXBR_CREDIT_CODE_REDEEMED",
                    wallet_id=wallet_id,
                    ref_id=load_id,
                    amount_cents=amount_cents,
                    details={"code_hash": code_hash, "source": "one_time_credit_code"},
                    now=ts,
                )
                self.db.conn.commit()
                return voucher
            except Exception:
                self.db.conn.rollback()
                raise

    def get_pix_load_status(self, load_id: str) -> dict[str, Any]:
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT load_id, pix_txid, wallet_id, amount_cents, status, pix_copy_paste, voucher_json, created_at, confirmed_at FROM pix_loads WHERE load_id = ?",
                (load_id,),
            ).fetchone()
            if row is None:
                raise ProtocolError("Cobrança Pix não encontrada.")
            return {
                "load_id": row["load_id"],
                "pix_txid": row["pix_txid"],
                "wallet_id": row["wallet_id"],
                "amount_cents": row["amount_cents"],
                "status": row["status"],
                "pix_copy_paste": row["pix_copy_paste"],
                "load_voucher": json.loads(row["voucher_json"]) if row["voucher_json"] else None,
                "created_at": row["created_at"],
                "confirmed_at": row["confirmed_at"],
            }

    def confirm_pix_load(self, load_id: str, *, now: int | None = None) -> LoadVoucher:
        ts = int(time.time()) if now is None else int(now)
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT * FROM pix_loads WHERE load_id = ?", (load_id,)
            ).fetchone()
            if row is None:
                raise ProtocolError("Cobrança Pix não encontrada.")
            if row["status"] == "CONFIRMED":
                return LoadVoucher.model_validate_json(row["voucher_json"])

            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (row["wallet_id"],)
            ).fetchone()
            if wallet is None or wallet["status"] == "FROZEN_FRAUD":
                raise AccountFrozenError("Conta indisponível ou congelada por fraude.")

            voucher = self.ca.issue_load_voucher(
                load_id=row["load_id"],
                pix_txid=row["pix_txid"],
                wallet_id=row["wallet_id"],
                amount_cents=row["amount_cents"],
                now=ts,
            )
            self.db.conn.execute(
                """
                UPDATE pix_loads
                SET status = 'CONFIRMED', voucher_json = ?, confirmed_at = ?
                WHERE load_id = ?
                """,
                (voucher.model_dump_json(), ts, load_id),
            )
            self.db.conn.execute(
                """
                UPDATE wallets
                SET server_balance_cents = server_balance_cents + ?, last_sync_at = ?
                WHERE wallet_id = ?
                """,
                (row["amount_cents"], ts, row["wallet_id"]),
            )
            self.db.append_audit(
                event_type="PIX_LOAD_CONFIRMED",
                wallet_id=row["wallet_id"],
                ref_id=load_id,
                amount_cents=row["amount_cents"],
                details={"pix_txid": row["pix_txid"]},
                now=ts,
            )
            self.db.conn.commit()
            return voucher

    # ------------------------------------------------------------------
    # 3. Sincronização, Conciliação Cruzada e Detecção Forense de Fraude
    # ------------------------------------------------------------------
    def _record_fraud_and_freeze(
        self,
        *,
        fraud_type: str,
        wallet_id: str,
        device_id: str,
        cert_serial: str,
        details: str,
        evidence_tx_ids: list[str],
        evidence_signatures: list[str],
        now: int,
    ) -> FraudProof:
        proof = self.ca.sign_fraud_proof(
            fraud_type=fraud_type,
            wallet_id=wallet_id,
            device_id=device_id,
            details=details,
            evidence_tx_ids=evidence_tx_ids,
            evidence_signatures=evidence_signatures,
            now=now,
        )
        self.db.conn.execute(
            """
            INSERT INTO fraud_proofs (proof_id, fraud_type, wallet_id, device_id, detected_at, proof_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (proof.proof_id, fraud_type, wallet_id, device_id, now, proof.model_dump_json()),
        )
        self.db.conn.execute(
            "UPDATE wallets SET status = 'FROZEN_FRAUD' WHERE wallet_id = ?",
            (wallet_id,),
        )
        self.db.conn.execute(
            """
            UPDATE certificates
            SET revoked = 1, revoked_at = COALESCE(revoked_at, ?),
                revoke_reason = COALESCE(revoke_reason, 'DOUBLE_SPEND')
            WHERE cert_serial = ? OR wallet_id = ?
            """,
            (now, cert_serial, wallet_id),
        )
        self._rebuild_and_bump_crl(now=now)
        self.db.append_audit(
            event_type="FRAUD_DETECTED",
            wallet_id=wallet_id,
            ref_id=proof.proof_id,
            amount_cents=0,
            details={"fraud_type": fraud_type, "evidence_tx_ids": evidence_tx_ids, "details": details},
            now=now,
        )
        return proof

    def sync_wallet(
        self, envelope: SyncEnvelope, *, now: int | None = None
    ) -> dict[str, Any]:
        """Autoridade central da fase 1: valida e liquida transações assinadas; prepara resposta compatível com validadores externos na fase 2."""
        ts = int(time.time()) if now is None else int(now)

        with self.db._lock:
            crl = self.get_latest_crl()
            # 1. Verifica assinatura do envelope, frescor e bloqueia dispositivos revogados/roubados
            verify_sync_envelope(envelope, self.ca.public_key_hex, crl=crl, now=ts)

            # 2. Anti-replay de envelope de sincronização
            seen_nonce = self.db.conn.execute(
                "SELECT sync_nonce FROM used_sync_nonces WHERE sync_nonce = ?",
                (envelope.sync_nonce,),
            ).fetchone()
            if seen_nonce is not None:
                raise ReplayAttackError("Envelope de sincronização reutilizado (sync_nonce repetido).")

            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (envelope.wallet_id,)
            ).fetchone()
            if wallet is None:
                raise ProtocolError("Carteira não registrada no servidor.")
            if wallet["status"] == "FROZEN_FRAUD":
                raise AccountFrozenError(
                    "Carteira congelada por detecção de fraude (gasto duplo/clonagem)."
                )

            self.db.conn.execute(
                "INSERT INTO used_sync_nonces (sync_nonce, wallet_id, used_at) VALUES (?, ?, ?)",
                (envelope.sync_nonce, envelope.wallet_id, ts),
            )

            confirmed_tx_ids: list[str] = []
            rejected_txs: list[dict[str, str]] = []
            fraud_proofs: list[FraudProof] = []
            touched_senders: set[str] = set()

            # Ordena transações por timestamp e seq_counter para respeitar causalidade multi-salto
            ordered_txs = sorted(
                envelope.transactions, key=lambda t: (t.tx_timestamp, t.seq_counter)
            )

            for tx in ordered_txs:
                # Verifica integridade matemática do Token 2 (permite inspecionar revogados para forense)
                try:
                    verify_payment_token(
                        tx,
                        self.ca.public_key_hex,
                        crl=None,
                        now=ts,
                        check_expiry=False,
                        check_revocation=False,
                    )
                except Exception as exc:
                    rejected_txs.append({"tx_id": tx.tx_id, "reason": str(exc)})
                    continue

                # Valida que ambos os participantes existem
                sender_row = self.db.conn.execute(
                    "SELECT * FROM wallets WHERE wallet_id = ?", (tx.sender_id,)
                ).fetchone()
                receiver_row = self.db.conn.execute(
                    "SELECT * FROM wallets WHERE wallet_id = ?", (tx.receiver_id,)
                ).fetchone()
                if sender_row is None or receiver_row is None:
                    rejected_txs.append({"tx_id": tx.tx_id, "reason": "Participante inexistente."})
                    continue

                # Caso 1: Transação já conhecida (Prova Mútua / Idempotência!)
                existing_tx = self.db.conn.execute(
                    "SELECT * FROM settled_transactions WHERE tx_id = ?", (tx.tx_id,)
                ).fetchone()
                if existing_tx is not None:
                    prev_tok = PaymentToken.model_validate_json(existing_tx["token_json"])
                    if not constant_time_equals(prev_tok.signature, tx.signature):
                        proof = self._record_fraud_and_freeze(
                            fraud_type="SEQ_COUNTER_FORK",
                            wallet_id=tx.sender_id,
                            device_id=tx.sender_cert.device_id,
                            cert_serial=tx.sender_cert.cert_serial,
                            details=f"Colisão de tx_id {tx.tx_id} com assinaturas divergentes.",
                            evidence_tx_ids=[tx.tx_id],
                            evidence_signatures=[prev_tok.signature, tx.signature],
                            now=ts,
                        )
                        fraud_proofs.append(proof)
                        rejected_txs.append({"tx_id": tx.tx_id, "reason": "FRAUD_TX_FORK"})
                        continue

                    if envelope.wallet_id == tx.sender_id:
                        self.db.conn.execute(
                            "UPDATE settled_transactions SET sender_synced = 1 WHERE tx_id = ?",
                            (tx.tx_id,),
                        )
                    if envelope.wallet_id == tx.receiver_id:
                        self.db.conn.execute(
                            "UPDATE settled_transactions SET receiver_synced = 1 WHERE tx_id = ?",
                            (tx.tx_id,),
                        )
                    confirmed_tx_ids.append(tx.tx_id)
                    continue

                # Caso 2: DETECÇÃO FORENSE DE CLONAGEM / FORK DE seq_counter!
                conflict = self.db.conn.execute(
                    """
                    SELECT * FROM settled_transactions
                    WHERE sender_id = ? AND seq_counter = ? AND tx_id != ?
                    """,
                    (tx.sender_id, tx.seq_counter, tx.tx_id),
                ).fetchone()
                if conflict is not None:
                    conflict_tok = PaymentToken.model_validate_json(conflict["token_json"])
                    proof = self._record_fraud_and_freeze(
                        fraud_type="SEQ_COUNTER_FORK",
                        wallet_id=tx.sender_id,
                        device_id=tx.sender_cert.device_id,
                        cert_serial=tx.sender_cert.cert_serial,
                        details=(
                            f"Clonagem/Gasto Duplo comprovado! Mesma chave assinou duas transações "
                            f"distintas ({conflict['tx_id']} e {tx.tx_id}) com seq_counter={tx.seq_counter}."
                        ),
                        evidence_tx_ids=[conflict["tx_id"], tx.tx_id],
                        evidence_signatures=[conflict_tok.signature, tx.signature],
                        now=ts,
                    )
                    fraud_proofs.append(proof)
                    rejected_txs.append(
                        {
                            "tx_id": tx.tx_id,
                            "reason": f"DOUBLE_SPEND_FORK (seq={tx.seq_counter})",
                        }
                    )
                    continue

                # Caso 3: Certificado do pagador foi revogado (ex.: celular roubado gastou offline)
                latest_crl = self.get_latest_crl()
                cert_revoked = latest_crl.is_revoked(
                    tx.sender_cert.cert_serial, tx.sender_cert.device_id
                )
                if cert_revoked:
                    # Verifica se há saldo em quarentena para cobrir gasto ocorrido antes do bloqueio físico
                    if sender_row["status"] == "QUARANTINE" and sender_row["quarantined_cents"] >= tx.amount_cents:
                        self.db.conn.execute(
                            "UPDATE wallets SET quarantined_cents = quarantined_cents - ? WHERE wallet_id = ?",
                            (tx.amount_cents, tx.sender_id),
                        )
                        self.db.conn.execute(
                            "UPDATE wallets SET server_balance_cents = server_balance_cents + ? WHERE wallet_id = ?",
                            (tx.amount_cents, tx.receiver_id),
                        )
                        self.db.conn.execute(
                            """
                            INSERT INTO settled_transactions
                                (tx_id, charge_id, sender_id, receiver_id, amount_cents, seq_counter,
                                 prev_tx_hash, short_code, tx_timestamp, token_json,
                                 sender_synced, receiver_synced, status, first_seen_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SETTLED_QUARANTINE', ?)
                            """,
                            (
                                tx.tx_id,
                                tx.charge_id,
                                tx.sender_id,
                                tx.receiver_id,
                                tx.amount_cents,
                                tx.seq_counter,
                                tx.prev_tx_hash,
                                tx.short_code,
                                tx.tx_timestamp,
                                tx.model_dump_json(),
                                1 if envelope.wallet_id == tx.sender_id else 0,
                                1 if envelope.wallet_id == tx.receiver_id else 0,
                                ts,
                            ),
                        )
                        self.db.append_audit(
                            event_type="QUARANTINE_SETTLED_TX",
                            wallet_id=tx.sender_id,
                            ref_id=tx.tx_id,
                            amount_cents=tx.amount_cents,
                            details={"receiver_id": tx.receiver_id, "short_code": tx.short_code},
                            now=ts,
                        )
                        confirmed_tx_ids.append(tx.tx_id)
                        continue
                    else:
                        proof = self.ca.sign_fraud_proof(
                            fraud_type="REVOKED_OFFLINE_SPEND",
                            wallet_id=tx.sender_id,
                            device_id=tx.sender_cert.device_id,
                            details="Dispositivo revogado/roubado tentou movimentar saldo sem lastro em quarentena.",
                            evidence_tx_ids=[tx.tx_id],
                            evidence_signatures=[tx.signature],
                            now=ts,
                        )
                        self.db.conn.execute(
                            """
                            INSERT INTO fraud_proofs
                                (proof_id, fraud_type, wallet_id, device_id, detected_at, proof_json)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                proof.proof_id,
                                proof.fraud_type,
                                tx.sender_id,
                                tx.sender_cert.device_id,
                                ts,
                                proof.model_dump_json(),
                            ),
                        )
                        fraud_proofs.append(proof)
                        rejected_txs.append(
                            {"tx_id": tx.tx_id, "reason": "REVOKED_DEVICE_OFFLINE_SPEND"}
                        )
                        continue

                # Caso 4: Liquidação legítima atômica (débito no pagador, crédito no recebedor)
                self.db.conn.execute(
                    """
                    INSERT INTO settled_transactions
                        (tx_id, charge_id, sender_id, receiver_id, amount_cents, seq_counter,
                         prev_tx_hash, short_code, tx_timestamp, token_json,
                         sender_synced, receiver_synced, status, first_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'SETTLED', ?)
                    """,
                    (
                        tx.tx_id,
                        tx.charge_id,
                        tx.sender_id,
                        tx.receiver_id,
                        tx.amount_cents,
                        tx.seq_counter,
                        tx.prev_tx_hash,
                        tx.short_code,
                        tx.tx_timestamp,
                        tx.model_dump_json(),
                        1 if envelope.wallet_id == tx.sender_id else 0,
                        1 if envelope.wallet_id == tx.receiver_id else 0,
                        ts,
                    ),
                )
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents = server_balance_cents - ? WHERE wallet_id = ?",
                    (tx.amount_cents, tx.sender_id),
                )
                self.db.conn.execute(
                    "UPDATE wallets SET server_balance_cents = server_balance_cents + ? WHERE wallet_id = ?",
                    (tx.amount_cents, tx.receiver_id),
                )
                self.db.append_audit(
                    event_type="OFFLINE_TX_SETTLED",
                    wallet_id=tx.sender_id,
                    ref_id=tx.tx_id,
                    amount_cents=tx.amount_cents,
                    details={
                        "receiver_id": tx.receiver_id,
                        "seq_counter": tx.seq_counter,
                        "prev_tx_hash": tx.prev_tx_hash,
                        "short_code": tx.short_code,
                    },
                    now=ts,
                )
                confirmed_tx_ids.append(tx.tx_id)
                touched_senders.add(tx.sender_id)

            # Verifica saldo negativo (overdraft / falsificação de saldo) para o remetente que acabou de sincronizar
            if envelope.wallet_id in touched_senders:
                post_wallet = self.db.conn.execute(
                    "SELECT * FROM wallets WHERE wallet_id = ?", (envelope.wallet_id,)
                ).fetchone()
                if post_wallet is not None and post_wallet["server_balance_cents"] < 0:
                    proof = self._record_fraud_and_freeze(
                        fraud_type="OVERDRAFT_DOUBLE_SPEND",
                        wallet_id=envelope.wallet_id,
                        device_id=envelope.device_id,
                        cert_serial=envelope.wallet_cert.cert_serial,
                        details=(
                            f"Saldo conciliado negativo ({post_wallet['server_balance_cents']} centavos): "
                            f"gasto acima do lastro real detectado."
                        ),
                        evidence_tx_ids=confirmed_tx_ids,
                        evidence_signatures=[envelope.signature],
                        now=ts,
                    )
                    fraud_proofs.append(proof)

            self.db.conn.execute(
                "UPDATE wallets SET last_sync_at = ? WHERE wallet_id = ?",
                (ts, envelope.wallet_id),
            )
            self.db.conn.commit()

            updated = self.db.conn.execute(
                "SELECT server_balance_cents, status FROM wallets WHERE wallet_id = ?",
                (envelope.wallet_id,),
            ).fetchone()
            return {
                "authorization": {
                    "mode": "CENTRAL",
                    "authority": "NXBR_SERVER",
                    "decision": "AUTHORIZED" if not rejected_txs else "PARTIAL",
                    "consensus_required": False,
                    "external_validators_enabled": False,
                    "protocol_version": 1,
                },
                "wallet_id": envelope.wallet_id,
                "wallet_status": updated["status"],
                "reconciled_balance_cents": updated["server_balance_cents"],
                "confirmed_tx_ids": confirmed_tx_ids,
                "rejected_txs": rejected_txs,
                "fraud_proofs": [fp.model_dump() for fp in fraud_proofs],
                "latest_crl": self.get_latest_crl(),
                "server_timestamp": ts,
            }

    # ------------------------------------------------------------------
    # 4. Roubo / Perda: Recuperação de Identidade + CRL + Quarentena (3 Pilares)
    # ------------------------------------------------------------------
    def report_theft_and_recover(
        self,
        *,
        wallet_id: str,
        recovery_code: str,
        new_device_id: str,
        new_public_key_hex: str,
        reason: str = "THEFT",
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if reason not in ("THEFT", "LOSS", "COMPROMISED"):
            raise ProtocolError("Motivo inválido; use THEFT, LOSS ou COMPROMISED.")

        try:
            pub_bytes = bytes.fromhex(new_public_key_hex)
        except ValueError as exc:
            raise ProtocolError("Nova chave pública hexadecimal inválida.") from exc
        if len(pub_bytes) != 32:
            raise ProtocolError("Nova chave pública Ed25519 deve ter 32 bytes.")

        with self.db._lock:
            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (wallet_id,)
            ).fetchone()
            if wallet is None:
                raise ProtocolError("Carteira não encontrada.")
            if wallet["status"] == "FROZEN_FRAUD":
                raise AccountFrozenError("Conta congelada por fraude exige análise manual.")

            # Pilar 1: Verificação de identidade em tempo constante
            provided_hash = sha256_hex(
                f"NXBR:REC:{wallet_id}:{recovery_code.strip()}".encode("utf-8")
            )
            if not constant_time_equals(provided_hash, wallet["recovery_secret_hash"]):
                raise AuthenticationError("Código de recuperação KYC inválido.")

            # Código de recuperação é de uso único: rotaciona antes de concluir a recuperação.
            new_recovery_code = f"REC-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
            new_recovery_hash = sha256_hex(f"NXBR:REC:{wallet_id}:{new_recovery_code}".encode("utf-8"))

            # Pilar 2: Revogação imediata do certificado/aparelho roubado + nova CRL assinada
            old_cert_serial = wallet["active_cert_serial"]
            old_device_id = wallet["active_device_id"]
            self.db.conn.execute(
                """
                UPDATE certificates
                SET revoked = 1, revoked_at = ?, revoke_reason = ?
                WHERE cert_serial = ?
                """,
                (ts, reason, old_cert_serial),
            )
            new_crl = self._rebuild_and_bump_crl(now=ts)

            # Pilar 3: Coloca saldo sincronizado atual em quarentena durante janela de conciliação
            quarantined_amount = max(0, int(wallet["server_balance_cents"]))
            release_at = ts + self.quarantine_seconds

            new_cert = self.ca.issue_certificate(
                wallet_id=wallet_id,
                holder_name=wallet["holder_name"],
                role=wallet["role"],
                device_id=new_device_id,
                public_key_hex=new_public_key_hex,
                now=ts,
            )
            self.db.conn.execute(
                """
                INSERT INTO certificates
                    (cert_serial, wallet_id, device_id, public_key, cert_json, issued_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                """,
                (
                    new_cert.cert_serial,
                    wallet_id,
                    new_device_id,
                    new_public_key_hex,
                    new_cert.model_dump_json(),
                    new_cert.issued_at,
                    new_cert.expires_at,
                ),
            )
            self.db.conn.execute(
                """
                UPDATE wallets
                SET status = 'QUARANTINE',
                    active_device_id = ?,
                    active_cert_serial = ?,
                    active_public_key = ?,
                    server_balance_cents = server_balance_cents - ?,
                    quarantined_cents = quarantined_cents + ?,
                    quarantine_release_at = ?
                WHERE wallet_id = ?
                """,
                (
                    new_device_id,
                    new_cert.cert_serial,
                    new_public_key_hex,
                    quarantined_amount,
                    quarantined_amount,
                    release_at,
                    wallet_id,
                ),
            )
            self.db.conn.execute(
                "UPDATE wallets SET recovery_secret_hash = ? WHERE wallet_id = ?",
                (new_recovery_hash, wallet_id),
            )
            self.db.append_audit(
                event_type="THEFT_REVOKED_AND_QUARANTINED",
                wallet_id=wallet_id,
                ref_id=old_cert_serial,
                amount_cents=quarantined_amount,
                details={
                    "old_device_id": old_device_id,
                    "new_device_id": new_device_id,
                    "new_cert_serial": new_cert.cert_serial,
                    "release_at": release_at,
                },
                now=ts,
            )
            self.db.conn.commit()
            return {
                "wallet_id": wallet_id,
                "revoked_cert_serial": old_cert_serial,
                "new_certificate": new_cert,
                "new_recovery_code": new_recovery_code,
                "crl": new_crl,
                "quarantined_cents": quarantined_amount,
                "quarantine_release_at": release_at,
            }

    def release_quarantine(
        self, wallet_id: str, *, now: int | None = None
    ) -> dict[str, Any]:
        """Libera o saldo não comprometido após a janela de conciliação da quarentena."""
        ts = int(time.time()) if now is None else int(now)
        with self.db._lock:
            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (wallet_id,)
            ).fetchone()
            if wallet is None:
                raise ProtocolError("Carteira não encontrada.")
            if wallet["status"] != "QUARANTINE":
                raise ProtocolError("Carteira não está em período de quarentena.")
            if ts < wallet["quarantine_release_at"]:
                remaining = wallet["quarantine_release_at"] - ts
                raise ProtocolError(
                    f"Quarentena ainda ativa: aguarde {remaining} segundos para liberação segura."
                )

            safe_cents = int(wallet["quarantined_cents"])
            voucher: LoadVoucher | None = None
            if safe_cents > 0:
                load_id = f"qrl_{secrets.token_hex(8)}"
                voucher = self.ca.issue_load_voucher(
                    load_id=load_id,
                    pix_txid=f"QUARANTINE_RELEASE_{secrets.token_hex(6).upper()}",
                    wallet_id=wallet_id,
                    amount_cents=safe_cents,
                    now=ts,
                )
            self.db.conn.execute(
                """
                UPDATE wallets
                SET status = 'ACTIVE',
                    server_balance_cents = server_balance_cents + ?,
                    quarantined_cents = 0,
                    quarantine_release_at = 0
                WHERE wallet_id = ?
                """,
                (safe_cents, wallet_id),
            )
            self.db.append_audit(
                event_type="QUARANTINE_RELEASED",
                wallet_id=wallet_id,
                ref_id=voucher.load_id if voucher else "ZERO_RELEASE",
                amount_cents=safe_cents,
                details={"released_cents": safe_cents},
                now=ts,
            )
            self.db.conn.commit()
            return {
                "wallet_id": wallet_id,
                "released_cents": safe_cents,
                "load_voucher": voucher,
            }

    # ------------------------------------------------------------------
    # 5. Saque Pix (Off-Ramp Autenticado por Assinatura Ed25519 Zero-Trust)
    # ------------------------------------------------------------------
    def withdraw_pix(
        self,
        *,
        wallet_id: str,
        pix_key: str,
        amount_cents: int,
        request_nonce: str,
        timestamp: int,
        signature_hex: str,
        now: int | None = None,
    ) -> dict[str, Any]:
        ts = int(time.time()) if now is None else int(now)
        if amount_cents <= 0:
            raise ProtocolError("Valor de saque deve ser positivo.")
        if abs(ts - timestamp) > 300:
            raise ProtocolError("Requisição de saque expirada (anti-replay).")

        with self.db._lock:
            seen = self.db.conn.execute(
                "SELECT sync_nonce FROM used_sync_nonces WHERE sync_nonce = ?",
                (request_nonce,),
            ).fetchone()
            if seen is not None:
                raise ReplayAttackError("Requisição de saque duplicada (nonce já usado).")

            wallet = self.db.conn.execute(
                "SELECT * FROM wallets WHERE wallet_id = ?", (wallet_id,)
            ).fetchone()
            if wallet is None:
                raise ProtocolError("Carteira não encontrada.")
            if wallet["status"] != "ACTIVE":
                raise AccountFrozenError(
                    f"Saque indisponível enquanto a conta estiver em status {wallet['status']}."
                )

            # Verifica assinatura Ed25519 da chave ativa da carteira (Zero-Trust!)
            signable = {
                "action": "PIX_WITHDRAW",
                "wallet_id": wallet_id,
                "pix_key": pix_key,
                "amount_cents": amount_cents,
                "request_nonce": request_nonce,
                "timestamp": timestamp,
            }
            ed25519_verify(
                wallet["active_public_key"], DOMAIN_API, signable, signature_hex
            )

            if wallet["server_balance_cents"] < amount_cents:
                raise InsufficientFundsError(
                    f"Saldo conciliado insuficiente ({wallet['server_balance_cents']} centavos). "
                    "Sincronize suas transações offline antes de sacar."
                )

            # Tarifa própria NxBr zerada: o destinatário recebe o valor integral solicitado.
            # Eventuais custos cobrados pelo PSP externo não são tarifa NxBr e dependem do contrato do provedor.
            fee_cents = 0
            net_cents = amount_cents
            withdraw_id = f"wdw_{secrets.token_hex(8)}"

            self.db.conn.execute(
                "INSERT INTO used_sync_nonces (sync_nonce, wallet_id, used_at) VALUES (?, ?, ?)",
                (request_nonce, wallet_id, ts),
            )
            self.db.conn.execute(
                "UPDATE wallets SET server_balance_cents = server_balance_cents - ? WHERE wallet_id = ?",
                (amount_cents, wallet_id),
            )
            self.db.conn.execute(
                """
                INSERT INTO pix_withdrawals
                    (withdraw_id, wallet_id, pix_key, gross_cents, fee_cents, net_cents, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'SETTLED', ?)
                """,
                (withdraw_id, wallet_id, pix_key, amount_cents, fee_cents, net_cents, ts),
            )
            self.db.append_audit(
                event_type="PIX_WITHDRAWAL",
                wallet_id=wallet_id,
                ref_id=withdraw_id,
                amount_cents=amount_cents,
                details={"pix_key": pix_key, "fee_cents": fee_cents, "net_cents": net_cents},
                now=ts,
            )
            self.db.conn.commit()
            return {
                "withdraw_id": withdraw_id,
                "wallet_id": wallet_id,
                "pix_key": pix_key,
                "gross_cents": amount_cents,
                "fee_cents": fee_cents,
                "net_cents": net_cents,
                "status": "SETTLED",
            }

    # ------------------------------------------------------------------
    # 6. Consultas & Auditoria Global (Invariante de Custódia Zero-Sum)
    # ------------------------------------------------------------------
    def list_wallets(self) -> list[dict[str, Any]]:
        with self.db._lock:
            rows = self.db.conn.execute(
                """
                SELECT wallet_id, holder_name, role, status, active_device_id,
                       active_cert_serial, server_balance_cents, quarantined_cents,
                       quarantine_release_at, last_sync_at, created_at
                FROM wallets ORDER BY created_at ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_wallet(self, wallet_id: str) -> dict[str, Any]:
        with self.db._lock:
            row = self.db.conn.execute(
                """
                SELECT wallet_id, holder_name, role, status, active_device_id,
                       active_cert_serial, active_public_key, server_balance_cents,
                       quarantined_cents, quarantine_release_at, last_sync_at, created_at
                FROM wallets WHERE wallet_id = ?
                """,
                (wallet_id,),
            ).fetchone()
            if row is None:
                raise ProtocolError("Carteira não encontrada.")
            return dict(row)

    def get_audit_report(self) -> dict[str, Any]:
        """Auditoria criptográfica completa + invariante de conservação monetária (Zero-Sum)."""
        with self.db._lock:
            chain_ok, total_events = self.db.verify_audit_ledger_integrity()
            total_loads = self.db.conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM pix_loads WHERE status = 'CONFIRMED'"
            ).fetchone()[0]
            total_withdrawals = self.db.conn.execute(
                "SELECT COALESCE(SUM(gross_cents), 0) FROM pix_withdrawals WHERE status = 'SETTLED'"
            ).fetchone()[0]
            total_fees = self.db.conn.execute(
                "SELECT COALESCE(SUM(fee_cents), 0) FROM pix_withdrawals WHERE status = 'SETTLED'"
            ).fetchone()[0]
            wallet_totals = self.db.conn.execute(
                """
                SELECT COALESCE(SUM(server_balance_cents), 0) AS active_sum,
                       COALESCE(SUM(quarantined_cents), 0) AS quar_sum
                FROM wallets
                """
            ).fetchone()
            visual_total = self.db.conn.execute(
                "SELECT COALESCE(SUM(balance_cents), 0) FROM visual_objects WHERE status = 'ACTIVE'"
            ).fetchone()[0]
            fee_total = self.db.conn.execute(
                "SELECT COALESCE(balance_cents, 0) FROM network_fee_pool WHERE id = 1"
            ).fetchone()[0]
            test_credit_supply = self.db.conn.execute(
                "SELECT COALESCE(SUM(amount_cents), 0) FROM test_credit_grants"
            ).fetchone()[0]
            circulating_gross = (
                int(wallet_totals["active_sum"]) + int(wallet_totals["quar_sum"])
                + int(visual_total) + int(fee_total)
            )
            circulating_cents = circulating_gross - int(test_credit_supply)
            expected_custody_cents = int(total_loads) - int(total_withdrawals)
            custody_balanced = circulating_cents == expected_custody_cents

            txs = [
                dict(r)
                for r in self.db.conn.execute(
                    """
                    SELECT tx_id, charge_id, sender_id, receiver_id, amount_cents,
                           seq_counter, short_code, sender_synced, receiver_synced,
                           status, tx_timestamp
                    FROM settled_transactions ORDER BY first_seen_at DESC LIMIT 100
                    """
                ).fetchall()
            ]
            frauds = [
                json.loads(r["proof_json"])
                for r in self.db.conn.execute(
                    "SELECT proof_json FROM fraud_proofs ORDER BY detected_at DESC"
                ).fetchall()
            ]
            crl = self.get_latest_crl()
            return {
                "audit_chain_valid": chain_ok,
                "audit_events_count": total_events,
                "custody_invariant_valid": custody_balanced,
                "total_pix_loads_cents": int(total_loads),
                "total_pix_withdrawals_cents": int(total_withdrawals),
                "total_offramp_fees_cents": int(total_fees),
                "circulating_supply_cents": circulating_cents,
                "test_credit_supply_cents": int(test_credit_supply),
                "test_credit_accounts": self.db.conn.execute("SELECT COUNT(*) FROM test_credit_grants").fetchone()[0],
                "expected_custody_cents": expected_custody_cents,
                "crl_version": crl.crl_version,
                "revoked_count": len(crl.revoked),
                "fraud_proofs_count": len(frauds),
                "fraud_proofs": frauds,
                "settled_transactions": txs,
            }
