"""Testes funcionais das Fases 1 e 2: Pix On-Ramp, Offline P2P/P2B, Recirculação e Conciliação."""

from __future__ import annotations

import secrets
import time

import pytest

from nxbr.core.crypto import DOMAIN_API, KdfParams, generate_nonce_hex
from nxbr.core.exceptions import InsufficientFundsError, PolicyLimitError, ProtocolError
from nxbr.core.models import OfflinePolicyLimits
from nxbr.core.vault import EncryptedKeyVault
from nxbr.core.wallet import OfflineWallet
from nxbr.server.service import NxBrServerService

FAST_TEST_KDF = KdfParams(time_cost=1, memory_cost=8192, parallelism=1, hash_len=32)


def make_wallet(
    server: NxBrServerService,
    *,
    holder_name: str,
    doc: str,
    role: str,
    pin: str,
    limits: OfflinePolicyLimits | None = None,
    now: int | None = None,
) -> tuple[OfflineWallet, str]:
    prefix = {"CLIENT": "USER", "MERCHANT": "LOJA", "SUPPLIER": "FORN"}[role]
    wid = f"NXBR-{prefix}-{secrets.token_hex(3).upper()}"
    dev_id = f"DEV-{prefix}-{secrets.token_hex(6)}"
    vault = EncryptedKeyVault.create(
        wallet_id=wid,
        device_id=dev_id,
        pin=pin,
        kdf_params=FAST_TEST_KDF,
    )
    reg = server.register_wallet(
        holder_name=holder_name,
        document=doc,
        role=role,
        device_id=dev_id,
        public_key_hex=vault.public_key_hex,
        wallet_id=wid,
        limits=limits,
        now=now,
    )
    wallet = OfflineWallet(
        ca_public_key_hex=reg["ca_public_key"],
        certificate=reg["certificate"],
        crl=reg["crl"],
        vault=vault,
        now=now,
    )
    return wallet, reg["recovery_code"]


def load_pix(server: NxBrServerService, wallet: OfflineWallet, amount_cents: int, now: int | None = None) -> None:
    created = server.create_pix_load(wallet.wallet_id, amount_cents, now=now)
    voucher = server.confirm_pix_load(created["load_id"], now=now)
    wallet.apply_load_voucher(voucher, now=now)


def test_full_spec_journey_load_offline_pay_recirculate_sync_withdraw() -> None:
    """Reproduz passo a passo a Jornada Completa da Seção 3 da especificação NxBr."""
    server = NxBrServerService()
    t0 = int(time.time())

    joao, _ = make_wallet(server, holder_name="João Silva", doc="11122233344", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja Exemplo", doc="12345678000199", role="MERCHANT", pin="739154", now=t0)
    forn, _ = make_wallet(server, holder_name="Fornecedor Central", doc="98765432000155", role="SUPPLIER", pin="618293", now=t0)

    # Etapa A: Carga Pix Online (João R$ 100,00 | Loja R$ 200,00)
    load_pix(server, joao, 10_000, now=t0)
    load_pix(server, loja, 20_000, now=t0)
    assert joao.balance_cents == 10_000
    assert loja.balance_cents == 20_000

    # Etapa B: Pagamento Presencial 100% Offline (R$ 50,00 via QR Code)
    token1 = loja.create_charge(5_000, "739154", now=t0 + 10)
    qr_t1 = OfflineWallet.encode_charge_qr(token1)

    preview = joao.inspect_charge(qr_t1, now=t0 + 12)
    assert preview["receiver_name"] == "Loja Exemplo"
    assert preview["current_balance_cents"] == 10_000
    assert preview["balance_after_cents"] == 5_000
    assert preview["sufficient_funds"] is True

    token2 = joao.pay_charge(qr_t1, "482917", now=t0 + 15)
    qr_t2 = OfflineWallet.encode_payment_qr(token2)
    assert joao.balance_cents == 5_000
    assert joao.seq_counter == 1

    loja.accept_payment(qr_t2, now=t0 + 18)
    assert loja.balance_cents == 25_000

    # Etapa C: Circulação Contínua Multi-Salto 100% Offline (Loja -> Fornecedor R$ 50,00)
    chg_forn = forn.create_charge(5_000, "618293", now=t0 + 30)
    pay_forn = loja.pay_charge(chg_forn, "739154", now=t0 + 35)
    # prev_tx_hash do pagamento ao fornecedor encadeia criptograficamente com o crédito recebido de João!
    assert pay_forn.prev_tx_hash == loja.ledger[-2].new_chain_head
    forn.accept_payment(pay_forn, now=t0 + 40)

    assert joao.balance_cents == 5_000
    assert loja.balance_cents == 20_000
    assert forn.balance_cents == 5_000
    assert joao.verify_local_chain_integrity()
    assert loja.verify_local_chain_integrity()
    assert forn.verify_local_chain_integrity()

    # Registros pendentes NUNCA são apagados antes da confirmação do servidor
    assert len(joao.pending_sync_tokens) == 1
    assert len(loja.pending_sync_tokens) == 2
    assert len(forn.pending_sync_tokens) == 1

    # Etapa D: Sincronização fora de ordem (Fornecedor primeiro, depois João, depois Loja!)
    for wallet, pin in ((forn, "618293"), (joao, "482917"), (loja, "739154")):
        env = wallet.build_sync_envelope(pin, now=t0 + 60)
        res = server.sync_wallet(env, now=t0 + 60)
        wallet.confirm_sync(
            confirmed_tx_ids=res["confirmed_tx_ids"],
            latest_crl=res["latest_crl"],
            server_timestamp=res["server_timestamp"],
        )
        assert len(wallet.pending_sync_tokens) == 0

    # Saldo conciliado no servidor bate exatamente com os saldos locais!
    assert server.get_wallet(joao.wallet_id)["server_balance_cents"] == 5_000
    assert server.get_wallet(loja.wallet_id)["server_balance_cents"] == 20_000
    assert server.get_wallet(forn.wallet_id)["server_balance_cents"] == 5_000

    # Etapa E: Saque Pix Off-Ramp assinado em Ed25519 pelo Fornecedor
    req_nonce = generate_nonce_hex(16)
    signable = {
        "action": "PIX_WITHDRAW",
        "wallet_id": forn.wallet_id,
        "pix_key": "fornecedor@banco.br",
        "amount_cents": 5_000,
        "request_nonce": req_nonce,
        "timestamp": t0 + 90,
    }
    sig = forn.vault.sign_with_pin("618293", DOMAIN_API, signable)
    wdw = server.withdraw_pix(
        wallet_id=forn.wallet_id,
        pix_key="fornecedor@banco.br",
        amount_cents=5_000,
        request_nonce=req_nonce,
        timestamp=t0 + 90,
        signature_hex=sig,
        now=t0 + 90,
    )
    assert wdw["gross_cents"] == 5_000
    assert wdw["fee_cents"] == 0  # Tarifa NxBr zerada
    assert wdw["net_cents"] == 5_000  # Valor integral, sem desconto da plataforma
    forn.apply_server_withdrawal(wdw["withdraw_id"], wdw["gross_cents"], now=t0 + 90)
    assert forn.balance_cents == 0

    # Auditoria global: Hash-chain íntegra e invariante de custódia zero-sum válida!
    audit = server.get_audit_report()
    assert audit["audit_chain_valid"] is True
    assert audit["custody_invariant_valid"] is True
    assert audit["total_pix_loads_cents"] == 30_000
    assert audit["total_pix_withdrawals_cents"] == 5_000
    assert audit["circulating_supply_cents"] == 25_000


def test_mutual_proof_when_payer_phone_breaks_before_sync() -> None:
    """Se o celular do pagador quebrar antes de sincronizar, o recibo do lojista concilia ambos."""
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="11111111111", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="22222222000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, joao, 10_000, now=t0)

    chg = loja.create_charge(6_000, "739154", now=t0 + 5)
    tok = joao.pay_charge(chg, "482917", now=t0 + 10)
    loja.accept_payment(tok, now=t0 + 12)

    # Celular de João QUEBRA e nunca mais sincroniza! Apenas a Loja sincroniza:
    env_loja = loja.build_sync_envelope("739154", now=t0 + 20)
    res = server.sync_wallet(env_loja, now=t0 + 20)
    assert tok.tx_id in res["confirmed_tx_ids"]
    assert server.get_wallet(joao.wallet_id)["server_balance_cents"] == 4_000
    assert server.get_wallet(loja.wallet_id)["server_balance_cents"] == 6_000
    assert server.get_audit_report()["custody_invariant_valid"] is True


def test_offline_policy_limits_and_ttl_enforcement() -> None:
    """Camada 6: Teto por compra, teto acumulado, contagem máxima e TTL offline."""
    server = NxBrServerService()
    t0 = int(time.time())
    strict_limits = OfflinePolicyLimits(
        max_tx_cents=3_000,
        max_offline_spend_cents=5_000,
        max_offline_tx_count=2,
        max_offline_ttl_seconds=3600,
    )
    cliente, _ = make_wallet(
        server, holder_name="Cliente Limite", doc="33333333333", role="CLIENT", pin="482917", limits=strict_limits, now=t0
    )
    loja, _ = make_wallet(server, holder_name="Loja", doc="44444444000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, cliente, 20_000, now=t0)

    # 1. Excede teto por transação (R$ 35 > R$ 30)
    chg_big = loja.create_charge(3_500, "739154", now=t0 + 5)
    with pytest.raises(PolicyLimitError):
        cliente.pay_charge(chg_big, "482917", now=t0 + 6)

    # 2. Excede teto acumulado offline (30 + 25 = 55 > 50)
    chg1 = loja.create_charge(3_000, "739154", now=t0 + 10)
    cliente.pay_charge(chg1, "482917", now=t0 + 11)
    chg2 = loja.create_charge(2_500, "739154", now=t0 + 15)
    with pytest.raises(PolicyLimitError):
        cliente.pay_charge(chg2, "482917", now=t0 + 16)

    # 3. Excede número máximo de transações offline consecutivas (max=2 -> 3ª bloqueada)
    chg2_ok = loja.create_charge(1_000, "739154", now=t0 + 20)
    cliente.pay_charge(chg2_ok, "482917", now=t0 + 21)
    chg3 = loja.create_charge(500, "739154", now=t0 + 25)
    with pytest.raises(PolicyLimitError):
        cliente.pay_charge(chg3, "482917", now=t0 + 26)

    # 4. Sincronização reseta contadores offline; mas passar do TTL (3601s) bloqueia novamente!
    env = cliente.build_sync_envelope("482917", now=t0 + 30)
    res = server.sync_wallet(env, now=t0 + 30)
    cliente.confirm_sync(
        confirmed_tx_ids=res["confirmed_tx_ids"],
        latest_crl=res["latest_crl"],
        server_timestamp=t0 + 30,
    )
    chg_late = loja.create_charge(500, "739154", now=t0 + 30 + 3601)
    with pytest.raises(PolicyLimitError):
        cliente.pay_charge(chg_late, "482917", now=t0 + 30 + 3602)


def test_insufficient_funds_never_increments_seq_counter() -> None:
    server = NxBrServerService()
    t0 = int(time.time())
    cliente, _ = make_wallet(server, holder_name="Sem Saldo", doc="55555555555", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="66666666000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, cliente, 1_000, now=t0)

    chg = loja.create_charge(2_000, "739154", now=t0 + 5)
    with pytest.raises(InsufficientFundsError):
        cliente.pay_charge(chg, "482917", now=t0 + 6)
    assert cliente.seq_counter == 0
    assert cliente.balance_cents == 1_000


def test_immutable_offline_settlement_occurs_before_any_server_sync() -> None:
    """Contrato imutável: PIN debita pagador; Token 2 válido credita cobrador offline."""
    server = NxBrServerService()
    t0 = int(time.time())
    payer, _ = make_wallet(
        server, holder_name="Pagador", doc="77777777777", role="CLIENT", pin="482917", now=t0
    )
    merchant, _ = make_wallet(
        server, holder_name="Cobrador", doc="88888888000188", role="MERCHANT", pin="739154", now=t0
    )
    load_pix(server, payer, 12_500, now=t0)

    charge = merchant.create_charge(4_250, "739154", now=t0 + 5)
    preview = payer.inspect_charge(charge, now=t0 + 6)
    assert preview["receiver_name"] == "Cobrador"
    assert preview["amount_cents"] == 4_250
    assert preview["sufficient_funds"] is True

    # A senha correta executa o débito local e emite o comprovante assinado.
    proof = payer.pay_charge(charge, "482917", now=t0 + 7)
    assert payer.balance_cents == 8_250
    assert proof.sender_id == payer.wallet_id
    assert proof.receiver_id == merchant.wallet_id
    assert proof.amount_cents == 4_250
    assert proof.short_code
    assert proof.tx_id in payer.pending_sync_tokens

    # O QR contém o pacote assinado completo; o código curto é apenas identificador.
    qr = OfflineWallet.encode_payment_qr(proof)
    decoded = OfflineWallet.decode_payment_qr(qr)
    assert decoded == proof

    # O cobrador valida localmente e credita sem sincronizar nenhum dos aparelhos.
    merchant.accept_payment(qr, now=t0 + 8)
    assert merchant.balance_cents == 4_250
    assert proof.tx_id in merchant.pending_sync_tokens
    assert payer.balance_cents + merchant.balance_cents == 12_500
    assert payer.verify_local_chain_integrity()
    assert merchant.verify_local_chain_integrity()


def test_receipt_is_bound_to_original_merchant_and_cannot_be_reused_elsewhere() -> None:
    """Token 2 destinado à Loja A não credita Loja B, mesmo com o código copiado."""
    server = NxBrServerService()
    t0 = int(time.time())
    payer, _ = make_wallet(server, holder_name="Pagador", doc="10101010101", role="CLIENT", pin="482917", now=t0)
    merchant_a, _ = make_wallet(server, holder_name="Cobrador A", doc="20202020000120", role="MERCHANT", pin="739154", now=t0)
    merchant_b, _ = make_wallet(server, holder_name="Cobrador B", doc="30303030000130", role="MERCHANT", pin="618293", now=t0)
    load_pix(server, payer, 10_000, now=t0)

    charge_a = merchant_a.create_charge(3_000, "739154", now=t0 + 5)
    token_a = payer.pay_charge(charge_a, "482917", now=t0 + 6)
    qr_a = OfflineWallet.encode_payment_qr(token_a)
    assert payer.balance_cents == 7_000
    assert token_a.receiver_id == merchant_a.wallet_id
    assert qr_a.startswith("NX2.")

    # O QR de A não representa uma cobrança aberta nem pertence à carteira B.
    with pytest.raises(ProtocolError, match="Cobrança inexistente"):
        merchant_b.accept_payment(qr_a, now=t0 + 7)
    assert merchant_b.balance_cents == 0

    # Alterar o destinatário do Token 2 invalida a assinatura do pagador.
    altered = token_a.model_copy(update={"receiver_id": merchant_b.wallet_id})
    with pytest.raises(ProtocolError):
        merchant_a.accept_payment(altered, now=t0 + 8)
    assert merchant_a.balance_cents == 0

    # A carteira destinatária correta aceita uma vez; replay não gera novo crédito.
    merchant_a.accept_payment(qr_a, now=t0 + 9)
    assert merchant_a.balance_cents == 3_000
    # Reapresentar exatamente o mesmo QR não pode gerar um segundo crédito.
    with pytest.raises(Exception):
        merchant_a.accept_payment(qr_a, now=t0 + 10)
    assert merchant_a.balance_cents == 3_000
