"""Verificação criptográfica stateless do protocolo NxBr.

Compartilhado entre a Carteira Offline (validação local sem internet)
e o Servidor Central (conciliação e auditoria forense).
"""

from __future__ import annotations

import time

from .crypto import (
    DOMAIN_CERT,
    DOMAIN_CHARGE,
    DOMAIN_CRL,
    DOMAIN_LOAD,
    DOMAIN_PAY,
    DOMAIN_SHORT_CHARGE,
    DOMAIN_SHORT_PAY,
    DOMAIN_SYNC,
    constant_time_equals,
    derive_short_code,
    ed25519_verify,
    payload_hash_hex,
)
from .exceptions import (
    CertificateError,
    PolicyLimitError,
    ProtocolError,
    RevokedDeviceError,
    TokenExpiredError,
)
from .models import (
    ChargeToken,
    LoadVoucher,
    PaymentToken,
    SignedCRL,
    SyncEnvelope,
    WalletCertificate,
)

# Tolerância moderada para deriva de relógio entre celulares offline (5 minutos)
CLOCK_SKEW_SECONDS = 300


def _now(now: int | None) -> int:
    return int(time.time()) if now is None else int(now)


def verify_crl(crl: SignedCRL, ca_public_key_hex: str) -> None:
    """Verifica a assinatura da Root CA em uma Lista de Revogação (CRL)."""
    ed25519_verify(
        ca_public_key_hex,
        DOMAIN_CRL,
        crl.signable_payload(),
        crl.ca_signature,
    )


def verify_certificate(
    cert: WalletCertificate,
    ca_public_key_hex: str,
    *,
    crl: SignedCRL | None = None,
    now: int | None = None,
    check_expiry: bool = True,
    check_revocation: bool = True,
) -> None:
    """Valida um WalletCertificate contra a Root CA fixada e a CRL local."""
    ts = _now(now)
    ed25519_verify(
        ca_public_key_hex,
        DOMAIN_CERT,
        cert.signable_payload(),
        cert.ca_signature,
    )
    if cert.expires_at <= cert.issued_at:
        raise CertificateError("Certificado malformado: validade inconsistente.")

    if check_expiry:
        if ts < cert.issued_at - CLOCK_SKEW_SECONDS:
            raise CertificateError("Certificado ainda não é válido (relógio divergente).")
        if ts > cert.expires_at:
            raise CertificateError("Certificado da carteira expirado; sincronização obrigatória.")

    if check_revocation and crl is not None:
        verify_crl(crl, ca_public_key_hex)
        if crl.is_revoked(cert.cert_serial, cert.device_id):
            raise RevokedDeviceError(
                f"Dispositivo/certificado {cert.cert_serial} revogado na CRL v{crl.crl_version}."
            )


def verify_load_voucher(voucher: LoadVoucher, ca_public_key_hex: str) -> None:
    """Valida um comprovante de carga Pix (On-Ramp) assinado pela Root CA."""
    ed25519_verify(
        ca_public_key_hex,
        DOMAIN_LOAD,
        voucher.signable_payload(),
        voucher.ca_signature,
    )


def verify_charge_token(
    token: ChargeToken,
    ca_public_key_hex: str,
    *,
    crl: SignedCRL | None = None,
    now: int | None = None,
) -> None:
    """Valida integralmente o Token 1 (Ordem de Cobrança) 100% offline."""
    ts = _now(now)
    verify_certificate(
        token.receiver_cert,
        ca_public_key_hex,
        crl=crl,
        now=ts,
    )
    if token.receiver_id != token.receiver_cert.wallet_id:
        raise ProtocolError("receiver_id do Token 1 não corresponde ao certificado do lojista.")

    if token.issued_at > ts + CLOCK_SKEW_SECONDS:
        raise TokenExpiredError("Token 1 com timestamp futuro suspeito.")

    if ts > token.issued_at + token.expires_in + 60:
        raise TokenExpiredError("Cobrança (Token 1) expirada.")

    expected_short = derive_short_code(DOMAIN_SHORT_CHARGE, token.core_payload())
    if not constant_time_equals(expected_short, token.short_code):
        raise ProtocolError("Código curto de 8 caracteres do Token 1 não confere com o payload.")

    ed25519_verify(
        token.receiver_cert.public_key,
        DOMAIN_CHARGE,
        token.signable_payload(),
        token.signature,
    )


def payment_token_hash(token: PaymentToken) -> str:
    """Hash criptográfico canônico único de um Token 2 assinado."""
    return payload_hash_hex(DOMAIN_PAY, token.model_dump())


def load_voucher_hash(voucher: LoadVoucher) -> str:
    """Hash criptográfico canônico único de um LoadVoucher assinado."""
    return payload_hash_hex(DOMAIN_LOAD, voucher.model_dump())


def verify_payment_token(
    token: PaymentToken,
    ca_public_key_hex: str,
    *,
    crl: SignedCRL | None = None,
    expected_charge: ChargeToken | None = None,
    now: int | None = None,
    check_expiry: bool = True,
    check_revocation: bool = True,
) -> None:
    """Valida integralmente o Token 2 (Comprovante de Pagamento) 100% offline."""
    ts = _now(now)
    verify_certificate(
        token.sender_cert,
        ca_public_key_hex,
        crl=crl,
        now=ts,
        check_expiry=check_expiry,
        check_revocation=check_revocation,
    )

    if token.sender_id != token.sender_cert.wallet_id:
        raise ProtocolError("sender_id do Token 2 não corresponde ao certificado do pagador.")

    if token.sender_id == token.receiver_id:
        raise ProtocolError("Auto-transferência não permitida no protocolo offline.")

    if token.amount_cents > token.sender_cert.limits.max_tx_cents:
        raise PolicyLimitError(
            f"Valor ({token.amount_cents} centavos) excede o limite offline do pagador "
            f"({token.sender_cert.limits.max_tx_cents} centavos)."
        )

    expected_short = derive_short_code(DOMAIN_SHORT_PAY, token.core_payload())
    if not constant_time_equals(expected_short, token.short_code):
        raise ProtocolError("Código curto de 8 caracteres do Token 2 não confere com o payload.")

    ed25519_verify(
        token.sender_cert.public_key,
        DOMAIN_PAY,
        token.signable_payload(),
        token.signature,
    )

    if expected_charge is not None:
        if token.charge_id != expected_charge.charge_id:
            raise ProtocolError("charge_id do pagamento não corresponde à cobrança aberta.")
        if not constant_time_equals(token.nonce, expected_charge.nonce):
            raise ProtocolError("Nonce de desafio do pagamento não corresponde à cobrança.")
        if token.receiver_id != expected_charge.receiver_id:
            raise ProtocolError("Destinatário do pagamento difere do lojista emissor da cobrança.")
        if token.amount_cents != expected_charge.amount_cents:
            raise ProtocolError(
                f"Valor pago ({token.amount_cents}) difere do valor cobrado ({expected_charge.amount_cents})."
            )
        if token.tx_timestamp > expected_charge.issued_at + expected_charge.expires_in + CLOCK_SKEW_SECONDS:
            raise TokenExpiredError("Pagamento assinado após a expiração da cobrança.")


def verify_sync_envelope(
    envelope: SyncEnvelope,
    ca_public_key_hex: str,
    *,
    crl: SignedCRL | None = None,
    now: int | None = None,
) -> None:
    """Valida a autenticidade, frescor e revogação do pacote de sincronização."""
    ts = _now(now)
    verify_certificate(
        envelope.wallet_cert,
        ca_public_key_hex,
        crl=crl,
        now=ts,
        check_expiry=False,  # Permite sincronizar mesmo com cert vencido para renovar cert!
        check_revocation=True,  # Dispositivo revogado/roubado NUNCA pode sincronizar!
    )
    if envelope.wallet_id != envelope.wallet_cert.wallet_id:
        raise ProtocolError("wallet_id do envelope de sincronização diverge do certificado.")
    if envelope.device_id != envelope.wallet_cert.device_id:
        raise ProtocolError("device_id do envelope de sincronização diverge do certificado.")
    if abs(ts - envelope.synced_at) > 600:
        raise TokenExpiredError("Envelope de sincronização fora da janela de frescor (anti-replay).")

    ed25519_verify(
        envelope.wallet_cert.public_key,
        DOMAIN_SYNC,
        envelope.signable_payload(),
        envelope.signature,
    )
