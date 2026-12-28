from __future__ import annotations

import base64
import cv2
import numpy as np
import pytest

from nxbr.core.crypto import DOMAIN_API, ed25519_sign, generate_ed25519_keypair
from nxbr.server.database import NxBrDatabase
from nxbr.server.service import NxBrServerService


def _photo() -> str:
    rng = np.random.default_rng(20261228)
    image = rng.integers(0, 256, (720, 720), dtype=np.uint8)
    # Stable high-contrast marks and text-like shapes make the five patches reproducible.
    for i in range(8):
        cv2.rectangle(image, (45 + i * 70, 45), (85 + i * 70, 125), 255, 3)
        cv2.circle(image, (80 + i * 70, 220), 18 + (i % 3) * 5, 0, 3)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 92])
    assert ok
    return base64.b64encode(encoded.tobytes()).decode("ascii")


def _wallet(service: NxBrServerService, role: str):
    private, public = generate_ed25519_keypair()
    result = service.register_wallet(
        holder_name=f"Carteira {role}",
        document=f"{role.lower()}@nxbr.test",
        role=role,
        device_id=f"DEVICE-{role}-123456",
        public_key_hex=public.hex(),
    )
    return result["wallet_id"], private


def _sign(private: bytes, payload: dict) -> str:
    return ed25519_sign(private, DOMAIN_API, payload)


def test_visual_object_reserves_and_pays_remaining_balance_atomically():
    db = NxBrDatabase(":memory:")
    service = NxBrServerService(db)
    owner_id, owner_private = _wallet(service, "CLIENT")
    seller_id, seller_private = _wallet(service, "MERCHANT")
    with db._lock:
        db.conn.execute("UPDATE wallets SET server_balance_cents = 12000 WHERE wallet_id = ?", (owner_id,))
        db.conn.commit()

    image_b64 = _photo()
    points = [
        {"x": 5000, "y": 5000},
        {"x": 5000, "y": 6500},
        {"x": 6500, "y": 5000},
        {"x": 5000, "y": 3500},
        {"x": 3500, "y": 5000},
    ]
    timestamp = 1_800_000_000
    create_nonce = "a" * 32
    image_hash = service._visual_payload_hash(image_b64)
    create_payload = {
        "action": "VISUAL_CREATE", "wallet_id": owner_id,
        "amount_cents": 10000, "image_hash": image_hash,
        "points": points, "nonce": create_nonce, "timestamp": timestamp,
    }
    created = service.create_visual_object(
        wallet_id=owner_id, amount_cents=10000, image_b64=image_b64,
        points=points, nonce=create_nonce, timestamp=timestamp,
        signature_hex=_sign(owner_private, create_payload), now=timestamp,
    )
    assert created["status"] == "RESERVED"
    assert created["balance_cents"] == 10000
    duplicate_nonce = "d" * 32
    duplicate_payload = {
        "action": "VISUAL_CREATE", "wallet_id": owner_id,
        "amount_cents": 1000, "image_hash": image_hash,
        "points": points, "nonce": duplicate_nonce, "timestamp": timestamp,
    }
    with pytest.raises(Exception, match="já possui uma identidade visual ativa"):
        service.create_visual_object(
            wallet_id=owner_id, amount_cents=1000, image_b64=image_b64,
            points=points, nonce=duplicate_nonce, timestamp=timestamp,
            signature_hex=_sign(owner_private, duplicate_payload), now=timestamp,
        )
    with db._lock:
        assert db.conn.execute("SELECT balance_cents FROM network_fee_pool WHERE id=1").fetchone()[0] == 1
    with db._lock:
        assert db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?", (owner_id,)).fetchone()[0] == 1999

    pay_nonce = "b" * 32
    pay_payload = {
        "action": "VISUAL_PAY", "wallet_id": seller_id,
        "amount_cents": 3500, "image_hash": image_hash,
        "nonce": pay_nonce, "timestamp": timestamp,
    }
    paid = service.pay_with_visual_object(
        wallet_id=seller_id, amount_cents=3500, image_b64=image_b64,
        nonce=pay_nonce, timestamp=timestamp,
        signature_hex=_sign(seller_private, pay_payload), now=timestamp,
    )
    assert paid["status"] == "SETTLED"
    assert paid["remaining_cents"] == 6499
    with db._lock:
        assert db.conn.execute("SELECT balance_cents FROM visual_objects WHERE object_id=?", (created["object_id"],)).fetchone()[0] == 6499
        assert db.conn.execute("SELECT server_balance_cents FROM wallets WHERE wallet_id=?", (seller_id,)).fetchone()[0] == 3500
        assert db.conn.execute("SELECT balance_cents FROM network_fee_pool WHERE id=1").fetchone()[0] == 2
    db.close()


def test_visual_api_nonce_cannot_be_replayed():
    db = NxBrDatabase(":memory:")
    service = NxBrServerService(db)
    owner_id, owner_private = _wallet(service, "CLIENT")
    with db._lock:
        db.conn.execute("UPDATE wallets SET server_balance_cents = 5000 WHERE wallet_id = ?", (owner_id,))
        db.conn.commit()
    image_b64 = _photo()
    points = [
        {"x": 5000, "y": 5000}, {"x": 5000, "y": 6500},
        {"x": 6500, "y": 5000}, {"x": 5000, "y": 3500},
        {"x": 3500, "y": 5000},
    ]
    timestamp = 1_800_000_000
    nonce = "c" * 32
    payload = {
        "action": "VISUAL_CREATE", "wallet_id": owner_id, "amount_cents": 1000,
        "image_hash": service._visual_payload_hash(image_b64), "points": points,
        "nonce": nonce, "timestamp": timestamp,
    }
    signature = _sign(owner_private, payload)
    service.create_visual_object(
        wallet_id=owner_id, amount_cents=1000, image_b64=image_b64, points=points,
        nonce=nonce, timestamp=timestamp, signature_hex=signature, now=timestamp,
    )
    with pytest.raises(Exception):
        service.create_visual_object(
            wallet_id=owner_id, amount_cents=1000, image_b64=image_b64, points=points,
            nonce=nonce, timestamp=timestamp, signature_hex=signature, now=timestamp,
        )
    db.close()
