"""Motor da Carteira Offline NxBr (Cliente, Lojista e Fornecedor).

Implementa integralmente:
- Carga via LoadVoucher assinado pela Root CA (Pix On-Ramp)
- Emissão e assinatura offline do Token 1 (Ordem de Cobrança) + código de 8 chars + QR
- Inspeção e autorização por PIN de 6 dígitos gerando Token 2 (Comprovante Assinado)
- Recebimento e validação 100% offline com proteção contra replay e gasto duplo
- Recirculação multi-salto imediata sem internet (encadeamento por prev_tx_hash)
- Propagação offline da CRL (gossiping)
- Construção de pacote assinado de sincronização e confirmação idempotente (nunca apaga antes do ACK)
- Persistência cifrada / snapshot com detecção de rollback via MonotonicAnchor
"""

from __future__ import annotations

import copy
import json
import secrets
import time
from dataclasses import asdict, dataclass
from typing import Any

from .crypto import (
    DOMAIN_CHARGE,
    DOMAIN_PAY,
    DOMAIN_SHORT_CHARGE,
    DOMAIN_SHORT_PAY,
    DOMAIN_SYNC,
    advance_chain_hash,
    decode_qr_packet,
    derive_short_code,
    encode_qr_packet,
    generate_nonce_hex,
    genesis_hash,
)
from .exceptions import (
    DoubleSpendError,
    InsufficientFundsError,
    PolicyLimitError,
    ProtocolError,
    ReplayAttackError,
    RevokedDeviceError,
)
from .models import (
    ChargeToken,
    LoadVoucher,
    PaymentToken,
    SignedCRL,
    SyncEnvelope,
    WalletCertificate,
)
from .protocol import (
    load_voucher_hash,
    payment_token_hash,
    verify_certificate,
    verify_charge_token,
    verify_crl,
    verify_load_voucher,
    verify_payment_token,
)
from .vault import EncryptedKeyVault, InMemoryMonotonicAnchor, MonotonicAnchor


@dataclass
class LocalLedgerEntry:
    entry_id: str
    entry_type: str  # LOAD | DEBIT | CREDIT | WITHDRAW
    amount_cents: int
    counterparty_id: str
    seq_counter: int
    prev_hash: str
    event_hash: str
    new_chain_head: str
    timestamp: int
    short_code: str | None
    sync_status: str  # SYNCED | PENDING_SYNC


class OfflineWallet:
    """Carteira digital NxBr operando 100% offline com validação criptográfica completa."""

    def __init__(
        self,
        *,
        ca_public_key_hex: str,
        certificate: WalletCertificate,
        crl: SignedCRL,
        vault: EncryptedKeyVault,
        anchor: MonotonicAnchor | None = None,
        now: int | None = None,
    ) -> None:
        ts = int(time.time()) if now is None else int(now)
        verify_crl(crl, ca_public_key_hex)
        verify_certificate(certificate, ca_public_key_hex, crl=crl, now=ts)

        if certificate.wallet_id != vault.wallet_id:
            raise ProtocolError("Certificado não pertence ao cofre desta carteira.")
        if certificate.device_id != vault.device_id:
            raise ProtocolError("Certificado vinculado a outro dispositivo.")
        if certificate.public_key != vault.public_key_hex:
            raise ProtocolError("Chave pública do certificado diverge do cofre local.")

        self.ca_public_key_hex = ca_public_key_hex
        self.certificate = certificate
        self.crl = crl
        self.vault = vault

        self.wallet_id = certificate.wallet_id
        self.device_id = certificate.device_id
        self.holder_name = certificate.holder_name
        self.role = certificate.role

        self.balance_cents: int = 0
        self.seq_counter: int = 0
        self.chain_head: str = genesis_hash(self.wallet_id)
        self.last_sync_at: int = ts
        self.offline_spent_since_sync_cents: int = 0
        self.offline_tx_count_since_sync: int = 0

        self.anchor: MonotonicAnchor = anchor or InMemoryMonotonicAnchor(
            self.wallet_id, self.device_id, self.chain_head
        )
        self.vault.attach_anchor(self.anchor)

        # Controle anti-replay e anti-gasto-duplo local
        self.applied_load_ids: set[str] = set()
        self.seen_paid_charge_ids: set[str] = set()
        self.open_charges: dict[str, ChargeToken] = {}
        self.consumed_charge_ids: set[str] = set()
        self.consumed_tx_ids: set[str] = set()
        self.seen_sender_seqs: dict[str, set[int]] = {}

        # Histórico local encadeado (nunca apagado antes de confirmação do servidor)
        self.ledger: list[LocalLedgerEntry] = []
        self.pending_sync_tokens: dict[str, PaymentToken] = {}

    def _assert_device_integrity(self, now: int | None = None) -> int:
        ts = int(time.time()) if now is None else int(now)
        self.anchor.assert_not_rolled_back(self.seq_counter, self.chain_head)
        verify_certificate(
            self.certificate,
            self.ca_public_key_hex,
            crl=self.crl,
            now=ts,
        )
        return ts

    # ------------------------------------------------------------------
    # 1. CRL Gossip & Renovação
    # ------------------------------------------------------------------
    def update_crl(self, new_crl: SignedCRL) -> bool:
        """Atualiza a CRL local (online ou via gossip P2P), impedindo downgrade."""
        verify_crl(new_crl, self.ca_public_key_hex)
        if new_crl.crl_version <= self.crl.crl_version:
            return False
        self.crl = new_crl
        return True

    # ------------------------------------------------------------------
    # 2. Carga Pix (On-Ramp via LoadVoucher assinado pela Root CA)
    # ------------------------------------------------------------------
    def apply_load_voucher(self, voucher: LoadVoucher, *, now: int | None = None) -> int:
        """Aplica crédito de carga Pix confirmado e assinado pela Root CA."""
        ts = self._assert_device_integrity(now)
        verify_load_voucher(voucher, self.ca_public_key_hex)
        if voucher.wallet_id != self.wallet_id:
            raise ProtocolError("LoadVoucher emitido para outra carteira.")
        if voucher.load_id in self.applied_load_ids:
            raise ReplayAttackError("LoadVoucher já foi aplicado nesta carteira.")

        ev_hash = load_voucher_hash(voucher)
        prev = self.chain_head
        new_head = advance_chain_hash(prev, "LOAD", ev_hash)

        self.balance_cents += voucher.amount_cents
        self.chain_head = new_head
        self.last_sync_at = max(self.last_sync_at, ts)
        self.applied_load_ids.add(voucher.load_id)
        self.anchor.commit(self.seq_counter, self.chain_head)

        self.ledger.append(
            LocalLedgerEntry(
                entry_id=voucher.load_id,
                entry_type="LOAD",
                amount_cents=voucher.amount_cents,
                counterparty_id="PIX-ON-RAMP",
                seq_counter=self.seq_counter,
                prev_hash=prev,
                event_hash=ev_hash,
                new_chain_head=new_head,
                timestamp=ts,
                short_code=None,
                sync_status="SYNCED",
            )
        )
        return self.balance_cents

    # ------------------------------------------------------------------
    # 3. Token 1 — Emissão de Cobrança Offline (Lojista / Recebedor)
    # ------------------------------------------------------------------
    def create_charge(
        self,
        amount_cents: int,
        pin: str,
        *,
        expires_in: int = 300,
        now: int | None = None,
    ) -> ChargeToken:
        """Gera e assina o Token 1 (Ordem de Cobrança) 100% offline."""
        ts = self._assert_device_integrity(now)
        if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
            raise ProtocolError("Valor da cobrança deve ser um inteiro positivo em centavos.")
        if amount_cents > self.certificate.limits.max_tx_cents:
            raise PolicyLimitError(
                f"Valor excede o teto por transação offline ({self.certificate.limits.max_tx_cents} centavos)."
            )

        charge_id = f"chg_{secrets.token_hex(8)}"
        nonce = generate_nonce_hex(16)
        core = {
            "nxbr_ver": 1,
            "charge_id": charge_id,
            "receiver_id": self.wallet_id,
            "receiver_name": self.holder_name,
            "amount_cents": amount_cents,
            "issued_at": ts,
            "expires_in": expires_in,
            "nonce": nonce,
            "state_hash": self.chain_head,
        }
        short_code = derive_short_code(DOMAIN_SHORT_CHARGE, core)
        signable = {
            **core,
            "short_code": short_code,
            "receiver_cert_serial": self.certificate.cert_serial,
        }
        signature = self.vault.sign_with_pin(pin, DOMAIN_CHARGE, signable)
        token = ChargeToken(
            **core,
            short_code=short_code,
            receiver_cert=self.certificate,
            signature=signature,
        )
        self.open_charges[charge_id] = token
        return token

    @staticmethod
    def encode_charge_qr(charge: ChargeToken) -> str:
        return encode_qr_packet("NX1", charge.model_dump())

    @staticmethod
    def decode_charge_qr(encoded: str) -> ChargeToken:
        return ChargeToken.model_validate(decode_qr_packet(encoded, "NX1"))

    # ------------------------------------------------------------------
    # 4. Inspeção & Pagamento Offline -> Token 2 (Cliente / Pagador)
    # ------------------------------------------------------------------
    def inspect_charge(
        self, charge_or_qr: ChargeToken | str, *, now: int | None = None
    ) -> dict[str, Any]:
        """Valida o Token 1 offline e retorna resumo seguro para confirmação na tela."""
        ts = self._assert_device_integrity(now)
        charge = (
            self.decode_charge_qr(charge_or_qr)
            if isinstance(charge_or_qr, str)
            else charge_or_qr
        )
        verify_charge_token(charge, self.ca_public_key_hex, crl=self.crl, now=ts)

        if charge.receiver_id == self.wallet_id:
            raise ProtocolError("Não é permitido pagar uma cobrança emitida pela própria carteira.")
        if charge.charge_id in self.seen_paid_charge_ids:
            raise ReplayAttackError("Esta cobrança já foi paga por esta carteira.")

        return {
            "charge_id": charge.charge_id,
            "receiver_id": charge.receiver_id,
            "receiver_name": charge.receiver_name,
            "amount_cents": charge.amount_cents,
            "short_code": charge.short_code,
            "current_balance_cents": self.balance_cents,
            "balance_after_cents": self.balance_cents - charge.amount_cents,
            "sufficient_funds": self.balance_cents >= charge.amount_cents,
            "expires_at": charge.issued_at + charge.expires_in,
        }

    def pay_charge(
        self,
        charge_or_qr: ChargeToken | str,
        pin: str,
        *,
        now: int | None = None,
    ) -> PaymentToken:
        """REGRA IMUTÁVEL: PIN válido + saldo suficiente => débito local imediato e Token 2 assinado.\n\n        A operação não chama servidor. O Token 2 é a prova criptográfica que o\n        recebedor valida para creditar seu saldo local antes de qualquer sincronização.\n        """
        ts = self._assert_device_integrity(now)
        charge = (
            self.decode_charge_qr(charge_or_qr)
            if isinstance(charge_or_qr, str)
            else charge_or_qr
        )
        verify_charge_token(charge, self.ca_public_key_hex, crl=self.crl, now=ts)

        if charge.receiver_id == self.wallet_id:
            raise ProtocolError("Auto-pagamento proibido.")
        if charge.charge_id in self.seen_paid_charge_ids:
            raise ReplayAttackError("Cobrança já paga anteriormente (bloqueio anti-duplicidade).")

        # Camada 6: Políticas e limites offline (assinados no certificado da carteira)
        limits = self.certificate.limits
        if ts - self.last_sync_at > limits.max_offline_ttl_seconds:
            raise PolicyLimitError(
                "Prazo máximo sem sincronização (TTL offline) expirado. Conecte-se à internet."
            )
        if charge.amount_cents > limits.max_tx_cents:
            raise PolicyLimitError(
                f"Valor ({charge.amount_cents}) excede o limite por compra offline ({limits.max_tx_cents})."
            )
        if self.offline_spent_since_sync_cents + charge.amount_cents > limits.max_offline_spend_cents:
            raise PolicyLimitError(
                "Teto acumulado de gastos offline atingido. Sincronize a carteira para renovar o limite."
            )
        if self.offline_tx_count_since_sync + 1 > limits.max_offline_tx_count:
            raise PolicyLimitError(
                "Número máximo de transações offline consecutivas atingido. Sincronize a carteira."
            )
        if self.balance_cents < charge.amount_cents:
            raise InsufficientFundsError(
                f"Saldo insuficiente: disponível {self.balance_cents} centavos, "
                f"necessário {charge.amount_cents} centavos."
            )

        next_seq = self.seq_counter + 1
        tx_id = f"tx_{secrets.token_hex(8)}"
        prev_hash = self.chain_head

        core = {
            "nxbr_ver": 1,
            "tx_id": tx_id,
            "charge_id": charge.charge_id,
            "nonce": charge.nonce,
            "sender_id": self.wallet_id,
            "receiver_id": charge.receiver_id,
            "amount_cents": charge.amount_cents,
            "seq_counter": next_seq,
            "prev_tx_hash": prev_hash,
            "tx_timestamp": ts,
            "crl_version": self.crl.crl_version,
        }
        short_code = derive_short_code(DOMAIN_SHORT_PAY, core)
        signable = {
            **core,
            "short_code": short_code,
            "sender_cert_serial": self.certificate.cert_serial,
        }

        # Assinatura só ocorre mediante PIN válido (Argon2id + AES-256-GCM)
        signature = self.vault.sign_with_pin(pin, DOMAIN_PAY, signable)

        token = PaymentToken(
            **core,
            short_code=short_code,
            sender_cert=self.certificate,
            signature=signature,
        )

        # Commit atômico local + atualização da âncora anti-rollback
        ev_hash = payment_token_hash(token)
        new_head = advance_chain_hash(prev_hash, "DEBIT", ev_hash)

        self.seq_counter = next_seq
        self.balance_cents -= charge.amount_cents
        self.offline_spent_since_sync_cents += charge.amount_cents
        self.offline_tx_count_since_sync += 1
        self.chain_head = new_head
        self.seen_paid_charge_ids.add(charge.charge_id)
        self.anchor.commit(self.seq_counter, self.chain_head)

        self.pending_sync_tokens[token.tx_id] = token
        self.ledger.append(
            LocalLedgerEntry(
                entry_id=token.tx_id,
                entry_type="DEBIT",
                amount_cents=-charge.amount_cents,
                counterparty_id=charge.receiver_id,
                seq_counter=next_seq,
                prev_hash=prev_hash,
                event_hash=ev_hash,
                new_chain_head=new_head,
                timestamp=ts,
                short_code=short_code,
                sync_status="PENDING_SYNC",
            )
        )
        return token

    @staticmethod
    def encode_payment_qr(payment: PaymentToken) -> str:
        return encode_qr_packet("NX2", payment.model_dump())

    @staticmethod
    def decode_payment_qr(encoded: str) -> PaymentToken:
        return PaymentToken.model_validate(decode_qr_packet(encoded, "NX2"))

    # ------------------------------------------------------------------
    # 5. Recebimento Offline & Recirculação Imediata (Lojista / Fornecedor)
    # ------------------------------------------------------------------
    def accept_payment(
        self, payment_or_qr: PaymentToken | str, *, now: int | None = None
    ) -> PaymentToken:
        """REGRA IMUTÁVEL: valida Token 2 offline e credita o recebedor imediatamente.\n\n        A sincronização posterior é conciliação/auditoria; nunca é pré-condição\n        para este crédito local após a validação criptográfica bem-sucedida.\n        """
        ts = self._assert_device_integrity(now)
        payment = (
            self.decode_payment_qr(payment_or_qr)
            if isinstance(payment_or_qr, str)
            else payment_or_qr
        )

        if payment.charge_id in self.consumed_charge_ids:
            raise ReplayAttackError("Cobrança já foi liquidada (tentativa de replay bloqueada).")
        if payment.tx_id in self.consumed_tx_ids:
            raise ReplayAttackError("Comprovante tx_id já recebido anteriormente.")

        expected_charge = self.open_charges.get(payment.charge_id)
        if expected_charge is None:
            raise ProtocolError("Cobrança inexistente ou não emitida por este estabelecimento.")

        # Defesa em profundidade: o destinatário é fixado pela cobrança assinada.
        # Nunca aceitar um Token 2 destinado a outra carteira, mesmo que alguém
        # tente reaproveitar charge_id/código curto em uma cobrança diferente.
        if payment.receiver_id != self.wallet_id:
            raise ProtocolError("Comprovante destinado a outra carteira; crédito bloqueado.")
        if expected_charge.receiver_id != self.wallet_id:
            raise ProtocolError("A cobrança aberta não pertence a esta carteira recebedora.")

        sender_seqs = self.seen_sender_seqs.setdefault(payment.sender_id, set())
        if payment.seq_counter in sender_seqs:
            raise DoubleSpendError(
                f"Gasto duplo detectado offline! Pagador {payment.sender_id} reutilizou "
                f"seq_counter={payment.seq_counter}."
            )

        verify_payment_token(
            payment,
            self.ca_public_key_hex,
            crl=self.crl,
            expected_charge=expected_charge,
            now=ts,
        )

        # Liquidação local imediata (pronto para recirculação sem precisar de internet!)
        ev_hash = payment_token_hash(payment)
        prev_hash = self.chain_head
        new_head = advance_chain_hash(prev_hash, "CREDIT", ev_hash)

        self.balance_cents += payment.amount_cents
        self.chain_head = new_head
        del self.open_charges[payment.charge_id]
        self.consumed_charge_ids.add(payment.charge_id)
        self.consumed_tx_ids.add(payment.tx_id)
        sender_seqs.add(payment.seq_counter)
        self.anchor.commit(self.seq_counter, self.chain_head)

        self.pending_sync_tokens[payment.tx_id] = payment
        self.ledger.append(
            LocalLedgerEntry(
                entry_id=payment.tx_id,
                entry_type="CREDIT",
                amount_cents=payment.amount_cents,
                counterparty_id=payment.sender_id,
                seq_counter=self.seq_counter,
                prev_hash=prev_hash,
                event_hash=ev_hash,
                new_chain_head=new_head,
                timestamp=ts,
                short_code=payment.short_code,
                sync_status="PENDING_SYNC",
            )
        )
        return payment

    # ------------------------------------------------------------------
    # 6. Sincronização Assinada com Servidor Central
    # ------------------------------------------------------------------
    def build_sync_envelope(self, pin: str, *, now: int | None = None) -> SyncEnvelope:
        """Monta pacote assinado com todos os comprovantes pendentes (prova mútua)."""
        ts = int(time.time()) if now is None else int(now)
        self.anchor.assert_not_rolled_back(self.seq_counter, self.chain_head)
        if self.crl.is_revoked(self.certificate.cert_serial, self.device_id):
            raise RevokedDeviceError("Dispositivo revogado localmente; sincronização bloqueada.")

        tx_list = list(self.pending_sync_tokens.values())
        sync_nonce = generate_nonce_hex(16)
        signable = {
            "nxbr_ver": 1,
            "wallet_id": self.wallet_id,
            "device_id": self.device_id,
            "sync_nonce": sync_nonce,
            "synced_at": ts,
            "reported_seq_counter": self.seq_counter,
            "reported_chain_head": self.chain_head,
            "tx_ids": [tx.tx_id for tx in tx_list],
            "wallet_cert_serial": self.certificate.cert_serial,
        }
        sig = self.vault.sign_with_pin(pin, DOMAIN_SYNC, signable)
        return SyncEnvelope(
            wallet_id=self.wallet_id,
            device_id=self.device_id,
            sync_nonce=sync_nonce,
            synced_at=ts,
            reported_seq_counter=self.seq_counter,
            reported_chain_head=self.chain_head,
            transactions=tx_list,
            wallet_cert=self.certificate,
            signature=sig,
        )

    def confirm_sync(
        self,
        *,
        confirmed_tx_ids: list[str],
        latest_crl: SignedCRL,
        renewed_cert: WalletCertificate | None = None,
        server_timestamp: int | None = None,
    ) -> None:
        """Confirma conciliação somente após ACK do servidor (nunca perde registros locais)."""
        ts = int(time.time()) if server_timestamp is None else int(server_timestamp)
        self.update_crl(latest_crl)
        if renewed_cert is not None:
            verify_certificate(renewed_cert, self.ca_public_key_hex, crl=self.crl, now=ts)
            if renewed_cert.wallet_id == self.wallet_id and renewed_cert.device_id == self.device_id:
                self.certificate = renewed_cert

        confirmed_set = set(confirmed_tx_ids)
        for tx_id in confirmed_set:
            self.pending_sync_tokens.pop(tx_id, None)
        for entry in self.ledger:
            if entry.entry_id in confirmed_set:
                entry.sync_status = "SYNCED"

        self.last_sync_at = ts
        self.offline_spent_since_sync_cents = 0
        self.offline_tx_count_since_sync = 0

    def apply_server_withdrawal(self, withdraw_id: str, amount_cents: int, *, now: int | None = None) -> int:
        """Registra localmente saque Pix (Off-Ramp) já liquidado pelo servidor."""
        ts = self._assert_device_integrity(now)
        if amount_cents <= 0 or amount_cents > self.balance_cents:
            raise InsufficientFundsError("Saldo insuficiente para saque Pix.")
        prev = self.chain_head
        ev_hash = advance_chain_hash(prev, "WITHDRAW_ID", withdraw_id)
        new_head = advance_chain_hash(prev, "WITHDRAW", ev_hash)
        self.balance_cents -= amount_cents
        self.chain_head = new_head
        self.anchor.commit(self.seq_counter, self.chain_head)
        self.ledger.append(
            LocalLedgerEntry(
                entry_id=withdraw_id,
                entry_type="WITHDRAW",
                amount_cents=-amount_cents,
                counterparty_id="PIX-OFF-RAMP",
                seq_counter=self.seq_counter,
                prev_hash=prev,
                event_hash=ev_hash,
                new_chain_head=new_head,
                timestamp=ts,
                short_code=None,
                sync_status="SYNCED",
            )
        )
        return self.balance_cents

    # ------------------------------------------------------------------
    # 7. Auditoria de Integridade & Snapshot (para simular backup/clonagem em testes)
    # ------------------------------------------------------------------
    def verify_local_chain_integrity(self) -> bool:
        """Verifica toda a cadeia de hashes e recalcula o saldo desde o gênese."""
        expected_hash = genesis_hash(self.wallet_id)
        computed_balance = 0
        for entry in self.ledger:
            if entry.prev_hash != expected_hash:
                return False
            recomputed = advance_chain_hash(entry.prev_hash, entry.entry_type, entry.event_hash)
            if recomputed != entry.new_chain_head:
                return False
            expected_hash = recomputed
            computed_balance += entry.amount_cents
        return expected_hash == self.chain_head and computed_balance == self.balance_cents

    def export_snapshot(self) -> dict[str, Any]:
        """Serializa o estado local (para persistência ou simulação de ataque de backup)."""
        return {
            "ca_public_key_hex": self.ca_public_key_hex,
            "certificate": self.certificate.model_dump(),
            "crl": self.crl.model_dump(),
            "vault": self.vault.to_dict(),
            "balance_cents": self.balance_cents,
            "seq_counter": self.seq_counter,
            "chain_head": self.chain_head,
            "last_sync_at": self.last_sync_at,
            "offline_spent_since_sync_cents": self.offline_spent_since_sync_cents,
            "offline_tx_count_since_sync": self.offline_tx_count_since_sync,
            "applied_load_ids": sorted(self.applied_load_ids),
            "seen_paid_charge_ids": sorted(self.seen_paid_charge_ids),
            "open_charges": {k: v.model_dump() for k, v in self.open_charges.items()},
            "consumed_charge_ids": sorted(self.consumed_charge_ids),
            "consumed_tx_ids": sorted(self.consumed_tx_ids),
            "seen_sender_seqs": {k: sorted(v) for k, v in self.seen_sender_seqs.items()},
            "ledger": [asdict(e) for e in self.ledger],
            "pending_sync_tokens": {
                k: v.model_dump() for k, v in self.pending_sync_tokens.items()
            },
        }

    @classmethod
    def from_snapshot(
        cls,
        snapshot: dict[str, Any],
        *,
        anchor: MonotonicAnchor | None = None,
        now: int | None = None,
    ) -> "OfflineWallet":
        """Restaura carteira a partir de snapshot, acionando verificação anti-rollback."""
        data = copy.deepcopy(snapshot)
        cert = WalletCertificate.model_validate(data["certificate"])
        crl = SignedCRL.model_validate(data["crl"])
        vault = EncryptedKeyVault.from_dict(data["vault"], anchor=anchor)

        wallet = cls(
            ca_public_key_hex=data["ca_public_key_hex"],
            certificate=cert,
            crl=crl,
            vault=vault,
            anchor=anchor,
            now=now,
        )
        wallet.balance_cents = int(data["balance_cents"])
        wallet.seq_counter = int(data["seq_counter"])
        wallet.chain_head = str(data["chain_head"])
        wallet.last_sync_at = int(data["last_sync_at"])
        wallet.offline_spent_since_sync_cents = int(data["offline_spent_since_sync_cents"])
        wallet.offline_tx_count_since_sync = int(data["offline_tx_count_since_sync"])
        wallet.applied_load_ids = set(data["applied_load_ids"])
        wallet.seen_paid_charge_ids = set(data["seen_paid_charge_ids"])
        wallet.open_charges = {
            k: ChargeToken.model_validate(v) for k, v in data["open_charges"].items()
        }
        wallet.consumed_charge_ids = set(data["consumed_charge_ids"])
        wallet.consumed_tx_ids = set(data["consumed_tx_ids"])
        wallet.seen_sender_seqs = {
            k: set(v) for k, v in data["seen_sender_seqs"].items()
        }
        wallet.ledger = [LocalLedgerEntry(**e) for e in data["ledger"]]
        wallet.pending_sync_tokens = {
            k: PaymentToken.model_validate(v)
            for k, v in data["pending_sync_tokens"].items()
        }
        # Se há âncora externa, valida imediatamente contra rollback de backup!
        if anchor is not None:
            anchor.assert_not_rolled_back(wallet.seq_counter, wallet.chain_head)
        else:
            wallet.anchor.commit(wallet.seq_counter, wallet.chain_head)
        if not wallet.verify_local_chain_integrity():
            raise ProtocolError(
                "Integridade da cadeia local violada: saldo ou histórico foi adulterado."
            )
        return wallet

    def summary(self) -> dict[str, Any]:
        return {
            "wallet_id": self.wallet_id,
            "holder_name": self.holder_name,
            "role": self.role,
            "device_id": self.device_id,
            "balance_cents": self.balance_cents,
            "seq_counter": self.seq_counter,
            "chain_head": self.chain_head,
            "pending_sync_count": len(self.pending_sync_tokens),
            "crl_version": self.crl.crl_version,
            "chain_valid": self.verify_local_chain_integrity(),
            "vault_wiped": self.vault.wiped,
        }
