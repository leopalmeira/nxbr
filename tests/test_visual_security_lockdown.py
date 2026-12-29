"""Fail-closed regression tests for the legacy visual-payment API."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from nxbr.core.exceptions import ProtocolError
from nxbr.server.app import VisualPayRequest, create_app


def test_visual_pin_schema_accepts_six_ascii_digits() -> None:
    request = VisualPayRequest(
        wallet_id="NXBR-USER-TEST01",
        customer_pin="123456",
        amount_cents=100,
        image_b64="A" * 120,
        nonce="ab" * 16,
        timestamp=int(time.time()),
        signature_hex="00" * 64,
    )
    assert request.customer_pin == "123456"


def test_legacy_visual_payment_and_public_preview_fail_closed_without_balance_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "22" * 32)
    app = create_app(db_path=tmp_path / "visual-security.db")
    client = TestClient(app)
    before = app.state.nxbr_db.conn.execute(
        "SELECT COALESCE(SUM(server_balance_cents), 0) AS total FROM wallets"
    ).fetchone()["total"]

    payment = client.post(
        "/api/v1/visual/pay",
        json={
            "wallet_id": "NXBR-USER-TEST01",
            "customer_pin": "123456",
            "amount_cents": 100,
            "image_b64": "A" * 120,
            "nonce": "ab" * 16,
            "timestamp": int(time.time()),
            "signature_hex": "00" * 64,
        },
    )
    preview = client.post(
        "/api/v1/visual/preview",
        json={"amount_cents": 100, "image_b64": "A" * 120},
    )
    after = app.state.nxbr_db.conn.execute(
        "SELECT COALESCE(SUM(server_balance_cents), 0) AS total FROM wallets"
    ).fetchone()["total"]

    assert payment.status_code == 410
    assert preview.status_code == 410
    assert before == after


def test_sensitive_wallet_and_audit_reads_require_authentication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "33" * 32)
    monkeypatch.delenv("NXBR_ADMIN_API_TOKEN", raising=False)
    app = create_app(db_path=tmp_path / "read-auth.db")
    client = TestClient(app)

    assert client.get("/api/v1/wallets").status_code == 401
    assert client.get("/api/v1/wallets/NXBR-USER-TEST01").status_code == 401
    assert client.get("/api/v1/visual/fees").status_code == 401
    assert client.get("/api/v1/visual/payment-requests").status_code == 401
    assert client.get("/api/v1/audit").status_code == 503


def test_visual_inspect_route_does_not_read_a_nonexistent_customer_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "44" * 32)
    app = create_app(db_path=tmp_path / "inspect-args.db")
    app.state.nxbr_service.inspect_visual_object = lambda **kwargs: kwargs
    client = TestClient(app)
    response = client.post(
        "/api/v1/visual/inspect",
        json={
            "wallet_id": "NXBR-USER-TEST01",
            "amount_cents": 100,
            "image_b64": "x" * 100,
            "nonce": "cd" * 16,
            "timestamp": int(time.time()),
            "signature_hex": "11" * 64,
        },
    )
    assert response.status_code == 200
    assert "customer_pin" not in response.json()


def test_test_credit_is_disabled_even_if_test_identity_is_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "55" * 32)
    monkeypatch.setenv("NXBR_TEST_ACCOUNT_EMAIL", "test-only@example.invalid")
    monkeypatch.delenv("NXBR_ENABLE_TEST_CREDIT", raising=False)
    app = create_app(db_path=tmp_path / "test-credit-disabled.db")
    with pytest.raises(ProtocolError, match="desabilitado"):
        app.state.nxbr_service.claim_test_credit("NXBR-USER-TEST01")
