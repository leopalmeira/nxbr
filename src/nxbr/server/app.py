"""API REST FastAPI do Servidor Central NxBr + Servimento do PWA Offline."""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import os
import secrets
import time
from pathlib import Path
from typing import Any, Literal

import segno
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from ..core.exceptions import (
    AccountFrozenError,
    AuthenticationError,
    NxBrError,
    ReplayAttackError,
    RevokedDeviceError,
    SignatureVerificationError,
)
from ..core.models import OfflinePolicyLimits, SyncEnvelope
from .database import NxBrDatabase
from .security import SecurityHeadersMiddleware, SlidingWindowRateLimiter
from .service import NxBrServerService
from .recovery import build_recovery_router

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


class RegisterWalletRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    holder_name: str = Field(min_length=2, max_length=80)
    email: str | None = Field(default=None, min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str | None = Field(default=None, min_length=6, max_length=6, pattern=r"^\d{6}$")
    whatsapp: str | None = Field(default=None, min_length=10, max_length=24)
    document: str | None = Field(default=None, min_length=5, max_length=32)
    role: Literal["CLIENT", "MERCHANT", "SUPPLIER"]
    device_id: str = Field(min_length=8, max_length=128)
    public_key_hex: str = Field(pattern=r"^[0-9a-f]{64}$")
    wallet_id: str | None = Field(default=None, pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    limits: OfflinePolicyLimits | None = None


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")


class WalletBackupSaveRequest(LoginRequest):
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    salt_hex: str = Field(pattern=r"^[0-9a-f]{32}$")
    iv_hex: str = Field(pattern=r"^[0-9a-f]{24}$")
    cipher_b64: str = Field(min_length=32, max_length=5_500_000, pattern=r"^[A-Za-z0-9+/]+={0,2}$")


class WalletBackupRestoreRequest(LoginRequest):
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")


class CreatePixLoadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    amount_cents: int = Field(gt=0, le=10_000_000)


class ClaimTestCreditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")


class RedeemCreditCodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    code: str = Field(min_length=8, max_length=80)


class VisualCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    amount_cents: int = Field(gt=0, le=10_000_000)
    image_b64: str = Field(min_length=100, max_length=5_500_000)
    points: list[dict[str, int]] = Field(min_length=5, max_length=5)
    nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_cents: int = Field(gt=0, le=10_000_000)
    image_b64: str = Field(min_length=100, max_length=5_500_000)


class VisualInspectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    amount_cents: int = Field(gt=0, le=10_000_000)
    image_b64: str = Field(min_length=100, max_length=5_500_000)
    nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualPayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    customer_pin: str = Field(min_length=6, max_length=6, pattern=r"^\d{6}$")
    amount_cents: int = Field(gt=0, le=10_000_000)
    image_b64: str = Field(min_length=100, max_length=5_500_000)
    nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")

class VisualPinSetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    pin: str = Field(min_length=6,max_length=6,pattern=r"^\d{6}$")
    nonce: str = Field(min_length=32,max_length=64,pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualPaymentRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    amount_cents: int = Field(gt=0,le=10_000_000)
    image_b64: str = Field(min_length=100,max_length=5_500_000)
    nonce: str = Field(min_length=32,max_length=64,pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualPaymentApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    request_id: str = Field(min_length=8,max_length=64)
    customer_pin: str = Field(min_length=6,max_length=6,pattern=r"^\d{6}$")
    nonce: str = Field(min_length=32,max_length=64,pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualHistoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    nonce: str = Field(min_length=32,max_length=64,pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


class VisualRedeemRequest(VisualHistoryRequest):
    object_id: str = Field(min_length=8,max_length=64)

class VisualRefundRequest(VisualHistoryRequest):
    action: Literal["VISUAL_REFUND"]
    transaction_id: str = Field(min_length=8,max_length=64)
    amount_cents: int = Field(gt=0,le=10_000_000)

class WalletHistoryRequest(VisualHistoryRequest):
    pass


class WalletRefundRequest(VisualHistoryRequest):
    action: Literal["WALLET_REFUND"]
    transaction_type: Literal["WALLET_TRANSFER", "QR_PAYMENT"]
    transaction_id: str = Field(min_length=8, max_length=64)
    amount_cents: int = Field(gt=0, le=10_000_000)


class WalletTransferRequest(VisualHistoryRequest):
    # O cliente assina a operação incluindo "action" no payload. Este campo
    # precisa fazer parte do schema (extra="forbid" é herdado de VisualHistoryRequest),
    # caso contrário FastAPI rejeita toda transferência com HTTP 422 antes da
    # verificação criptográfica.
    action: Literal["WALLET_TRANSFER"]
    receiver_wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    amount_cents: int = Field(gt=0,le=10_000_000)


class ReportTheftRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    recovery_code: str = Field(min_length=8, max_length=64)
    new_device_id: str = Field(min_length=8, max_length=128)
    new_public_key_hex: str = Field(pattern=r"^[0-9a-f]{64}$")
    reason: Literal["THEFT", "LOSS", "COMPROMISED"] = "THEFT"


class WithdrawPixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wallet_id: str = Field(pattern=r"^NXBR-[A-Z0-9_-]{4,40}$")
    pix_key: str = Field(min_length=3, max_length=120)
    amount_cents: int = Field(gt=0, le=10_000_000)
    request_nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    timestamp: int = Field(gt=0)
    signature_hex: str = Field(pattern=r"^[0-9a-f]{128}$")


def _hash_login_password(password: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000, dklen=32)


def _status_code_for_error(exc: NxBrError) -> int:
    if isinstance(exc, (AuthenticationError, SignatureVerificationError)):
        return 401
    if isinstance(exc, (RevokedDeviceError, AccountFrozenError)):
        return 403
    if isinstance(exc, ReplayAttackError):
        return 409
    return 400


def create_app(
    *,
    db_path: str | Path | None = None,
    quarantine_seconds: int = 259_200,
    rate_limit_max: int = 300,
) -> FastAPI:
    resolved_db = db_path or os.environ.get(
        "NXBR_DB_PATH",
        str(Path.cwd() / "data" / "nxbr.db"),
    )
    database = NxBrDatabase(resolved_db)
    service = NxBrServerService(database, quarantine_seconds=quarantine_seconds)
    basic_auth = HTTPBasic(auto_error=False)

    app = FastAPI(
        title="NXBR — Rede P2P e Carteira Digital Experimental",
        version="0.2.0",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.nxbr_service = service
    app.state.nxbr_db = database
    app.include_router(build_recovery_router(service))

    app.add_middleware(
        SecurityHeadersMiddleware,
        rate_limiter=SlidingWindowRateLimiter(max_requests=rate_limit_max, window_seconds=60),
    )

    @app.exception_handler(NxBrError)
    async def nxbr_error_handler(_request: Request, exc: NxBrError) -> JSONResponse:
        return JSONResponse(
            status_code=_status_code_for_error(exc),
            content={"error": exc.code, "detail": str(exc)},
        )

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "mode": "CENTRAL_VALIDATION",
            "authorization_authority": "NXBR_SERVER",
            "external_validators_enabled": False,
            "pix_provider_configured": False,
            "ca_public_key": service.ca.public_key_hex,
            "crl_version": service.get_latest_crl().crl_version,
        }

    @app.get("/api/v1/ca")
    def get_ca_bundle() -> dict[str, Any]:
        return {
            "ca_public_key": service.ca.public_key_hex,
            "crl": service.get_latest_crl().model_dump(),
        }

    @app.get("/api/v1/crl")
    def get_crl() -> dict[str, Any]:
        return service.get_latest_crl().model_dump()

    @app.post("/api/v1/wallets/register", status_code=201)
    def register_wallet(req: RegisterWalletRequest) -> dict[str, Any]:
        identity_token = req.email.strip().lower() if req.email else req.document
        if not identity_token:
            raise HTTPException(status_code=422, detail="Informe o e-mail para cadastro.")
        email = req.email.strip().lower() if req.email else None
        if email and not req.password:
            raise HTTPException(status_code=422, detail="Defina uma senha de 6 dígitos.")
        if email:
            with database._lock:
                if database.conn.execute("SELECT 1 FROM account_credentials WHERE lower(email) = ?", (email,)).fetchone():
                    raise HTTPException(status_code=409, detail="Conta já cadastrada com este e-mail.")
        result = service.register_wallet(
            holder_name=req.holder_name,
            document=identity_token,
            role=req.role,
            device_id=req.device_id,
            public_key_hex=req.public_key_hex,
            wallet_id=req.wallet_id,
            limits=req.limits,
        )
        if email and req.password:
            salt = os.urandom(16)
            password_hash = _hash_login_password(req.password, salt)
            with database._lock:
                database.conn.execute(
                    "INSERT INTO account_credentials (email, wallet_id, password_salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    (email, result["wallet_id"], salt, password_hash, int(time.time())),
                )
                database.conn.commit()
        return {
            "wallet_id": result["wallet_id"],
            "certificate": result["certificate"].model_dump(),
            "crl": result["crl"].model_dump(),
            "ca_public_key": result["ca_public_key"],
            "recovery_code": result["recovery_code"],
            "test_credit_voucher": result["test_credit_voucher"].model_dump() if result.get("test_credit_voucher") else None,
            "account_type": "TEST" if result.get("test_credit_voucher") else "STANDARD",
        }

    @app.post("/api/v1/auth/login")
    def login(req: LoginRequest) -> dict[str, Any]:
        email = req.email.strip().lower()
        now = int(time.time())
        with database._lock:
            row = database.conn.execute(
                """SELECT ac.wallet_id, ac.password_salt, ac.password_hash,
                          ac.failed_attempts, ac.locked_until,
                          w.holder_name, w.role, w.status, w.server_balance_cents
                   FROM account_credentials ac
                   JOIN wallets w ON w.wallet_id = ac.wallet_id
                   WHERE lower(ac.email) = ?""",
                (email,),
            ).fetchone()
            if row is None:
                _hash_login_password(req.password, b"NXBR-login-dummy-salt")
                raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.")
            if int(row["locked_until"] or 0) > now:
                raise HTTPException(status_code=429, detail="Acesso temporariamente bloqueado por segurança.")
            expected = bytes(row["password_hash"])
            supplied = _hash_login_password(req.password, bytes(row["password_salt"]))
            if not hmac.compare_digest(expected, supplied):
                failures = int(row["failed_attempts"] or 0) + 1
                locked_until = now + 900 if failures >= 5 else 0
                database.conn.execute(
                    "UPDATE account_credentials SET failed_attempts = ?, locked_until = ? WHERE lower(email) = ?",
                    (0 if locked_until else failures, locked_until, email),
                )
                database.conn.commit()
                raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.")
            if row["status"] != "ACTIVE":
                raise HTTPException(status_code=403, detail="Conta indisponível. Entre em contato com o suporte.")
            database.conn.execute(
                "UPDATE account_credentials SET failed_attempts = 0, locked_until = 0 WHERE lower(email) = ?",
                (email,),
            )
            database.conn.commit()
            return {
                "authenticated": True,
                "wallet_id": row["wallet_id"],
                "holder_name": row["holder_name"],
                "role": row["role"],
                "status": row["status"],
                "server_balance_cents": int(row["server_balance_cents"]),
            }

    def _authenticate_backup_account(email: str, password: str, wallet_id: str) -> None:
        normalized = email.strip().lower()
        now = int(time.time())
        with database._lock:
            row = database.conn.execute(
                "SELECT wallet_id, password_salt, password_hash, failed_attempts, locked_until FROM account_credentials WHERE lower(email) = ?",
                (normalized,),
            ).fetchone()
            if row is None or row["wallet_id"] != wallet_id:
                _hash_login_password(password, b"NXBR-backup-dummy-salt")
                raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.")
            if int(row["locked_until"] or 0) > now:
                raise HTTPException(status_code=429, detail="Acesso temporariamente bloqueado por segurança.")
            supplied = _hash_login_password(password, bytes(row["password_salt"]))
            if not hmac.compare_digest(bytes(row["password_hash"]), supplied):
                failures = int(row["failed_attempts"] or 0) + 1
                locked_until = now + 900 if failures >= 5 else 0
                database.conn.execute(
                    "UPDATE account_credentials SET failed_attempts = ?, locked_until = ? WHERE lower(email) = ?",
                    (0 if locked_until else failures, locked_until, normalized),
                )
                database.conn.commit()
                raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.")
            database.conn.execute(
                "UPDATE account_credentials SET failed_attempts = 0, locked_until = 0 WHERE lower(email) = ?",
                (normalized,),
            )
            database.conn.commit()

    @app.post("/api/v1/auth/backup/restore")
    def restore_encrypted_wallet_backup(req: WalletBackupRestoreRequest) -> dict[str, Any]:
        _authenticate_backup_account(req.email, req.password, req.wallet_id)
        with database._lock:
            row = database.conn.execute(
                "SELECT salt_hex, iv_hex, cipher_b64, version, updated_at FROM wallet_encrypted_backups WHERE wallet_id = ?",
                (req.wallet_id,),
            ).fetchone()
        if row is None:
            return {"available": False, "wallet_id": req.wallet_id}
        return {"available": True, "wallet_id": req.wallet_id, "salt_hex": row["salt_hex"], "iv_hex": row["iv_hex"], "cipher_b64": row["cipher_b64"], "version": row["version"], "updated_at": row["updated_at"]}

    @app.post("/api/v1/auth/backup/save")
    def save_encrypted_wallet_backup(req: WalletBackupSaveRequest) -> dict[str, Any]:
        _authenticate_backup_account(req.email, req.password, req.wallet_id)
        try:
            encrypted = base64.b64decode(req.cipher_b64, validate=True)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="Backup criptografado inválido.") from exc
        if len(encrypted) < 16 or len(encrypted) > 4_000_000:
            raise HTTPException(status_code=413, detail="Backup fora do tamanho permitido.")
        with database._lock:
            database.conn.execute(
                "INSERT INTO wallet_encrypted_backups (wallet_id, salt_hex, iv_hex, cipher_b64, version, updated_at) VALUES (?, ?, ?, ?, 1, ?) ON CONFLICT(wallet_id) DO UPDATE SET salt_hex=excluded.salt_hex, iv_hex=excluded.iv_hex, cipher_b64=excluded.cipher_b64, version=1, updated_at=excluded.updated_at",
                (req.wallet_id, req.salt_hex, req.iv_hex, req.cipher_b64, int(time.time())),
            )
            database.conn.commit()
        return {"saved": True, "wallet_id": req.wallet_id}

    def _require_wallet_basic(credentials: HTTPBasicCredentials | None = Depends(basic_auth)) -> str:
        if credentials is None:
            raise HTTPException(status_code=401, detail="Autenticação obrigatória.", headers={"WWW-Authenticate": "Basic"})
        email = credentials.username.strip().lower()
        with database._lock:
            row = database.conn.execute(
                "SELECT wallet_id FROM account_credentials WHERE lower(email) = ?", (email,)
            ).fetchone()
        if row is None:
            _hash_login_password(credentials.password, b"NXBR-basic-dummy-salt")
            raise HTTPException(status_code=401, detail="E-mail ou senha inválidos.", headers={"WWW-Authenticate": "Basic"})
        _authenticate_backup_account(email, credentials.password, row["wallet_id"])
        return str(row["wallet_id"])

    def _require_admin_token(token: str | None) -> None:
        expected = os.environ.get("NXBR_ADMIN_API_TOKEN", "").strip()
        if not expected:
            raise HTTPException(status_code=503, detail="Operação administrativa desabilitada: NXBR_ADMIN_API_TOKEN não configurado.")
        if not token or not hmac.compare_digest(token, expected):
            raise HTTPException(status_code=401, detail="Autorização administrativa inválida.")

    @app.get("/api/v1/wallets")
    def list_wallets(authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return {"wallets": [service.get_wallet(authenticated_wallet_id)]}

    @app.get("/api/v1/wallets/{wallet_id}")
    def get_wallet(wallet_id: str, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="Acesso permitido somente à própria carteira.")
        return service.get_wallet(wallet_id)

    @app.post("/api/v1/pix/load/create", status_code=201)
    def create_pix_load(req: CreatePixLoadRequest, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        # The built-in Pix generator is sandbox-only; never mint real-looking
        # credits unless an explicit development flag is enabled.
        if os.environ.get("NXBR_ENABLE_SANDBOX_PIX", "").lower() != "true":
            raise HTTPException(
                status_code=503,
                detail="Adição de saldo indisponível: o provedor Pix real ainda não foi integrado.",
            )
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="A carga só pode ser criada para a carteira autenticada.")
        data = service.create_pix_load(req.wallet_id, req.amount_cents)
        qr = segno.make(data["pix_copy_paste"], error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=4, border=2, dark="#0f172a", light="#ffffff")
        data["qr_svg"] = buf.getvalue().decode("utf-8")
        return data

    @app.get("/api/v1/pix/load/{load_id}")
    def get_pix_load_status(load_id: str, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        data = service.get_pix_load_status(load_id)
        if not hmac.compare_digest(str(data.get("wallet_id", "")), authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="Cobrança Pix disponível somente à carteira autenticada.")
        return data

    @app.post("/api/v1/pix/load/{load_id}/confirm")
    def confirm_pix_load(load_id: str, x_nxbr_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin_token(x_nxbr_admin_token)
        if os.environ.get("NXBR_ENABLE_SANDBOX_PIX", "").lower() != "true":
            raise HTTPException(
                status_code=404,
                detail="Confirmação manual desativada. O crédito depende de confirmação do provedor Pix.",
            )
        voucher = service.confirm_pix_load(load_id)
        return {"status": "CONFIRMED", "load_voucher": voucher.model_dump()}

    @app.post("/api/v1/sync")
    def sync_wallet(envelope: SyncEnvelope) -> dict[str, Any]:
        res = service.sync_wallet(envelope)
        res["latest_crl"] = res["latest_crl"].model_dump()
        return res

    @app.get("/api/v1/network/validation")
    def get_validation_status() -> dict[str, Any]:
        """Informa quem autoriza as transações nesta fase da rede."""
        return {
            "mode": "CENTRAL",
            "authority": "NXBR_SERVER",
            "external_validators_enabled": False,
            "consensus_required": False,
            "transaction_endpoint": "/api/v1/sync",
            "protocol_version": 1,
            "phase": 1,
            "message": "As transações sincronizadas são verificadas e autorizadas pelo servidor NXBR. A validação externa ainda não está ativada.",
        }

    @app.post("/api/v1/test-credit/claim")
    def claim_test_credit(req: ClaimTestCreditRequest, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if os.environ.get("NXBR_ENABLE_TEST_CREDIT", "").lower() != "true":
            raise HTTPException(status_code=404, detail="Crédito de teste desabilitado.")
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="Crédito de teste permitido somente para a carteira autenticada.")
        voucher = service.claim_test_credit(req.wallet_id)
        return {"status": "ISSUED", "load_voucher": voucher.model_dump(), "classification": "TEST_ONLY_NON_REDEEMABLE"}

    @app.post("/api/v1/credits/redeem")
    def redeem_credit_code(req: RedeemCreditCodeRequest, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="Resgate permitido somente para a carteira autenticada.")
        voucher = service.redeem_one_time_credit_code(wallet_id=req.wallet_id, code=req.code)
        voucher_json = voucher.model_dump_json().encode("utf-8")
        voucher_code = "NXBR1." + base64.urlsafe_b64encode(voucher_json).decode("ascii").rstrip("=")
        return {
            "status": "ISSUED",
            "voucher_code": voucher_code,
            "load_voucher": voucher.model_dump(),
        }

    @app.post("/api/v1/pix/withdraw")
    def withdraw_pix(_req: WithdrawPixRequest) -> dict[str, Any]:
        # Never debit the custodial ledger or report SETTLED without a real PSP
        # adapter confirming the Pix transfer. No provider adapter is configured.
        raise HTTPException(
            status_code=503,
            detail="Saque Pix indisponível: o provedor de pagamentos ainda não foi integrado. Seu saldo não foi alterado.",
        )

    @app.post("/api/v1/visual/objects", status_code=201)
    def create_visual_object(req: VisualCreateRequest) -> dict[str, Any]:
        """Reserva NXBR do saldo confirmado e cria identidade visual do objeto."""
        return service.create_visual_object(
            wallet_id=req.wallet_id, amount_cents=req.amount_cents,
            image_b64=req.image_b64, points=req.points, nonce=req.nonce,
            timestamp=req.timestamp, signature_hex=req.signature_hex,
        )

    @app.post("/api/v1/visual/preview")
    def preview_visual_object(_req: VisualPreviewRequest) -> dict[str, Any]:
        raise HTTPException(status_code=410, detail="Prévia pública desativada. Use uma solicitação de pagamento autenticada; nenhum dado do titular será exposto anonimamente.")

    @app.post("/api/v1/visual/inspect")
    def inspect_visual_object(req: VisualInspectRequest) -> dict[str, Any]:
        """Consulta identidade e saldo restante sem debitar a moeda."""
        return service.inspect_visual_object(
            wallet_id=req.wallet_id, amount_cents=req.amount_cents,
            image_b64=req.image_b64, nonce=req.nonce,
            timestamp=req.timestamp, signature_hex=req.signature_hex,
        )

    @app.post("/api/v1/visual/payment-pin")
    def set_visual_payment_pin(req: VisualPinSetupRequest, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="A senha deve ser cadastrada pela própria carteira.")
        return service.set_visual_payment_pin(wallet_id=req.wallet_id,pin=req.pin,nonce=req.nonce,
            timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.post("/api/v1/visual/payment-requests", status_code=201)
    def create_visual_payment_request(req: VisualPaymentRequestCreate, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="A cobrança deve ser criada pela carteira do vendedor autenticado.")
        return service.create_visual_payment_request(seller_wallet_id=req.wallet_id,amount_cents=req.amount_cents,
            image_b64=req.image_b64,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.get("/api/v1/visual/payment-requests")
    def list_visual_payment_requests(authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return service.list_visual_payment_requests(buyer_wallet_id=authenticated_wallet_id)

    @app.get("/api/v1/visual/payment-requests/{request_id}")
    def get_visual_payment_request_status(request_id: str, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return service.get_visual_payment_request_status(request_id=request_id,wallet_id=authenticated_wallet_id)

    @app.post("/api/v1/visual/payment-requests/{request_id}/approve")
    def approve_visual_payment(request_id: str, req: VisualPaymentApproval, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(req.wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="A aprovação deve ser feita pela carteira autenticada.")
        if not hmac.compare_digest(request_id, req.request_id):
            raise HTTPException(status_code=400, detail="Identificador do pedido divergente.")
        return service.approve_visual_payment(buyer_wallet_id=req.wallet_id,request_id=req.request_id,
            pin=req.customer_pin,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.post("/api/v1/visual/pay")
    def pay_with_visual_object(_req: VisualPayRequest) -> dict[str, Any]:
        raise HTTPException(status_code=410, detail="Pagamento visual direto desativado. A liquidação exige aprovação assinada no aparelho do titular.")

    @app.post("/api/v1/visual/history")
    def visual_history(req: VisualHistoryRequest) -> dict[str, Any]:
        return service.get_visual_history(wallet_id=req.wallet_id,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.post("/api/v1/visual/redeem")
    def visual_redeem(req: VisualRedeemRequest) -> dict[str, Any]:
        return service.redeem_visual_balance(wallet_id=req.wallet_id,object_id=req.object_id,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.post("/api/v1/visual/refund")
    def visual_refund(req: VisualRefundRequest) -> dict[str, Any]:
        return service.refund_visual_payment(wallet_id=req.wallet_id,transaction_id=req.transaction_id,amount_cents=req.amount_cents,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.post("/api/v1/wallets/balance")
    def wallet_balance(req: VisualHistoryRequest) -> dict[str, Any]:
        return service.get_wallet_balance_snapshot(wallet_id=req.wallet_id,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.get("/api/v1/wallets/{wallet_id}/numeric-code")
    def get_wallet_numeric_code(wallet_id: str, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        if not hmac.compare_digest(wallet_id, authenticated_wallet_id):
            raise HTTPException(status_code=403, detail="Acesso permitido somente à própria carteira.")
        return service.get_or_create_wallet_numeric_code(wallet_id)

    @app.get("/api/v1/wallets/by-number/{numeric_code}/public")
    def lookup_wallet_by_numeric_code(numeric_code: str, _authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return service.lookup_wallet_by_numeric_code(numeric_code)

    @app.get("/api/v1/wallets/{wallet_id}/public")
    def lookup_wallet_public(wallet_id: str, _authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return service.lookup_wallet_public(wallet_id)

    @app.post("/api/v1/wallets/history")
    def wallet_history(req: WalletHistoryRequest) -> dict[str, Any]:
        return service.get_wallet_history(wallet_id=req.wallet_id, nonce=req.nonce, timestamp=req.timestamp, signature_hex=req.signature_hex)

    @app.post("/api/v1/wallets/refund")
    def wallet_refund(req: WalletRefundRequest) -> dict[str, Any]:
        return service.refund_wallet_transaction(
            wallet_id=req.wallet_id, transaction_type=req.transaction_type,
            transaction_id=req.transaction_id, amount_cents=req.amount_cents,
            nonce=req.nonce, timestamp=req.timestamp, signature_hex=req.signature_hex,
        )

    @app.post("/api/v1/wallets/transfer")
    def transfer_wallet(req: WalletTransferRequest) -> dict[str, Any]:
        return service.transfer_wallet_balance(wallet_id=req.wallet_id,receiver_wallet_id=req.receiver_wallet_id,amount_cents=req.amount_cents,nonce=req.nonce,timestamp=req.timestamp,signature_hex=req.signature_hex)

    @app.get("/api/v1/visual/fees")
    def get_visual_fee_pool(_authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        return service.get_visual_fee_pool()

    @app.get("/api/v1/visual/objects/{object_id}")
    def get_visual_object(object_id: str, authenticated_wallet_id: str = Depends(_require_wallet_basic)) -> dict[str, Any]:
        data = service.get_visual_object(object_id)
        if data.get("creator_wallet_id") != authenticated_wallet_id:
            raise HTTPException(status_code=403, detail="Objeto disponível somente ao titular autenticado.")
        return data

    @app.post("/api/v1/security/report-theft")
    def report_theft(req: ReportTheftRequest) -> dict[str, Any]:
        res = service.report_theft_and_recover(
            wallet_id=req.wallet_id,
            recovery_code=req.recovery_code,
            new_device_id=req.new_device_id,
            new_public_key_hex=req.new_public_key_hex,
            reason=req.reason,
        )
        return {
            "wallet_id": res["wallet_id"],
            "revoked_cert_serial": res["revoked_cert_serial"],
            "new_certificate": res["new_certificate"].model_dump(),
            "new_recovery_code": res["new_recovery_code"],
            "crl": res["crl"].model_dump(),
            "quarantined_cents": res["quarantined_cents"],
            "quarantine_release_at": res["quarantine_release_at"],
        }

    @app.post("/api/v1/security/release-quarantine/{wallet_id}")
    def release_quarantine(wallet_id: str, x_nxbr_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin_token(x_nxbr_admin_token)
        res = service.release_quarantine(wallet_id)
        return {
            "wallet_id": res["wallet_id"],
            "released_cents": res["released_cents"],
            "load_voucher": res["load_voucher"].model_dump() if res["load_voucher"] else None,
        }

    @app.get("/api/v1/audit")
    def get_audit(x_nxbr_admin_token: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin_token(x_nxbr_admin_token)
        return service.get_audit_report()

    @app.get("/api/v1/qr/svg")
    def render_qr_svg(data: str) -> Response:
        if not data or len(data) > 4096:
            raise HTTPException(status_code=400, detail="Payload QR inválido ou muito longo.")
        qr = segno.make(data, error="m")
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=4, border=2, dark="#020617", light="#ffffff")
        return Response(content=buf.getvalue(), media_type="image/svg+xml")

    # Site institucional na raiz; carteira PWA em /carteira.
    if WEB_DIR.exists():
        @app.get("/", include_in_schema=False)
        def serve_landing() -> FileResponse:
            return FileResponse(
                WEB_DIR / "landing.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
            )

        @app.get("/static/landing.css", include_in_schema=False)
        def serve_landing_css() -> FileResponse:
            return FileResponse(
                WEB_DIR / "landing.css",
                media_type="text/css",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
            )

        @app.get("/download", include_in_schema=False)
        @app.get("/download/", include_in_schema=False)
        def serve_download() -> FileResponse:
            return FileResponse(
                WEB_DIR / "download.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
            )

        @app.get("/carteira", include_in_schema=False)
        @app.get("/carteira/", include_in_schema=False)
        def serve_wallet() -> FileResponse:
            return FileResponse(
                WEB_DIR / "index.html",
                headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0", "Pragma": "no-cache"},
            )

        @app.get("/download/apk/pessoal", include_in_schema=False)
        def download_personal_apk() -> RedirectResponse:
            return RedirectResponse(
                "https://github.com/leopalmeira/nxbr/releases/download/android-latest/app-pessoal-debug.apk",
                status_code=302,
                headers={"Cache-Control": "no-store"},
            )

        @app.get("/download/apk/vendedor", include_in_schema=False)
        def download_merchant_apk() -> RedirectResponse:
            return RedirectResponse(
                "https://github.com/leopalmeira/nxbr/releases/download/android-latest/app-vendedor-debug.apk",
                status_code=302,
                headers={"Cache-Control": "no-store"},
            )

        @app.get("/sw.js", include_in_schema=False)
        def serve_sw() -> FileResponse:
            return FileResponse(
                WEB_DIR / "sw.js",
                media_type="application/javascript",
                headers={
                    "Service-Worker-Allowed": "/",
                    "Cache-Control": "no-cache, no-store, must-revalidate",
                    "Pragma": "no-cache",
                },
            )

        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

    return app


def get_app() -> FastAPI:
    return create_app()
