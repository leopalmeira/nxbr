"""Testes de integração da API FastAPI, segurança HTTP, rate limiting e PWA estático."""

from __future__ import annotations

import secrets
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from nxbr.core.crypto import DOMAIN_API, KdfParams, generate_nonce_hex
from nxbr.core.models import LoadVoucher, SignedCRL, WalletCertificate
from nxbr.core.vault import EncryptedKeyVault
from nxbr.core.wallet import OfflineWallet
from nxbr.server.app import create_app

FAST_TEST_KDF = KdfParams(time_cost=1, memory_cost=8192, parallelism=1, hash_len=32)


@pytest.fixture(autouse=True)
def configure_test_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    # Explicit test-only keys and sandbox mode; production defaults remain fail-closed.
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "11" * 32)
    monkeypatch.setenv("NXBR_ENABLE_SANDBOX_PIX", "true")
    monkeypatch.setenv("NXBR_ADMIN_API_TOKEN", "test-admin-token")
    monkeypatch.setenv("NXBR_ENABLE_TEST_CREDIT", "false")


def test_api_security_headers_and_pwa_assets(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "test.db")
    client = TestClient(app)

    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    assert resp.headers["X-Frame-Options"] == "DENY"
    assert resp.headers["Referrer-Policy"] == "no-referrer"
    assert "script-src 'self'" in resp.headers["Content-Security-Policy"]
    assert "no-store" in resp.headers["Cache-Control"]

    # PWA 100% self-hosted (zero CDN)
    for asset in ("/", "/sw.js", "/static/styles.css", "/static/ed25519.js", "/static/qr.js", "/static/crypto-bridge.js", "/static/wallet-store.js", "/static/app.js"):
        r = client.get(asset)
        assert r.status_code == 200, f"Falha ao servir {asset}"


def test_api_strict_validation_rejects_extra_fields_and_invalid_amounts(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "val.db")
    client = TestClient(app)

    # Campo extra injection rejeitado (extra="forbid")
    r = client.post(
        "/api/v1/wallets/register",
        json={
            "holder_name": "Teste",
            "document": "12345678900",
            "role": "CLIENT",
            "device_id": "DEV-TEST-0001",
            "public_key_hex": "a" * 64,
            "is_admin": True,
        },
    )
    assert r.status_code == 422

    # A carga Pix exige autenticação antes de processar o corpo.
    r2 = client.post(
        "/api/v1/pix/load/create",
        json={"wallet_id": "NXBR-USER-000001", "amount_cents": -500},
    )
    assert r2.status_code == 401


def test_wallet_transfer_request_accepts_signed_action_field(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "transfer-validation.db")
    client = TestClient(app)
    # A assinatura é inválida e a carteira não existe de propósito: o importante
    # é provar que o schema aceita o payload real do app e avança para autenticação,
    # em vez de rejeitá-lo antes com 422 por causa do campo "action".
    response = client.post(
        "/api/v1/wallets/transfer",
        json={
            "action": "WALLET_TRANSFER",
            "wallet_id": "NXBR-USER-TEST01",
            "receiver_wallet_id": "NXBR-USER-TEST02",
            "amount_cents": 100,
            "nonce": "ab" * 16,
            "timestamp": int(time.time()),
            "signature_hex": "00" * 64,
        },
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Carteira inexistente, revogada ou indisponível."


def test_api_rate_limiting_enforced(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "rl.db", rate_limit_max=5)
    client = TestClient(app)
    for _ in range(5):
        assert client.get("/api/v1/health").status_code == 200
    blocked = client.get("/api/v1/health")
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers


def test_api_full_e2e_register_pix_offline_sync_and_signed_withdraw(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "e2e.db")
    client = TestClient(app)

    def reg_via_api(name: str, doc: str, role: str, pin: str) -> OfflineWallet:
        prefix = {"CLIENT": "USER", "MERCHANT": "LOJA"}[role]
        wid = f"NXBR-{prefix}-{secrets.token_hex(3).upper()}"
        dev = f"DEV-{prefix}-{secrets.token_hex(6)}"
        vault = EncryptedKeyVault.create(
            wallet_id=wid, device_id=dev, pin=pin, kdf_params=FAST_TEST_KDF
        )
        res = client.post(
            "/api/v1/wallets/register",
            json={
                "holder_name": name,
                "document": doc,
                "email": f"{wid.lower()}@test.invalid",
                "password": pin,
                "role": role,
                "device_id": dev,
                "public_key_hex": vault.public_key_hex,
                "wallet_id": wid,
            },
        )
        assert res.status_code == 201
        body = res.json()
        return OfflineWallet(
            ca_public_key_hex=body["ca_public_key"],
            certificate=WalletCertificate.model_validate(body["certificate"]),
            crl=SignedCRL.model_validate(body["crl"]),
            vault=vault,
        )

    joao = reg_via_api("João API", "11122233344", "CLIENT", "482917")
    loja = reg_via_api("Loja API", "55566677000188", "MERCHANT", "739154")

    # Carga Pix via API + verificação de SVG QR real gerado
    pix = client.post(
        "/api/v1/pix/load/create",
        json={"wallet_id": joao.wallet_id, "amount_cents": 10_000},
        auth=(f"{joao.wallet_id.lower()}@test.invalid", "482917"),
    )
    assert pix.status_code == 201
    assert "<svg" in pix.json()["qr_svg"]
    status = client.get(f"/api/v1/pix/load/{pix.json()['load_id']}", auth=(f"{joao.wallet_id.lower()}@test.invalid", "482917"))
    assert status.status_code == 200
    assert status.json()["status"] == "PENDING_PIX"

    conf = client.post(f"/api/v1/pix/load/{pix.json()['load_id']}/confirm", headers={"X-NXBR-Admin-Token": "test-admin-token"})
    assert conf.status_code == 200
    joao.apply_load_voucher(LoadVoucher.model_validate(conf.json()["load_voucher"]))

    # Pagamento 100% OFFLINE entre as instâncias
    chg = loja.create_charge(5_000, "739154")
    tok = joao.pay_charge(OfflineWallet.encode_charge_qr(chg), "482917")
    loja.accept_payment(OfflineWallet.encode_payment_qr(tok))

    # Sincronização via POST /api/v1/sync
    sync_resp = client.post(
        "/api/v1/sync",
        json=loja.build_sync_envelope("739154").model_dump(),
    )
    assert sync_resp.status_code == 200
    assert tok.tx_id in sync_resp.json()["confirmed_tx_ids"]

    # Saques permanecem bloqueados até a integração de um PSP real.
    # Tanto a solicitação adulterada quanto a legítima devem falhar sem alterar saldo.
    bad_wdw = client.post(
        "/api/v1/pix/withdraw",
        json={
            "wallet_id": loja.wallet_id,
            "pix_key": "atacante@pix.br",
            "amount_cents": 5_000,
            "request_nonce": generate_nonce_hex(16),
            "timestamp": int(time.time()),
            "signature_hex": "0" * 128,
        },
    )
    assert bad_wdw.status_code == 503

    ok_wdw = client.post(
        "/api/v1/pix/withdraw",
        json={
            "wallet_id": loja.wallet_id,
            "pix_key": "loja@pix.br",
            "amount_cents": 5_000,
            "request_nonce": generate_nonce_hex(16),
            "timestamp": int(time.time()),
            "signature_hex": "0" * 128,
        },
    )
    assert ok_wdw.status_code == 503
    assert "provedor de pagamentos ainda não foi integrado" in ok_wdw.json()["detail"]

    # Auditoria final íntegra e balanceada
    audit = client.get("/api/v1/audit", headers={"X-NXBR-Admin-Token": "test-admin-token"})
    assert audit.status_code == 200
    assert audit.json()["audit_chain_valid"] is True
    assert audit.json()["custody_invariant_valid"] is True



def test_persistent_root_ca_is_encrypted_and_pix_sandbox_is_opt_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app(db_path=tmp_path / "secure.db")
    stored = app.state.nxbr_db.conn.execute(
        "SELECT private_key_hex FROM ca_state WHERE id = 1"
    ).fetchone()["private_key_hex"]
    assert stored.startswith("enc:v1:")

    monkeypatch.delenv("NXBR_ENABLE_SANDBOX_PIX", raising=False)
    client = TestClient(app)
    response = client.post(
        "/api/v1/pix/load/create",
        json={"wallet_id": "NXBR-USER-000001", "amount_cents": 1000},
    )
    assert response.status_code == 401  # autenticação é exigida antes de qualquer tentativa de carga


def test_credit_code_issues_compact_offline_voucher_and_retry_is_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64
    import json

    monkeypatch.setenv("NXBR_ONE_TIME_CREDIT_CODE", "NXBR-OFFLINE-TEST-2026")
    app = create_app(db_path=tmp_path / "credit-code.db")
    client = TestClient(app)
    wallet_id = f"NXBR-USER-{secrets.token_hex(3).upper()}"
    device_id = f"DEV-USER-{secrets.token_hex(6)}"
    vault = EncryptedKeyVault.create(
        wallet_id=wallet_id,
        device_id=device_id,
        pin="482917",
        kdf_params=FAST_TEST_KDF,
    )
    registered = client.post(
        "/api/v1/wallets/register",
        json={
            "holder_name": "Carteira Voucher",
            "document": "voucher@example.com",
            "email": f"{wallet_id.lower()}@test.invalid",
            "password": "482917",
            "role": "CLIENT",
            "device_id": device_id,
            "public_key_hex": vault.public_key_hex,
            "wallet_id": wallet_id,
        },
    )
    assert registered.status_code == 201

    payload = {"wallet_id": wallet_id, "code": "NXBR-OFFLINE-TEST-2026"}
    first = client.post("/api/v1/credits/redeem", json=payload, auth=(f"{wallet_id.lower()}@test.invalid", "482917"))
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "ISSUED"
    assert body["voucher_code"].startswith("NXBR1.")
    encoded = body["voucher_code"].removeprefix("NXBR1.")
    decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    assert json.loads(decoded) == body["load_voucher"]
    assert body["load_voucher"]["wallet_id"] == wallet_id
    assert body["load_voucher"]["amount_cents"] == 100_000

    # Se a resposta HTTP se perder, repetir a solicitação na mesma carteira
    # devolve exatamente o voucher original, sem emitir novo crédito.
    retry = client.post("/api/v1/credits/redeem", json=payload, auth=(f"{wallet_id.lower()}@test.invalid", "482917"))
    assert retry.status_code == 200
    assert retry.json()["voucher_code"] == body["voucher_code"]



def test_wallet_history_and_partial_refund_are_mirrored_for_both_wallets(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "wallet-history-refund.db")
    client = TestClient(app)

    def register(name: str, role: str, pin: str):
        wallet_id = f"NXBR-USER-{secrets.token_hex(3).upper()}"
        device_id = f"DEV-USER-{secrets.token_hex(6)}"
        vault = EncryptedKeyVault.create(wallet_id=wallet_id, device_id=device_id, pin=pin, kdf_params=FAST_TEST_KDF)
        response = client.post("/api/v1/wallets/register", json={
            "holder_name": name, "document": f"{wallet_id}@test.invalid", "role": role,
            "device_id": device_id, "public_key_hex": vault.public_key_hex, "wallet_id": wallet_id,
        })
        assert response.status_code == 201
        return wallet_id, vault, pin

    sender_id, sender_vault, sender_pin = register("Pagador Teste", "CLIENT", "482917")
    receiver_id, receiver_vault, receiver_pin = register("Recebedor Teste", "MERCHANT", "739154")
    with app.state.nxbr_db._lock:
        app.state.nxbr_db.conn.execute("UPDATE wallets SET server_balance_cents=5000 WHERE wallet_id=?", (sender_id,))
        app.state.nxbr_db.conn.commit()

    timestamp = int(time.time())
    nonce = generate_nonce_hex(16)
    transfer_payload = {"action":"WALLET_TRANSFER","wallet_id":sender_id,"receiver_wallet_id":receiver_id,
                        "amount_cents":3000,"nonce":nonce,"timestamp":timestamp}
    transfer_signature = sender_vault.sign_with_pin(sender_pin, DOMAIN_API, transfer_payload)
    transfer = client.post("/api/v1/wallets/transfer", json={**transfer_payload,"signature_hex":transfer_signature})
    assert transfer.status_code == 200
    transfer_id = transfer.json()["transfer_id"]

    def history(wallet_id, vault, pin):
        ts = int(time.time())
        n = generate_nonce_hex(16)
        payload = {"action":"WALLET_HISTORY","wallet_id":wallet_id,"nonce":n,"timestamp":ts}
        sig = vault.sign_with_pin(pin, DOMAIN_API, payload)
        return client.post("/api/v1/wallets/history", json={"wallet_id":wallet_id,"nonce":n,"timestamp":ts,"signature_hex":sig})

    sender_history = history(sender_id, sender_vault, sender_pin)
    receiver_history = history(receiver_id, receiver_vault, receiver_pin)
    assert sender_history.status_code == 200
    assert receiver_history.status_code == 200
    outgoing = sender_history.json()["transactions"][0]
    incoming = receiver_history.json()["transactions"][0]
    assert outgoing["transaction_id"] == transfer_id
    assert outgoing["type"] == "TRANSFER_OUT"
    assert outgoing["counterparty"] == "Recebedor Teste"
    assert incoming["type"] == "TRANSFER_IN"
    assert incoming["counterparty"] == "Pagador Teste"
    assert incoming["refundable_cents"] == 3000

    ts = int(time.time())
    n = generate_nonce_hex(16)
    refund_payload = {"action":"WALLET_REFUND","wallet_id":receiver_id,"transaction_type":"WALLET_TRANSFER",
                      "transaction_id":transfer_id,"amount_cents":1000,"nonce":n,"timestamp":ts}
    refund_signature = receiver_vault.sign_with_pin(receiver_pin, DOMAIN_API, refund_payload)
    refund = client.post("/api/v1/wallets/refund", json={**refund_payload,"signature_hex":refund_signature})
    assert refund.status_code == 200
    assert refund.json()["remaining_refundable_cents"] == 2000
    balances = app.state.nxbr_db.conn.execute(
        "SELECT wallet_id,server_balance_cents FROM wallets WHERE wallet_id IN (?,?)", (sender_id,receiver_id)
    ).fetchall()
    balance_map = {row["wallet_id"]: row["server_balance_cents"] for row in balances}
    assert balance_map[sender_id] == 3000
    assert balance_map[receiver_id] == 2000

    # A devolução também é uma operação independente no extrato das duas carteiras.
    sender_refunds = history(sender_id, sender_vault, sender_pin).json()["transactions"]
    receiver_refunds = history(receiver_id, receiver_vault, receiver_pin).json()["transactions"]
    assert any(row["type"] == "REFUND_RECEIVED" and row["amount_cents"] == 1000 for row in sender_refunds)
    assert any(row["type"] == "REFUND_SENT" and row["amount_cents"] == 1000 for row in receiver_refunds)


def test_server_generated_qr_svg_is_valid_endpoint_response(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "qr-svg.db")
    response = TestClient(app).get("/api/v1/qr/svg", params={"data":"NX1.TEST-PAYLOAD"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/svg+xml")
    assert "<svg" in response.text and "</svg>" in response.text
