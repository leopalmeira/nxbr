"""Email-verified wallet recovery for devices that are permanently lost.

Production activation is deliberately gated on explicit acknowledgement that the
NXBR database is backed by durable storage and SMTP is configured.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import smtplib
import time
import uuid
from email.message import EmailMessage

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..core.crypto import sha256_hex
from ..core.exceptions import AccountFrozenError


class RecoveryStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$")


class RecoveryCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$")
    code: str = Field(min_length=6, max_length=6, pattern=r"^[0-9]{6}$")
    new_device_id: str = Field(min_length=8, max_length=128)
    new_public_key_hex: str = Field(pattern=r"^[0-9a-f]{64}$")


def _email_hash(email: str) -> str:
    normalized = email.strip().lower()
    return sha256_hex(f"NXBR:DOC:{normalized}".encode("utf-8"))


def _send_code(email: str, code: str) -> None:
    host = os.environ["NXBR_SMTP_HOST"]
    port = int(os.environ.get("NXBR_SMTP_PORT", "587"))
    username = os.environ["NXBR_SMTP_USER"]
    password = os.environ["NXBR_SMTP_PASSWORD"]
    sender = os.environ["NXBR_SMTP_FROM"]
    message = EmailMessage()
    message["Subject"] = "Código de recuperação da carteira NXBR"
    message["From"] = sender
    message["To"] = email
    message.set_content(
        f"Seu código de recuperação NXBR é: {code}\n"
        "Ele expira em 10 minutos e só pode ser usado uma vez. "
        "Se você não solicitou esta recuperação, ignore esta mensagem."
    )
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
            smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            smtp.ehlo()
            smtp.starttls()
            smtp.ehlo()
            smtp.login(username, password)
            smtp.send_message(message)


def build_recovery_router(service) -> APIRouter:
    router = APIRouter(prefix="/api/v1/security/email-recovery", tags=["account-recovery"])
    db = service.db
    with db._lock:
        db.conn.execute(
            """CREATE TABLE IF NOT EXISTS email_recovery_challenges (
                challenge_id TEXT PRIMARY KEY,
                email_hash TEXT NOT NULL,
                wallet_id TEXT NOT NULL,
                code_hash TEXT NOT NULL,
                expires_at INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,
                consumed INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            )"""
        )
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_email_recovery_lookup "
            "ON email_recovery_challenges(email_hash, consumed, created_at)"
        )
        db.conn.commit()

    @router.post("/start")
    def start_recovery(req: RecoveryStartRequest) -> dict:
        if os.environ.get("NXBR_RECOVERY_ENABLED", "").lower() != "true" or os.environ.get("NXBR_RECOVERY_DB_ACK", "").lower() != "true":
            raise HTTPException(
                status_code=503,
                detail="Recuperação temporariamente indisponível: configure o banco persistente e habilite a recuperação.",
            )
        required = ("NXBR_SMTP_HOST", "NXBR_SMTP_USER", "NXBR_SMTP_PASSWORD", "NXBR_SMTP_FROM")
        if any(not os.environ.get(key) for key in required):
            raise HTTPException(status_code=503, detail="Envio de e-mail de recuperação não está configurado.")
        email = req.email.strip().lower()
        identity_hash = _email_hash(email)
        now = int(time.time())
        with db._lock:
            wallet = db.conn.execute(
                "SELECT wallet_id, status FROM wallets WHERE document_hash = ?",
                (identity_hash,),
            ).fetchone()
            if wallet is None or wallet["status"] == "FROZEN_FRAUD":
                # Identical public response avoids disclosing registered addresses.
                return {"status": "ACCEPTED", "message": "Se houver uma carteira elegível, enviaremos um código."}
            recent = db.conn.execute(
                "SELECT COUNT(*) FROM email_recovery_challenges WHERE email_hash = ? AND created_at > ?",
                (identity_hash, now - 3600),
            ).fetchone()[0]
            if recent >= 3:
                raise HTTPException(status_code=429, detail="Limite de solicitações atingido. Tente novamente mais tarde.")
            code = f"{secrets.randbelow(1_000_000):06d}"
            challenge_id = uuid.uuid4().hex
            db.conn.execute(
                """INSERT INTO email_recovery_challenges
                   (challenge_id, email_hash, wallet_id, code_hash, expires_at, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (challenge_id, identity_hash, wallet["wallet_id"],
                 hashlib.sha256(code.encode()).hexdigest(), now + 600, now),
            )
            db.conn.commit()
        try:
            _send_code(email, code)
        except Exception as exc:
            with db._lock:
                db.conn.execute("DELETE FROM email_recovery_challenges WHERE challenge_id = ?", (challenge_id,))
                db.conn.commit()
            raise HTTPException(status_code=503, detail="Não foi possível enviar o código. Tente novamente mais tarde.") from exc
        return {"status": "ACCEPTED", "message": "Se houver uma carteira elegível, enviaremos um código."}

    @router.post("/complete")
    def complete_recovery(req: RecoveryCompleteRequest) -> dict:
        if os.environ.get("NXBR_RECOVERY_ENABLED", "").lower() != "true" or os.environ.get("NXBR_RECOVERY_DB_ACK", "").lower() != "true":
            raise HTTPException(status_code=503, detail="Recuperação não está habilitada.")
        try:
            public_bytes = bytes.fromhex(req.new_public_key_hex)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Chave pública inválida.") from exc
        if len(public_bytes) != 32:
            raise HTTPException(status_code=422, detail="Chave pública inválida.")
        identity_hash = _email_hash(req.email)
        now = int(time.time())
        supplied_hash = hashlib.sha256(req.code.encode()).hexdigest()
        with db._lock:
            db.conn.execute("BEGIN IMMEDIATE")
            try:
                challenge = db.conn.execute(
                    """SELECT * FROM email_recovery_challenges
                       WHERE email_hash = ? AND consumed = 0
                       ORDER BY created_at DESC LIMIT 1""",
                    (identity_hash,),
                ).fetchone()
                if challenge is None or challenge["expires_at"] < now or challenge["attempts"] >= 5:
                    raise HTTPException(status_code=401, detail="Código inválido ou expirado.")
                if not secrets.compare_digest(supplied_hash, challenge["code_hash"]):
                    db.conn.execute(
                        "UPDATE email_recovery_challenges SET attempts = attempts + 1 WHERE challenge_id = ?",
                        (challenge["challenge_id"],),
                    )
                    db.conn.commit()
                    raise HTTPException(status_code=401, detail="Código inválido ou expirado.")
                wallet = db.conn.execute(
                    "SELECT * FROM wallets WHERE wallet_id = ?", (challenge["wallet_id"],)
                ).fetchone()
                if wallet is None or wallet["status"] == "FROZEN_FRAUD":
                    raise HTTPException(status_code=403, detail="Carteira indisponível para recuperação.")
                duplicate = db.conn.execute(
                    "SELECT wallet_id FROM wallets WHERE active_device_id = ? OR active_public_key = ?",
                    (req.new_device_id, req.new_public_key_hex),
                ).fetchone()
                if duplicate:
                    raise HTTPException(status_code=409, detail="Este aparelho ou chave já está vinculado a outra carteira.")
                old_cert = wallet["active_cert_serial"]
                old_device = wallet["active_device_id"]
                db.conn.execute(
                    "UPDATE certificates SET revoked = 1, revoked_at = ?, revoke_reason = 'EMAIL_RECOVERY' WHERE cert_serial = ?",
                    (now, old_cert),
                )
                new_cert = service.ca.issue_certificate(
                    wallet_id=wallet["wallet_id"], holder_name=wallet["holder_name"],
                    role=wallet["role"], device_id=req.new_device_id,
                    public_key_hex=req.new_public_key_hex, now=now,
                )
                db.conn.execute(
                    """INSERT INTO certificates
                       (cert_serial, wallet_id, device_id, public_key, cert_json, issued_at, expires_at, revoked)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                    (new_cert.cert_serial, wallet["wallet_id"], req.new_device_id,
                     req.new_public_key_hex, new_cert.model_dump_json(),
                     new_cert.issued_at, new_cert.expires_at),
                )
                confirmed = max(0, int(wallet["server_balance_cents"]))
                release_at = now + service.quarantine_seconds
                new_recovery_code = f"REC-{secrets.token_hex(4).upper()}-{secrets.token_hex(4).upper()}"
                new_recovery_hash = sha256_hex(
                    f"NXBR:REC:{wallet['wallet_id']}:{new_recovery_code}".encode()
                )
                db.conn.execute(
                    """UPDATE wallets SET status = 'QUARANTINE', active_device_id = ?,
                       active_cert_serial = ?, active_public_key = ?,
                       server_balance_cents = server_balance_cents - ?,
                       quarantined_cents = quarantined_cents + ?,
                       quarantine_release_at = ?, recovery_secret_hash = ?
                       WHERE wallet_id = ?""",
                    (req.new_device_id, new_cert.cert_serial, req.new_public_key_hex,
                     confirmed, confirmed, release_at, new_recovery_hash, wallet["wallet_id"]),
                )
                crl = service._rebuild_and_bump_crl(now=now)
                db.conn.execute(
                    "UPDATE email_recovery_challenges SET consumed = 1 WHERE challenge_id = ?",
                    (challenge["challenge_id"],),
                )
                db.append_audit(
                    event_type="EMAIL_RECOVERY_DEVICE_REPLACED",
                    wallet_id=wallet["wallet_id"], ref_id=old_cert,
                    amount_cents=confirmed,
                    details={"old_device_id": old_device, "new_device_id": req.new_device_id,
                             "new_cert_serial": new_cert.cert_serial, "release_at": release_at},
                    now=now,
                )
                db.conn.commit()
                return {
                    "status": "RECOVERED", "wallet_id": wallet["wallet_id"],
                    "new_certificate": new_cert.model_dump(),
                    "ca_public_key": service.ca.public_key_hex,
                    "crl": crl.model_dump(),
                    "quarantined_cents": confirmed,
                    "quarantine_release_at": release_at,
                    "new_recovery_code": new_recovery_code,
                    "message": "Aparelho antigo revogado. Saldo confirmado protegido em quarentena para conciliação.",
                }
            except HTTPException:
                if db.conn.in_transaction:
                    db.conn.rollback()
                raise
            except Exception:
                if db.conn.in_transaction:
                    db.conn.rollback()
                raise

    return router
