"""Testes unitários do núcleo criptográfico, cofre AES-256-GCM/Argon2id e anti-rollback."""

from __future__ import annotations

from pathlib import Path

import pytest

from nxbr.core.crypto import (
    DOMAIN_CERT,
    DOMAIN_CHARGE,
    DOMAIN_PAY,
    DOMAIN_SHORT_CHARGE,
    KdfParams,
    canonical_json,
    decode_qr_packet,
    derive_short_code,
    ed25519_sign,
    ed25519_verify,
    encode_qr_packet,
    generate_ed25519_keypair,
    validate_pin_format,
)
from nxbr.core.exceptions import (
    AuthenticationError,
    ProtocolError,
    RollbackDetectedError,
    SignatureVerificationError,
    VaultWipedError,
    WeakPinError,
)
from nxbr.core.vault import EncryptedKeyVault, FileMonotonicAnchor, InMemoryMonotonicAnchor

# Parâmetros Argon2id reduzidos apenas nos testes unitários rápidos; produção usa 64 MiB (PRODUCTION_KDF)
FAST_TEST_KDF = KdfParams(time_cost=1, memory_cost=8192, parallelism=1, hash_len=32)


def test_canonical_json_rejects_floats_and_is_deterministic() -> None:
    a = {"b": 2, "a": 1, "nested": {"z": True, "y": "R$ 50,00"}}
    b = {"nested": {"y": "R$ 50,00", "z": True}, "a": 1, "b": 2}
    assert canonical_json(a) == canonical_json(b)

    with pytest.raises(ProtocolError):
        canonical_json({"amount": 50.00})


def test_ed25519_domain_separation_prevents_cross_protocol_reuse() -> None:
    priv, pub = generate_ed25519_keypair()
    payload = {"tx_id": "tx_12345678", "amount_cents": 5000}
    sig = ed25519_sign(priv, DOMAIN_CHARGE, payload)

    # Válida no domínio correto
    ed25519_verify(pub.hex(), DOMAIN_CHARGE, payload, sig)

    # Deve falhar em domínio diferente (cross-protocol attack)
    with pytest.raises(SignatureVerificationError):
        ed25519_verify(pub.hex(), DOMAIN_PAY, payload, sig)
    with pytest.raises(SignatureVerificationError):
        ed25519_verify(pub.hex(), DOMAIN_CERT, payload, sig)

    # Deve falhar se 1 centavo mudar
    with pytest.raises(SignatureVerificationError):
        ed25519_verify(pub.hex(), DOMAIN_CHARGE, {"tx_id": "tx_12345678", "amount_cents": 5001}, sig)


def test_short_code_format_and_determinism() -> None:
    c1 = derive_short_code(DOMAIN_SHORT_CHARGE, {"id": "chg_1", "amount_cents": 5000})
    c2 = derive_short_code(DOMAIN_SHORT_CHARGE, {"amount_cents": 5000, "id": "chg_1"})
    c3 = derive_short_code(DOMAIN_SHORT_CHARGE, {"id": "chg_1", "amount_cents": 5001})
    assert c1 == c2
    assert c1 != c3
    assert len(c1) == 9 and c1[4] == "-"
    # Garante ausência de caracteres ambíguos 0, O, 1, I
    for ch in ("0", "O", "1", "I"):
        assert ch not in c1


def test_qr_packet_codec_and_dos_limit() -> None:
    encoded = encode_qr_packet("NX1", {"amount_cents": 5000, "id": "abc"})
    assert encoded.startswith("NX1.")
    decoded = decode_qr_packet(encoded, "NX1")
    assert decoded == {"amount_cents": 5000, "id": "abc"}

    with pytest.raises(ProtocolError):
        decode_qr_packet(encoded, "NX2")

    # Proteção contra DoS com payload gigante
    with pytest.raises(ProtocolError):
        decode_qr_packet("NX1." + ("A" * 50_000), "NX1")


def test_pin_strength_policy() -> None:
    validate_pin_format("482917")
    for bad in ("123456", "000000", "111111", "654321", "12345", "1234567", "abcdef"):
        with pytest.raises(WeakPinError):
            validate_pin_format(bad)


def test_vault_aad_binding_pin_change_and_5_attempt_wipe() -> None:
    anchor = InMemoryMonotonicAnchor("NXBR-USER-001", "DEV-001", "0" * 64)
    vault = EncryptedKeyVault.create(
        wallet_id="NXBR-USER-001",
        device_id="DEV-001",
        pin="482917",
        kdf_params=FAST_TEST_KDF,
        anchor=anchor,
    )

    # Assinatura legítima funciona e não deixa chave privada exposta
    sig = vault.sign_with_pin("482917", DOMAIN_PAY, {"amount_cents": 1000})
    ed25519_verify(vault.public_key_hex, DOMAIN_PAY, {"amount_cents": 1000}, sig)

    # Transplante de cofre para outro device_id quebra AAD do AES-256-GCM
    transplanted = EncryptedKeyVault.from_dict({**vault.to_dict(), "device_id": "DEV-ATTACKER"})
    with pytest.raises(AuthenticationError):
        transplanted.sign_with_pin("482917", DOMAIN_PAY, {"amount_cents": 1000})

    # Rotação de PIN preserva mesma chave pública e invalida PIN antigo
    vault.change_pin("482917", "904182")
    with pytest.raises(AuthenticationError):
        vault.sign_with_pin("482917", DOMAIN_PAY, {"amount_cents": 1000})
    sig2 = vault.sign_with_pin("904182", DOMAIN_PAY, {"amount_cents": 1000})
    ed25519_verify(vault.public_key_hex, DOMAIN_PAY, {"amount_cents": 1000}, sig2)

    # 4 erros seguidos + 1 acerto reseta contador; depois 5 erros destroem o cofre!
    for _ in range(4):
        with pytest.raises(AuthenticationError):
            vault.sign_with_pin("319283", DOMAIN_PAY, {"x": 1})
    assert vault.failed_pin_attempts == 4
    vault.sign_with_pin("904182", DOMAIN_PAY, {"x": 1})
    assert vault.failed_pin_attempts == 0

    for attempt in range(1, 5):
        with pytest.raises(AuthenticationError):
            vault.sign_with_pin("319283", DOMAIN_PAY, {"x": 1})
        assert vault.failed_pin_attempts == attempt

    # 5ª tentativa falha -> ZEROIZATION permanente
    with pytest.raises(VaultWipedError):
        vault.sign_with_pin("319283", DOMAIN_PAY, {"x": 1})
    assert vault.wiped is True
    assert anchor.read_state().wiped is True

    # Mesmo com o PIN correto agora, o cofre foi destruído!
    with pytest.raises(VaultWipedError):
        vault.sign_with_pin("904182", DOMAIN_PAY, {"x": 1})


def test_file_monotonic_anchor_tamper_and_rollback_detection(tmp_path: Path) -> None:
    anchor_file = tmp_path / "wallet.anchor"
    seal_key = b"\x42" * 32
    anchor = FileMonotonicAnchor(
        anchor_file,
        wallet_id="NXBR-USER-999",
        device_id="DEV-999",
        initial_chain_head="a" * 64,
        seal_key=seal_key,
    )
    anchor.commit(1, "b" * 64)
    anchor.commit(2, "c" * 64)

    # Rollback para seq=1 bloqueado
    with pytest.raises(RollbackDetectedError):
        anchor.assert_not_rolled_back(1, "b" * 64)

    # Mesmo seq=2 mas chain_head divergente bloqueado
    with pytest.raises(RollbackDetectedError):
        anchor.assert_not_rolled_back(2, "d" * 64)

    # Adulteração manual do arquivo de âncora no disco detectada via HMAC
    content = anchor_file.read_text(encoding="utf-8").replace('"highest_seq_counter":2', '"highest_seq_counter":0')
    anchor_file.write_text(content, encoding="utf-8")
    with pytest.raises(RollbackDetectedError):
        anchor.assert_not_rolled_back(0, "a" * 64)
