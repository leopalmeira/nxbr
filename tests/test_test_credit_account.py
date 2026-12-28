from __future__ import annotations

from nxbr.core.crypto import generate_ed25519_keypair
from nxbr.server.database import NxBrDatabase
from nxbr.server.service import NxBrServerService


def _register(service: NxBrServerService, email: str, suffix: str):
    private, public = generate_ed25519_keypair()
    return service.register_wallet(
        holder_name="Conta de Teste",
        document=email,
        role="CLIENT",
        device_id=f"DEVICE-{suffix}-123456",
        public_key_hex=public.hex(),
    )


def test_configured_test_account_receives_exactly_one_non_redeemable_credit(monkeypatch):
    monkeypatch.setenv("NXBR_TEST_ACCOUNT_EMAIL", "tester@nxbr.test")
    monkeypatch.setenv("NXBR_TEST_CREDIT_CENTS", "1000000")
    db = NxBrDatabase(":memory:")
    service = NxBrServerService(db)

    first = _register(service, "tester@nxbr.test", "ONE")
    assert first["test_credit_voucher"] is not None
    assert first["test_credit_voucher"].amount_cents == 1_000_000
    wallet = service.get_wallet(first["wallet_id"])
    assert wallet["server_balance_cents"] == 1_000_000

    # Re-registering the same identity cannot mint another grant.
    second = _register(service, "tester@nxbr.test", "TWO")
    assert second["test_credit_voucher"] is None
    assert service.get_wallet(second["wallet_id"])["server_balance_cents"] == 0
    assert db.conn.execute("SELECT COUNT(*) FROM test_credit_grants").fetchone()[0] == 1

    audit = service.get_audit_report()
    assert audit["test_credit_supply_cents"] == 1_000_000
    assert audit["test_credit_accounts"] == 1
    assert audit["custody_invariant_valid"] is True
    db.close()


def test_non_configured_account_does_not_receive_test_credit(monkeypatch):
    monkeypatch.setenv("NXBR_TEST_ACCOUNT_EMAIL", "tester@nxbr.test")
    db = NxBrDatabase(":memory:")
    service = NxBrServerService(db)
    result = _register(service, "ordinary@nxbr.test", "NORMAL")
    assert result["test_credit_voucher"] is None
    assert service.get_wallet(result["wallet_id"])["server_balance_cents"] == 0
    db.close()
