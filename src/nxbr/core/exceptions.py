"""Exceções tipadas de segurança e protocolo do NxBr."""

from __future__ import annotations


class NxBrError(Exception):
    """Classe base para erros do ecossistema NxBr."""

    code: str = "NXBR_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code is not None:
            self.code = code


class CryptoError(NxBrError):
    code = "CRYPTO_ERROR"


class ProtocolError(NxBrError):
    code = "PROTOCOL_ERROR"


class SignatureVerificationError(CryptoError):
    code = "INVALID_SIGNATURE"


class CertificateError(ProtocolError):
    code = "INVALID_CERTIFICATE"


class RevokedDeviceError(CertificateError):
    code = "DEVICE_REVOKED"


class TokenExpiredError(ProtocolError):
    code = "TOKEN_EXPIRED"


class ReplayAttackError(ProtocolError):
    code = "REPLAY_DETECTED"


class DoubleSpendError(ProtocolError):
    code = "DOUBLE_SPEND_DETECTED"


class RollbackDetectedError(CryptoError):
    code = "ROLLBACK_DETECTED"


class InsufficientFundsError(ProtocolError):
    code = "INSUFFICIENT_FUNDS"


class PolicyLimitError(ProtocolError):
    code = "OFFLINE_LIMIT_EXCEEDED"


class AuthenticationError(CryptoError):
    code = "AUTH_FAILED"


class WeakPinError(AuthenticationError):
    code = "WEAK_PIN"


class VaultLockedError(AuthenticationError):
    code = "VAULT_LOCKED"


class VaultWipedError(AuthenticationError):
    code = "VAULT_WIPED"


class AccountFrozenError(ProtocolError):
    code = "ACCOUNT_FROZEN"
