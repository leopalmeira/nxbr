"""Atomic visual-payment approval tests. All balances are synthetic test balances."""

from __future__ import annotations

import base64
import io
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from PIL import Image
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from nxbr.server.database import NxBrDatabase
from nxbr.server.service import NxBrServerService
import nxbr.server.visual as visual


def _image_b64() -> str:
    image = Image.new("RGB", (128, 128), "white")
    for x in range(20, 108):
        for y in range(20, 108):
            image.putpixel((x, y), ((x * 7) % 255, (y * 9) % 255, ((x + y) * 5) % 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


@pytest.fixture
def payment_env(monkeypatch: pytest.MonkeyPatch):
    db = NxBrDatabase(":memory:")
    service = NxBrServerService(db)
    monkeypatch.setattr(service, "_verify_visual_request", lambda **kwargs: None)
    monkeypatch.setattr(visual, "match_fingerprint", lambda *args, **kwargs: (True, 12, 10))

    def wallet(name: str, role: str) -> str:
        private = Ed25519PrivateKey.generate()
        public = private.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        result = service.register_wallet(
            holder_name=name, document=f"test-{name}", role=role,
            device_id=f"device-{name}-0001", public_key_hex=public.hex(),
        )
        return result["wallet_id"]

    buyer = wallet("Titular", "CLIENT")
    seller_a = wallet("Vendedor A", "MERCHANT")
    seller_b = wallet("Vendedor B", "MERCHANT")
    ts = 1_700_000_000
    db.conn.execute(
        """INSERT INTO visual_objects
           (object_id,creator_wallet_id,balance_cents,status,fingerprint_json,image_b64,created_at,updated_at)
           VALUES (?,?,?,?,?,?,?,?)""",
        ("NVO-TEST-OBJECT01", buyer, 1000, "ACTIVE",
         json.dumps({"version": 1, "anchors": [], "grid": [], "histograms": []}),
         _image_b64(), ts, ts),
    )
    db.conn.execute("UPDATE wallets SET server_balance_cents=0")
    db.conn.commit()
    image = _image_b64()

    def setup_pin(pin: str = "654321") -> None:
        service.set_visual_payment_pin(
            wallet_id=buyer, pin=pin, nonce="a1" * 16,
            timestamp=ts, signature_hex="00" * 64, now=ts,
        )

    def create(seller: str, amount: int = 600, now: int = ts) -> str:
        result = service.create_visual_payment_request(
            seller_wallet_id=seller, amount_cents=amount, image_b64=image,
            nonce=(("b2" if seller == seller_a else "c3") * 16),
            timestamp=now, signature_hex="00" * 64, now=now,
        )
        return result["request_id"]

    def approve(request_id: str, *, pin: str = "654321", buyer_id: str = buyer, now: int = ts):
        return service.approve_visual_payment(
            buyer_wallet_id=buyer_id, request_id=request_id, pin=pin,
            nonce="d4" * 16, timestamp=now, signature_hex="00" * 64, now=now,
        )

    return service, db, buyer, seller_a, seller_b, setup_pin, create, approve, ts


def _balances(db: NxBrDatabase, buyer: str, sellers: tuple[str, ...]) -> tuple[int, ...]:
    obj = db.conn.execute(
        "SELECT balance_cents FROM visual_objects WHERE object_id='NVO-TEST-OBJECT01'"
    ).fetchone()[0]
    credits = tuple(db.conn.execute(
        "SELECT server_balance_cents FROM wallets WHERE wallet_id=?", (seller,)
    ).fetchone()[0] for seller in sellers)
    return (obj, *credits)


def test_wrong_pin_does_not_move_balance_and_locks_after_five_attempts(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_id = create(seller_a)
    before = _balances(db, buyer, (seller_a, seller_b))
    for _ in range(5):
        with pytest.raises(Exception):
            approve(request_id, pin="000000")
    with pytest.raises(Exception, match="bloqueada"):
        approve(request_id)
    assert _balances(db, buyer, (seller_a, seller_b)) == before


def test_expired_request_does_not_move_balance(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_id = create(seller_a)
    before = _balances(db, buyer, (seller_a, seller_b))
    with pytest.raises(Exception, match="expirado"):
        approve(request_id, now=ts + 121)
    assert _balances(db, buyer, (seller_a, seller_b)) == before


def test_another_wallet_cannot_approve_and_balance_is_unchanged(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_id = create(seller_a)
    before = _balances(db, buyer, (seller_a, seller_b))
    with pytest.raises(Exception, match="ou pertencente"):
        approve(request_id, buyer_id=seller_b)
    assert _balances(db, buyer, (seller_a, seller_b)) == before


def test_success_is_single_use_and_replay_does_not_change_balance(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_id = create(seller_a)
    before = _balances(db, buyer, (seller_a, seller_b))
    result = approve(request_id)
    after_success = _balances(db, buyer, (seller_a, seller_b))
    assert result["status"] == "APPROVED"
    assert result["receipt"]["kind"] == "VISUAL_PAYMENT"
    assert result["receipt"]["wallet_id"] == buyer
    assert after_success == (before[0] - 600, before[1] + 600, before[2])
    seller_status = service.get_visual_payment_request_status(request_id=request_id, wallet_id=seller_a)
    assert seller_status["status"] == "APPROVED"
    assert seller_status["receipt"]["kind"] == "VISUAL_CREDIT"
    assert seller_status["receipt"]["wallet_id"] == seller_a
    with pytest.raises(Exception, match="utilizado"):
        approve(request_id)
    assert _balances(db, buyer, (seller_a, seller_b)) == after_success


def test_two_simultaneous_charges_cannot_spend_same_visual_balance_twice(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_a = create(seller_a, amount=800)
    request_b = create(seller_b, amount=800)
    before = _balances(db, buyer, (seller_a, seller_b))

    def run(request_id: str, nonce: str):
        return service.approve_visual_payment(
            buyer_wallet_id=buyer, request_id=request_id, pin="654321",
            nonce=nonce, timestamp=ts, signature_hex="00" * 64, now=ts,
        )

    def attempt(args):
        try:
            return ("ok", run(*args))
        except Exception as exc:
            return ("error", str(exc))

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, [(request_a, "e5" * 16), (request_b, "f6" * 16)]))

    assert sum(1 for status, _ in outcomes if status == "ok") == 1
    after = _balances(db, buyer, (seller_a, seller_b))
    assert after[0] == before[0] - 800
    assert after[1] + after[2] == before[1] + before[2] + 800


def test_pending_request_is_bound_and_does_not_debit_before_approval(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    before = _balances(db, buyer, (seller_a, seller_b))
    request_id = create(seller_a, amount=250)
    pending = service.list_visual_payment_requests(buyer_wallet_id=buyer, now=ts)
    assert len(pending["requests"]) == 1
    assert pending["requests"][0]["request_id"] == request_id
    assert pending["requests"][0]["seller_wallet_id"] == seller_a
    assert pending["requests"][0]["amount_cents"] == 250
    assert _balances(db, buyer, (seller_a, seller_b)) == before


def test_visual_pin_is_salted_and_not_stored_as_plaintext(payment_env):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    row = db.conn.execute(
        "SELECT pin_salt,pin_hash FROM visual_payment_pins WHERE wallet_id=?", (buyer,)
    ).fetchone()
    assert len(bytes(row["pin_salt"])) == 16
    assert len(bytes(row["pin_hash"])) == 32
    assert bytes(row["pin_hash"]) != b"654321"


def test_invalid_buyer_signature_does_not_move_balance(payment_env, monkeypatch):
    service, db, buyer, seller_a, seller_b, setup, create, approve, ts = payment_env
    setup()
    request_id = create(seller_a)
    before = _balances(db, buyer, (seller_a, seller_b))

    def reject_approval(**kwargs):
        if kwargs.get("action") == "VISUAL_PAYMENT_APPROVE":
            raise ValueError("bad signature")
        return None

    monkeypatch.setattr(service, "_verify_visual_request", reject_approval)
    with pytest.raises(ValueError, match="bad signature"):
        approve(request_id)
    assert _balances(db, buyer, (seller_a, seller_b)) == before
