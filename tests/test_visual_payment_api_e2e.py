"""End-to-end FastAPI test for buyer-device visual approval using test wallets only."""

from __future__ import annotations

import base64
import hashlib
import io
import random
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from PIL import Image

from nxbr.core.crypto import DOMAIN_API, ed25519_sign
from nxbr.server.app import create_app


def _image() -> str:
    rng = random.Random(22)
    image = Image.new("RGB", (180, 180))
    image.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256))
                   for _ in range(180 * 180)])
    out = io.BytesIO()
    image.save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


def _keypair():
    private = Ed25519PrivateKey.generate()
    private_bytes = private.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    public_bytes = private.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return private_bytes, public_bytes.hex()


def test_complete_visual_payment_requires_buyer_device_signature_and_pin(tmp_path, monkeypatch):
    monkeypatch.setenv("NXBR_CA_ENCRYPTION_KEY", "66" * 32)
    monkeypatch.setenv("NXBR_ENABLE_TEST_CREDIT", "false")
    app = create_app(db_path=tmp_path / "visual-e2e.db")
    client = TestClient(app)
    now = int(time.time())

    buyer_private, buyer_public = _keypair()
    seller_private, seller_public = _keypair()

    def register(name, email, password, role, public_key):
        response = client.post("/api/v1/wallets/register", json={
            "holder_name": name, "email": email, "password": password,
            "role": role, "device_id": "device-" + name.lower() + "-0001",
            "public_key_hex": public_key,
        })
        assert response.status_code == 201, response.text
        return response.json()["wallet_id"]

    buyer = register("Titular E2E", "buyer-e2e@example.invalid", "111111", "CLIENT", buyer_public)
    seller = register("Vendedor E2E", "seller-e2e@example.invalid", "222222", "MERCHANT", seller_public)
    buyer_auth = ("buyer-e2e@example.invalid", "111111")
    seller_auth = ("seller-e2e@example.invalid", "222222")
    app.state.nxbr_db.conn.execute(
        "UPDATE wallets SET server_balance_cents=1000 WHERE wallet_id=?", (buyer,)
    )
    app.state.nxbr_db.conn.commit()

    image_b64 = _image()
    points = [
        {"x": 5000, "y": 5000}, {"x": 6000, "y": 5000},
        {"x": 7000, "y": 5000}, {"x": 8000, "y": 5000},
        {"x": 9000, "y": 5000},
    ]
    nonce = "11" * 16
    create_payload = {
        "action": "VISUAL_CREATE", "wallet_id": buyer, "amount_cents": 1000,
        "image_hash": hashlib.sha256(image_b64.encode()).hexdigest(),
        "points": points, "nonce": nonce, "timestamp": now,
    }
    create_sig = ed25519_sign(buyer_private, DOMAIN_API, create_payload)
    created = client.post("/api/v1/visual/objects", json={
        "wallet_id": buyer, "amount_cents": 1000, "image_b64": image_b64,
        "points": points, "nonce": nonce, "timestamp": now, "signature_hex": create_sig,
    })
    assert created.status_code == 201, created.text
    object_id = created.json()["object_id"]

    pin_nonce = "22" * 16
    pin_payload = {"action":"VISUAL_PIN_SET","wallet_id":buyer,"pin":"654321",
                   "nonce":pin_nonce,"timestamp":now}
    pin_sig = ed25519_sign(buyer_private, DOMAIN_API, pin_payload)
    pin_response = client.post("/api/v1/visual/payment-pin", auth=buyer_auth, json={
        "wallet_id":buyer,"pin":"654321","nonce":pin_nonce,"timestamp":now,
        "signature_hex":pin_sig,
    })
    assert pin_response.status_code == 200, pin_response.text

    request_nonce = "33" * 16
    request_payload = {
        "action":"VISUAL_PAYMENT_REQUEST","wallet_id":seller,"amount_cents":600,
        "image_hash":hashlib.sha256(image_b64.encode()).hexdigest(),
        "nonce":request_nonce,"timestamp":now,
    }
    request_sig = ed25519_sign(seller_private, DOMAIN_API, request_payload)
    requested = client.post("/api/v1/visual/payment-requests", auth=seller_auth, json={
        "wallet_id":seller,"amount_cents":600,"image_b64":image_b64,
        "nonce":request_nonce,"timestamp":now,"signature_hex":request_sig,
    })
    assert requested.status_code == 201, requested.text
    request_id = requested.json()["request_id"]

    pending = client.get("/api/v1/visual/payment-requests", auth=buyer_auth)
    assert pending.status_code == 200
    request = pending.json()["requests"][0]
    assert request["object_id"] == object_id
    assert request["seller_wallet_id"] == seller
    assert request["amount_cents"] == 600

    approval_nonce = "44" * 16
    approval_payload = {
        "action":"VISUAL_PAYMENT_APPROVE","wallet_id":buyer,
        "request_id":request_id,"object_id":object_id,"seller_wallet_id":seller,
        "amount_cents":600,"expires_at":request["expires_at"],
        "nonce":approval_nonce,"timestamp":now,
    }
    approval_sig = ed25519_sign(buyer_private, DOMAIN_API, approval_payload)
    approved = client.post(
        f"/api/v1/visual/payment-requests/{request_id}/approve", auth=buyer_auth,
        json={"wallet_id":buyer,"request_id":request_id,"customer_pin":"654321",
              "nonce":approval_nonce,"timestamp":now,"signature_hex":approval_sig},
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["receipt"]["kind"] == "VISUAL_PAYMENT"

    status = client.get(f"/api/v1/visual/payment-requests/{request_id}", auth=seller_auth)
    assert status.status_code == 200
    assert status.json()["status"] == "APPROVED"
    assert status.json()["receipt"]["kind"] == "VISUAL_CREDIT"

    object_balance = app.state.nxbr_db.conn.execute(
        "SELECT balance_cents FROM visual_objects WHERE object_id=?", (object_id,)
    ).fetchone()[0]
    seller_balance = app.state.nxbr_db.conn.execute(
        "SELECT server_balance_cents FROM wallets WHERE wallet_id=?", (seller,)
    ).fetchone()[0]
    assert object_balance == 400
    assert seller_balance == 600
