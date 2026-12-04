"""Suíte Adversarial (Etapa 8 do Roteiro): Clonagem, Gasto Duplo, Replay, Rollback, MITM e Roubo."""

from __future__ import annotations

import copy
import secrets
import time

import pytest

from nxbr.core.crypto import DOMAIN_CERT, KdfParams, ed25519_sign, generate_ed25519_keypair
from nxbr.core.exceptions import (
    AccountFrozenError,
    AuthenticationError,
    DoubleSpendError,
    ProtocolError,
    ReplayAttackError,
    RevokedDeviceError,
    RollbackDetectedError,
    SignatureVerificationError,
    TokenExpiredError,
)
from nxbr.core.models import ChargeToken, OfflinePolicyLimits, WalletCertificate
from nxbr.core.vault import EncryptedKeyVault
from nxbr.core.wallet import OfflineWallet
from nxbr.server.service import NxBrServerService

from .test_offline_protocol_and_recirculation import load_pix, make_wallet

FAST_TEST_KDF = KdfParams(time_cost=1, memory_cost=8192, parallelism=1, hash_len=32)


def test_attack_token1_mitm_amount_tampering_blocked_offline() -> None:
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="10101010101", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="20202020000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, joao, 50_000, now=t0)

    chg = loja.create_charge(5_000, "739154", now=t0 + 5)
    tampered = chg.model_copy(update={"amount_cents": 50_000})

    with pytest.raises((ProtocolError, SignatureVerificationError)):
        joao.pay_charge(tampered, "482917", now=t0 + 10)
    assert joao.balance_cents == 50_000


def test_attack_forged_self_signed_certificate_rejected_offline() -> None:
    """Atacante tenta criar carteira falsa sem assinatura da Root CA."""
    server = NxBrServerService()
    t0 = int(time.time())
    loja, _ = make_wallet(server, holder_name="Loja", doc="20202020000101", role="MERCHANT", pin="739154", now=t0)

    fake_ca_priv, _ = generate_ed25519_keypair()
    atk_priv, atk_pub = generate_ed25519_keypair()
    cert_body = {
        "nxbr_ver": 1,
        "cert_serial": "cert_fake1234",
        "wallet_id": "NXBR-USER-FAKE01",
        "holder_name": "Atacante",
        "role": "CLIENT",
        "device_id": "DEV-FAKE-0001",
        "public_key": atk_pub.hex(),
        "issued_at": t0,
        "expires_at": t0 + 86400,
        "limits": OfflinePolicyLimits().model_dump(),
    }
    fake_sig = ed25519_sign(fake_ca_priv, DOMAIN_CERT, cert_body)
    fake_cert = WalletCertificate(**cert_body, ca_signature=fake_sig)

    chg = loja.create_charge(1_000, "739154", now=t0 + 5)
    # Tenta inicializar carteira com cert forjado contra CA real -> bloqueado na raiz
    vault = EncryptedKeyVault.create(
        wallet_id="NXBR-USER-FAKE01", device_id="DEV-FAKE-0001", pin="482917", kdf_params=FAST_TEST_KDF
    )
    with pytest.raises(SignatureVerificationError):
        OfflineWallet(
            ca_public_key_hex=server.ca.public_key_hex,
            certificate=fake_cert,
            crl=server.get_latest_crl(),
            vault=vault,
            now=t0 + 6,
        )
    assert chg.charge_id in loja.open_charges


def test_attack_replay_token2_load_voucher_and_sync_envelope() -> None:
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="30303030303", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="40404040000100", role="MERCHANT", pin="739154", now=t0)

    # Replay de LoadVoucher
    pix = server.create_pix_load(joao.wallet_id, 10_000, now=t0)
    voucher = server.confirm_pix_load(pix["load_id"], now=t0)
    joao.apply_load_voucher(voucher, now=t0)
    with pytest.raises(ReplayAttackError):
        joao.apply_load_voucher(voucher, now=t0 + 1)

    # Replay de Token 2 na mesma cobrança e pagamento duplicado da mesma cobrança
    chg1 = loja.create_charge(2_000, "739154", now=t0 + 5)
    tok = joao.pay_charge(chg1, "482917", now=t0 + 6)
    with pytest.raises(ReplayAttackError):
        joao.pay_charge(chg1, "482917", now=t0 + 7)

    loja.accept_payment(tok, now=t0 + 8)
    with pytest.raises(ReplayAttackError):
        loja.accept_payment(tok, now=t0 + 9)

    # Replay de Token 2 contra cobrança nova diferente (nonce/charge_id divergentes)
    chg2 = loja.create_charge(2_000, "739154", now=t0 + 10)
    with pytest.raises(ReplayAttackError):
        loja.accept_payment(tok, now=t0 + 11)
    assert chg2.charge_id in loja.open_charges

    # Replay de SyncEnvelope no servidor (mesmo sync_nonce)
    env = loja.build_sync_envelope("739154", now=t0 + 15)
    server.sync_wallet(env, now=t0 + 15)
    with pytest.raises(ReplayAttackError):
        server.sync_wallet(env, now=t0 + 16)


def test_attack_expired_charge_rejected_offline() -> None:
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="50505050505", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="60606060000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, joao, 10_000, now=t0)

    chg = loja.create_charge(1_000, "739154", expires_in=60, now=t0)
    with pytest.raises(TokenExpiredError):
        joao.pay_charge(chg, "482917", now=t0 + 200)


def test_attack_backup_rollback_and_local_balance_forgery_blocked() -> None:
    """Camada 3: Restaurar backup antigo ou editar saldo no disco é bloqueado imediatamente."""
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="70707070707", role="CLIENT", pin="482917", now=t0)
    loja, _ = make_wallet(server, holder_name="Loja", doc="80808080000100", role="MERCHANT", pin="739154", now=t0)
    load_pix(server, joao, 10_000, now=t0)

    # 1. Salva backup ANTES do gasto
    backup_before_spend = joao.export_snapshot()

    # 2. Gasta R$ 50,00 offline (seq_counter avança 0 -> 1 e grava na âncora!)
    chg = loja.create_charge(5_000, "739154", now=t0 + 5)
    joao.pay_charge(chg, "482917", now=t0 + 6)
    assert joao.seq_counter == 1

    # 3. Atacante tenta restaurar backup antigo no mesmo aparelho (mesma âncora)
    with pytest.raises(RollbackDetectedError):
        OfflineWallet.from_snapshot(backup_before_spend, anchor=joao.anchor, now=t0 + 10)

    # 4. Atacante edita balance_cents no snapshot para inflar saldo de R$ 50 para R$ 999.999
    forged_snapshot = copy.deepcopy(joao.export_snapshot())
    forged_snapshot["balance_cents"] = 99_999_900
    with pytest.raises(ProtocolError):
        OfflineWallet.from_snapshot(forged_snapshot, anchor=joao.anchor, now=t0 + 10)


def test_attack_cloning_and_double_spending_caught_offline_and_on_server() -> None:
    """Camadas 2, 4 e 7: Clonagem de celular e gasto duplo do mesmo saldo/seq_counter."""
    server = NxBrServerService()
    t0 = int(time.time())
    atk, _ = make_wallet(server, holder_name="Clonador", doc="90909090909", role="CLIENT", pin="482917", now=t0)
    loja1, _ = make_wallet(server, holder_name="Loja 1", doc="11111111000101", role="MERCHANT", pin="739154", now=t0)
    loja2, _ = make_wallet(server, holder_name="Loja 2", doc="22222222000102", role="MERCHANT", pin="618293", now=t0)
    load_pix(server, atk, 10_000, now=t0)

    # Clona estado completo para um 2º aparelho sem compartilhar âncora
    clone_phone = OfflineWallet.from_snapshot(atk.export_snapshot(), anchor=None, now=t0 + 1)

    # Parte A: Se tentar gastar mesmo seq_counter=1 duas vezes NA MESMA LOJA -> bloqueado 100% OFFLINE!
    chg_a1 = loja1.create_charge(10_000, "739154", now=t0 + 5)
    chg_a2 = loja1.create_charge(10_000, "739154", now=t0 + 6)
    tok_a1 = atk.pay_charge(chg_a1, "482917", now=t0 + 7)
    tok_clone_same_merchant = clone_phone.pay_charge(chg_a2, "482917", now=t0 + 8)
    assert tok_a1.seq_counter == 1 and tok_clone_same_merchant.seq_counter == 1
    loja1.accept_payment(tok_a1, now=t0 + 9)
    with pytest.raises(DoubleSpendError):
        loja1.accept_payment(tok_clone_same_merchant, now=t0 + 10)

    # Parte B: Clone gasta seq_counter=1 em LOJA 2 diferente (ambos offline!)
    clone_phone_2 = OfflineWallet.from_snapshot(
        copy.deepcopy(clone_phone.export_snapshot()), anchor=None, now=t0 + 11
    )
    # Clona a partir do estado original antes de seq=1 para gastar seq=1 na Loja 2
    # (recriando cenário clássico de 2 celulares clonados indo a 2 lojas diferentes)
    server2 = NxBrServerService()
    atk2, _ = make_wallet(server2, holder_name="Clonador 2", doc="91919191919", role="CLIENT", pin="482917", now=t0)
    m1, _ = make_wallet(server2, holder_name="Mercado A", doc="33333333000103", role="MERCHANT", pin="739154", now=t0)
    m2, _ = make_wallet(server2, holder_name="Mercado B", doc="44444444000104", role="MERCHANT", pin="618293", now=t0)
    load_pix(server2, atk2, 10_000, now=t0)
    clone2 = OfflineWallet.from_snapshot(atk2.export_snapshot(), anchor=None, now=t0 + 1)

    tx_m1 = atk2.pay_charge(m1.create_charge(10_000, "739154", now=t0 + 5), "482917", now=t0 + 6)
    tx_m2 = clone2.pay_charge(m2.create_charge(10_000, "618293", now=t0 + 5), "482917", now=t0 + 6)
    m1.accept_payment(tx_m1, now=t0 + 7)
    m2.accept_payment(tx_m2, now=t0 + 7)

    # Mercado A sincroniza primeiro -> liquida normalmente
    res1 = server2.sync_wallet(m1.build_sync_envelope("739154", now=t0 + 20), now=t0 + 20)
    assert tx_m1.tx_id in res1["confirmed_tx_ids"]
    assert len(res1["fraud_proofs"]) == 0

    # Mercado B sincroniza -> SERVIDOR DETECTA FORK NO seq_counter=1, GERA FRAUD PROOF, CONGELA CONTA E BUMP CRL!
    res2 = server2.sync_wallet(m2.build_sync_envelope("618293", now=t0 + 25), now=t0 + 25)
    assert tx_m2.tx_id not in res2["confirmed_tx_ids"]
    assert len(res2["rejected_txs"]) == 1
    assert len(res2["fraud_proofs"]) == 1
    assert res2["fraud_proofs"][0]["fraud_type"] == "SEQ_COUNTER_FORK"
    assert res2["latest_crl"].crl_version == 2
    assert server2.get_wallet(atk2.wallet_id)["status"] == "FROZEN_FRAUD"

    # Clonador congelado não consegue mais carregar Pix nem sincronizar!
    with pytest.raises(AccountFrozenError):
        server2.create_pix_load(atk2.wallet_id, 1_000, now=t0 + 30)
    with pytest.raises(RevokedDeviceError):
        server2.sync_wallet(atk2.build_sync_envelope("482917", now=t0 + 30), now=t0 + 30)
    assert server2.get_audit_report()["custody_invariant_valid"] is True
    assert clone_phone_2.wallet_id == atk.wallet_id


def test_attack_stolen_phone_airplane_mode_3_pillars_crl_gossip_and_quarantine() -> None:
    """Seção 5: Roubo em modo avião -> 3 Pilares (KYC + CRL + Quarentena) + Gossip Offline."""
    quarantine_window = 3600
    server = NxBrServerService(quarantine_seconds=quarantine_window)
    t0 = int(time.time())

    maria, recovery_code = make_wallet(
        server, holder_name="Maria", doc="51515151515", role="CLIENT", pin="482917", now=t0
    )
    loja_atualizada, _ = make_wallet(
        server, holder_name="Loja Atualizada", doc="52525252000101", role="MERCHANT", pin="739154", now=t0
    )
    loja_isolada, _ = make_wallet(
        server, holder_name="Loja Isolada", doc="53535353000102", role="MERCHANT", pin="618293", now=t0
    )
    load_pix(server, maria, 20_000, now=t0)  # R$ 200,00

    # Celular de Maria é roubado em modo avião!
    # Tentativa de recuperação com código KYC errado falha:
    new_vault = EncryptedKeyVault.create(
        wallet_id=maria.wallet_id,
        device_id=f"DEV-MARIA-NEW-{secrets.token_hex(4)}",
        pin="827364",
        kdf_params=FAST_TEST_KDF,
    )
    with pytest.raises(AuthenticationError):
        server.report_theft_and_recover(
            wallet_id=maria.wallet_id,
            recovery_code="REC-WRONG-CODE",
            new_device_id=new_vault.device_id,
            new_public_key_hex=new_vault.public_key_hex,
            now=t0 + 10,
        )

    # Maria comprova identidade (Pilar 1), revoga aparelho antigo (Pilar 2) e coloca R$ 200 em quarentena (Pilar 3)
    rec = server.report_theft_and_recover(
        wallet_id=maria.wallet_id,
        recovery_code=recovery_code,
        new_device_id=new_vault.device_id,
        new_public_key_hex=new_vault.public_key_hex,
        now=t0 + 15,
    )
    assert rec["quarantined_cents"] == 20_000
    assert rec["crl"].crl_version == 2
    assert rec["new_recovery_code"] != recovery_code
    rotated_attempt = EncryptedKeyVault.create(
        wallet_id=maria.wallet_id,
        device_id=f"DEV-MARIA-ROTATED-{secrets.token_hex(4)}",
        pin="827365",
        kdf_params=FAST_TEST_KDF,
    )
    with pytest.raises(AuthenticationError):
        server.report_theft_and_recover(
            wallet_id=maria.wallet_id,
            recovery_code=recovery_code,
            new_device_id=rotated_attempt.device_id,
            new_public_key_hex=rotated_attempt.public_key_hex,
            now=t0 + 16,
        )

    # Loja Atualizada recebe CRL v2 (online ou por gossip offline!)
    assert loja_atualizada.update_crl(rec["crl"]) is True

    # Ladrão (supondo que descobriu o PIN) tenta gastar na Loja Atualizada (100% OFFLINE) -> BARRADO pela CRL!
    chg_upd = loja_atualizada.create_charge(4_000, "739154", now=t0 + 20)
    tok_thief_1 = maria.pay_charge(chg_upd, "482917", now=t0 + 22)
    with pytest.raises(RevokedDeviceError):
        loja_atualizada.accept_payment(tok_thief_1, now=t0 + 25)

    # Ladrão gasta R$ 40,00 na Loja Isolada que ainda tinha CRL v1 (realidade física do modo avião!)
    chg_iso = loja_isolada.create_charge(4_000, "618293", now=t0 + 30)
    tok_thief_2 = maria.pay_charge(chg_iso, "482917", now=t0 + 32)
    loja_isolada.accept_payment(tok_thief_2, now=t0 + 35)

    # Assim que o celular roubado toca na internet para sincronizar -> BLOQUEADO na hora!
    with pytest.raises(RevokedDeviceError):
        server.sync_wallet(maria.build_sync_envelope("482917", now=t0 + 40), now=t0 + 40)

    # Loja Isolada sincroniza -> servidor liquida os R$ 40 a partir da quarentena (restam R$ 160 protegidos!)
    res_iso = server.sync_wallet(loja_isolada.build_sync_envelope("618293", now=t0 + 50), now=t0 + 50)
    assert tok_thief_2.tx_id in res_iso["confirmed_tx_ids"]
    assert server.get_wallet(maria.wallet_id)["quarantined_cents"] == 16_000
    assert server.get_wallet(loja_isolada.wallet_id)["server_balance_cents"] == 4_000

    # Tentar liberar quarentena antes do prazo falha
    with pytest.raises(ProtocolError):
        server.release_quarantine(maria.wallet_id, now=t0 + 100)

    # Após janela de quarentena, Maria recebe os R$ 160,00 intactos no celular novo!
    released = server.release_quarantine(maria.wallet_id, now=t0 + 15 + quarantine_window + 1)
    assert released["released_cents"] == 16_000
    maria_new_phone = OfflineWallet(
        ca_public_key_hex=server.ca.public_key_hex,
        certificate=rec["new_certificate"],
        crl=rec["crl"],
        vault=new_vault,
        now=t0 + 15 + quarantine_window + 2,
    )
    maria_new_phone.apply_load_voucher(released["load_voucher"], now=t0 + 15 + quarantine_window + 3)
    assert maria_new_phone.balance_cents == 16_000

    audit = server.get_audit_report()
    assert audit["audit_chain_valid"] is True
    assert audit["custody_invariant_valid"] is True


def test_attack_sql_audit_ledger_tampering_detected() -> None:
    """Se alguém adulterar diretamente o SQLite no servidor, a hash-chain acusa na hora."""
    server = NxBrServerService()
    t0 = int(time.time())
    joao, _ = make_wallet(server, holder_name="João", doc="61616161616", role="CLIENT", pin="482917", now=t0)
    load_pix(server, joao, 10_000, now=t0)

    assert server.db.verify_audit_ledger_integrity()[0] is True

    # Adultera diretamente no banco de dados o valor de carga de R$ 100 para R$ 999.999
    server.db.conn.execute(
        "UPDATE audit_ledger SET amount_cents = 99999900 WHERE event_type = 'PIX_LOAD_CONFIRMED'"
    )
    server.db.conn.commit()

    ok, _ = server.db.verify_audit_ledger_integrity()
    assert ok is False
