"""Segurança do Servidor Central NxBr: Root CA Ed25519, Rate Limiting e Headers HTTP."""

from __future__ import annotations

import secrets
import threading
import time
from collections import deque
from typing import Any

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..core.crypto import (
    DOMAIN_CERT,
    DOMAIN_CRL,
    DOMAIN_FRAUD,
    DOMAIN_LOAD,
    ed25519_sign,
    generate_ed25519_keypair,
    public_key_from_private,
)
from ..core.models import (
    FraudProof,
    LoadVoucher,
    OfflinePolicyLimits,
    RevokedEntry,
    SignedCRL,
    WalletCertificate,
)


class RootCA:
    """Autoridade Certificadora Raiz do NxBr (em produção: HSM FIPS 140-3)."""

    def __init__(self, private_key_bytes: bytes | None = None) -> None:
        if private_key_bytes is None:
            priv, pub = generate_ed25519_keypair()
            self._private_key = priv
            self.public_key_hex = pub.hex()
        else:
            self._private_key = private_key_bytes
            self.public_key_hex = public_key_from_private(private_key_bytes).hex()

    @property
    def private_key_hex_for_sealed_storage(self) -> str:
        """Uso exclusivo na persistência selada interna do banco local de desenvolvimento."""
        return self._private_key.hex()

    def issue_certificate(
        self,
        *,
        wallet_id: str,
        holder_name: str,
        role: str,
        device_id: str,
        public_key_hex: str,
        limits: OfflinePolicyLimits | None = None,
        validity_seconds: int = 86_400 * 30,
        now: int | None = None,
    ) -> WalletCertificate:
        ts = int(time.time()) if now is None else int(now)
        cert_serial = f"cert_{secrets.token_hex(8)}"
        eff_limits = limits or OfflinePolicyLimits()
        payload: dict[str, Any] = {
            "nxbr_ver": 1,
            "cert_serial": cert_serial,
            "wallet_id": wallet_id,
            "holder_name": holder_name,
            "role": role,
            "device_id": device_id,
            "public_key": public_key_hex,
            "issued_at": ts,
            "expires_at": ts + validity_seconds,
            "limits": eff_limits.model_dump(),
        }
        sig = ed25519_sign(self._private_key, DOMAIN_CERT, payload)
        return WalletCertificate(**payload, ca_signature=sig)

    def sign_crl(
        self,
        *,
        crl_version: int,
        revoked: list[RevokedEntry],
        now: int | None = None,
    ) -> SignedCRL:
        ts = int(time.time()) if now is None else int(now)
        payload = {
            "nxbr_ver": 1,
            "crl_version": crl_version,
            "issued_at": ts,
            "revoked": [r.model_dump() for r in revoked],
        }
        sig = ed25519_sign(self._private_key, DOMAIN_CRL, payload)
        return SignedCRL(**payload, ca_signature=sig)

    def issue_load_voucher(
        self,
        *,
        load_id: str,
        pix_txid: str,
        wallet_id: str,
        amount_cents: int,
        now: int | None = None,
    ) -> LoadVoucher:
        ts = int(time.time()) if now is None else int(now)
        payload = {
            "nxbr_ver": 1,
            "load_id": load_id,
            "pix_txid": pix_txid,
            "wallet_id": wallet_id,
            "amount_cents": amount_cents,
            "issued_at": ts,
        }
        sig = ed25519_sign(self._private_key, DOMAIN_LOAD, payload)
        return LoadVoucher(**payload, ca_signature=sig)

    def sign_fraud_proof(
        self,
        *,
        fraud_type: str,
        wallet_id: str,
        device_id: str,
        details: str,
        evidence_tx_ids: list[str],
        evidence_signatures: list[str],
        now: int | None = None,
    ) -> FraudProof:
        ts = int(time.time()) if now is None else int(now)
        proof_id = f"frd_{secrets.token_hex(8)}"
        payload = {
            "proof_id": proof_id,
            "fraud_type": fraud_type,
            "wallet_id": wallet_id,
            "device_id": device_id,
            "detected_at": ts,
            "details": details,
            "evidence_tx_ids": evidence_tx_ids,
            "evidence_signatures": evidence_signatures,
        }
        sig = ed25519_sign(self._private_key, DOMAIN_FRAUD, payload)
        return FraudProof(**payload, ca_signature=sig)


class SlidingWindowRateLimiter:
    """Rate limiter por janela deslizante para mitigação de força bruta e DoS."""

    def __init__(self, max_requests: int = 120, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(key, deque())
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - bucket[0])))
                return False, retry_after
            bucket.append(now)
            return True, 0


class SecurityHeadersMiddleware:
    """Middleware ASGI puro: cabeçalhos rigorosos de segurança (OWASP) e rate limiting."""

    def __init__(
        self, app: ASGIApp, rate_limiter: SlidingWindowRateLimiter | None = None
    ) -> None:
        self.app = app
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter(
            max_requests=300, window_seconds=60
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path: str = scope.get("path", "")
        if path.startswith("/api/"):
            client = scope.get("client")
            client_ip = client[0] if client else "local"
            allowed, retry_after = self.rate_limiter.allow(f"{client_ip}:{path}")
            if not allowed:
                response = JSONResponse(
                    status_code=429,
                    content={
                        "error": "RATE_LIMIT_EXCEEDED",
                        "detail": "Muitas requisições. Aguarde antes de tentar novamente.",
                    },
                    headers={"Retry-After": str(retry_after)},
                )
                await response(scope, receive, send)
                return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; "
                    "script-src 'self'; "
                    "style-src 'self' 'unsafe-inline'; "
                    "img-src 'self' data: blob:; "
                    "connect-src 'self'; "
                    "manifest-src 'self'; "
                    "worker-src 'self'; "
                    "frame-ancestors 'none'; "
                    "base-uri 'self'; "
                    "form-action 'self'"
                )
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = (
                    "camera=(self), geolocation=(), microphone=(), payment=()"
                )
                if path.startswith("/api/"):
                    headers["Cache-Control"] = "no-store, max-age=0"
            await send(message)

        await self.app(scope, receive, send_with_headers)
