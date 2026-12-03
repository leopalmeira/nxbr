"""Modelos estritos do protocolo criptográfico NxBr (Pydantic v2).

Todos os valores monetários são inteiros estritos em centavos (amount_cents > 0),
eliminando qualquer erro de arredondamento de ponto flutuante.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

SHORT_CODE_REGEX = r"^[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}-[23456789ABCDEFGHJKLMNPQRSTUVWXYZ]{4}$"
HEX64_REGEX = r"^[0-9a-f]{64}$"
HEX128_REGEX = r"^[0-9a-f]{128}$"
WALLET_ID_REGEX = r"^NXBR-[A-Z0-9_-]{4,40}$"


class StrictModel(BaseModel):
    """Modelo base estrito: rejeita campos extras e impede coerção frouxa de floats."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class OfflinePolicyLimits(StrictModel):
    """Limites de movimentação offline embutidos e assinados no WalletCertificate."""

    max_tx_cents: int = Field(default=50_000, ge=100, le=500_000)  # R$ 500,00
    max_offline_spend_cents: int = Field(default=150_000, ge=100, le=2_000_000)  # R$ 1.500,00
    max_offline_tx_count: int = Field(default=20, ge=1, le=200)
    max_offline_ttl_seconds: int = Field(default=259_200, ge=300, le=2_592_000)  # 72h


class WalletCertificate(StrictModel):
    """Certificado digital da carteira assinado pela Root CA do Servidor NxBr."""

    nxbr_ver: Literal[1] = 1
    cert_serial: str = Field(min_length=8, max_length=64)
    wallet_id: str = Field(pattern=WALLET_ID_REGEX)
    holder_name: str = Field(min_length=2, max_length=80)
    role: Literal["CLIENT", "MERCHANT", "SUPPLIER"]
    device_id: str = Field(min_length=8, max_length=128)
    public_key: str = Field(pattern=HEX64_REGEX)
    issued_at: int = Field(gt=0)
    expires_at: int = Field(gt=0)
    limits: OfflinePolicyLimits
    ca_signature: str = Field(pattern=HEX128_REGEX)

    def signable_payload(self) -> dict[str, Any]:
        data = self.model_dump()
        data.pop("ca_signature")
        return data


class RevokedEntry(StrictModel):
    cert_serial: str = Field(min_length=8, max_length=64)
    wallet_id: str = Field(pattern=WALLET_ID_REGEX)
    device_id: str = Field(min_length=8, max_length=128)
    revoked_at: int = Field(gt=0)
    reason: Literal["THEFT", "LOSS", "DOUBLE_SPEND", "COMPROMISED", "ADMIN"]


class SignedCRL(StrictModel):
    """Lista de Revogação de Certificados (CRL) assinada pela Root CA.

    Suporta propagação offline (gossiping) entre carteiras pela versão monotônica.
    """

    nxbr_ver: Literal[1] = 1
    crl_version: int = Field(ge=1)
    issued_at: int = Field(gt=0)
    revoked: list[RevokedEntry] = Field(default_factory=list)
    ca_signature: str = Field(pattern=HEX128_REGEX)

    def signable_payload(self) -> dict[str, Any]:
        data = self.model_dump()
        data.pop("ca_signature")
        return data

    def is_revoked(self, cert_serial: str, device_id: str | None = None) -> bool:
        for entry in self.revoked:
            if entry.cert_serial == cert_serial:
                return True
            if device_id is not None and entry.device_id == device_id:
                return True
        return False


class LoadVoucher(StrictModel):
    """Comprovante assinado pela Root CA confirmando carga via Pix (On-Ramp)."""

    nxbr_ver: Literal[1] = 1
    load_id: str = Field(min_length=8, max_length=64)
    pix_txid: str = Field(min_length=8, max_length=64)
    wallet_id: str = Field(pattern=WALLET_ID_REGEX)
    amount_cents: int = Field(gt=0, le=100_000_000)
    issued_at: int = Field(gt=0)
    ca_signature: str = Field(pattern=HEX128_REGEX)

    def signable_payload(self) -> dict[str, Any]:
        data = self.model_dump()
        data.pop("ca_signature")
        return data


class ChargeToken(StrictModel):
    """Token 1 — Ordem de Cobrança gerada e assinada offline pelo estabelecimento."""

    nxbr_ver: Literal[1] = 1
    charge_id: str = Field(min_length=8, max_length=64)
    receiver_id: str = Field(pattern=WALLET_ID_REGEX)
    receiver_name: str = Field(min_length=2, max_length=80)
    amount_cents: int = Field(gt=0, le=500_000)
    issued_at: int = Field(gt=0)
    expires_in: int = Field(ge=30, le=3600)
    nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    short_code: str = Field(pattern=SHORT_CODE_REGEX)
    state_hash: str = Field(pattern=HEX64_REGEX)
    receiver_cert: WalletCertificate
    signature: str = Field(pattern=HEX128_REGEX)

    @field_validator("amount_cents")
    @classmethod
    def check_int_not_bool(cls, v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValueError("amount_cents deve ser um inteiro estrito.")
        return v

    def core_payload(self) -> dict[str, Any]:
        """Campos cobertos pelo short_code determinístico."""
        return {
            "nxbr_ver": self.nxbr_ver,
            "charge_id": self.charge_id,
            "receiver_id": self.receiver_id,
            "receiver_name": self.receiver_name,
            "amount_cents": self.amount_cents,
            "issued_at": self.issued_at,
            "expires_in": self.expires_in,
            "nonce": self.nonce,
            "state_hash": self.state_hash,
        }

    def signable_payload(self) -> dict[str, Any]:
        data = self.core_payload()
        data["short_code"] = self.short_code
        data["receiver_cert_serial"] = self.receiver_cert.cert_serial
        return data


class PaymentToken(StrictModel):
    """Token 2 — Comprovante de Pagamento assinado offline pelo pagador após PIN."""

    nxbr_ver: Literal[1] = 1
    tx_id: str = Field(min_length=8, max_length=64)
    charge_id: str = Field(min_length=8, max_length=64)
    nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    sender_id: str = Field(pattern=WALLET_ID_REGEX)
    receiver_id: str = Field(pattern=WALLET_ID_REGEX)
    amount_cents: int = Field(gt=0, le=500_000)
    seq_counter: int = Field(ge=1)
    prev_tx_hash: str = Field(pattern=HEX64_REGEX)
    tx_timestamp: int = Field(gt=0)
    short_code: str = Field(pattern=SHORT_CODE_REGEX)
    crl_version: int = Field(ge=1)
    sender_cert: WalletCertificate
    signature: str = Field(pattern=HEX128_REGEX)

    def core_payload(self) -> dict[str, Any]:
        """Campos cobertos pelo short_code determinístico."""
        return {
            "nxbr_ver": self.nxbr_ver,
            "tx_id": self.tx_id,
            "charge_id": self.charge_id,
            "nonce": self.nonce,
            "sender_id": self.sender_id,
            "receiver_id": self.receiver_id,
            "amount_cents": self.amount_cents,
            "seq_counter": self.seq_counter,
            "prev_tx_hash": self.prev_tx_hash,
            "tx_timestamp": self.tx_timestamp,
            "crl_version": self.crl_version,
        }

    def signable_payload(self) -> dict[str, Any]:
        data = self.core_payload()
        data["short_code"] = self.short_code
        data["sender_cert_serial"] = self.sender_cert.cert_serial
        return data


class SyncEnvelope(StrictModel):
    """Pacote assinado enviado pelo dispositivo ao servidor na reconexão."""

    nxbr_ver: Literal[1] = 1
    wallet_id: str = Field(pattern=WALLET_ID_REGEX)
    device_id: str = Field(min_length=8, max_length=128)
    sync_nonce: str = Field(min_length=32, max_length=64, pattern=r"^[0-9a-f]+$")
    synced_at: int = Field(gt=0)
    reported_seq_counter: int = Field(ge=0)
    reported_chain_head: str = Field(pattern=HEX64_REGEX)
    transactions: list[PaymentToken] = Field(default_factory=list, max_length=500)
    wallet_cert: WalletCertificate
    signature: str = Field(pattern=HEX128_REGEX)

    def signable_payload(self) -> dict[str, Any]:
        return {
            "nxbr_ver": self.nxbr_ver,
            "wallet_id": self.wallet_id,
            "device_id": self.device_id,
            "sync_nonce": self.sync_nonce,
            "synced_at": self.synced_at,
            "reported_seq_counter": self.reported_seq_counter,
            "reported_chain_head": self.reported_chain_head,
            "tx_ids": [tx.tx_id for tx in self.transactions],
            "wallet_cert_serial": self.wallet_cert.cert_serial,
        }


class FraudProof(StrictModel):
    """Prova criptográfica irrefutável de gasto duplo / fork de contador ou saldo negativo."""

    proof_id: str
    fraud_type: Literal["SEQ_COUNTER_FORK", "OVERDRAFT_DOUBLE_SPEND", "REVOKED_OFFLINE_SPEND"]
    wallet_id: str
    device_id: str
    detected_at: int
    details: str
    evidence_tx_ids: list[str]
    evidence_signatures: list[str]
    ca_signature: str
