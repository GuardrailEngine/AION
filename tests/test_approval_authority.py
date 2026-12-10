from __future__ import annotations

import os
import sqlite3
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from aion.approval_authority import (
    ApprovalAuthority,
    ApprovalAuthorityError,
    OwnerApprovalSigner,
)
from aion.execution.channel import ConfirmationChannel

# RFC 8032 Ed25519 test-vector seed. This well-known test-only key is not the
# owner key and is never used as the default pinned authority.
_RFC8032_TEST_SEED = bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
)


def _test_authority(tmp_path: Path) -> tuple[ApprovalAuthority, OwnerApprovalSigner]:
    key = Ed25519PrivateKey.from_private_bytes(_RFC8032_TEST_SEED)
    private_path = tmp_path / "rfc8032-test-private.pem"
    public_path = tmp_path / "rfc8032-test-public.pem"
    private_bytes = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    descriptor = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(private_bytes)
    public_path.write_bytes(
        key.public_key().public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    )
    authority = ApprovalAuthority(public_path)
    signer = OwnerApprovalSigner(private_path, authority)
    return authority, signer


def _db_epoch(tmp_path: Path) -> int:
    connection = sqlite3.connect(tmp_path / "clock.sqlite")
    try:
        return int(connection.execute("SELECT CAST(strftime('%s', 'now') AS INTEGER)").fetchone()[0])
    finally:
        connection.close()


def _event_and_payload():
    payload = {"value": {"status": "approved"}}
    channel = ConfirmationChannel(ttl_seconds=300)
    event = channel.issue(
        action="update_resource",
        tool="sqlite_target",
        session_id="authority-test-session",
        payload=payload,
        target_ref="sqlite:test-device:test-inode:resource-1",
        target_version="1",
        target_hash="a" * 64,
        expected_generation=1,
    )
    return event, payload


def test_default_authority_loads_the_repository_pinned_ed25519_key():
    authority = ApprovalAuthority()

    assert authority.public_key_path.name == "pinned_public_key.pem"
    assert isinstance(authority._public_key, Ed25519PublicKey)
    assert ApprovalAuthority.is_repository_pinned(authority) is True


def test_authority_cannot_be_reconfigured_or_have_verifier_methods_shadowed():
    authority = ApprovalAuthority()

    with pytest.raises(AttributeError, match="immutable"):
        authority._public_key = object()
    with pytest.raises(AttributeError):
        authority.verify = lambda *args, **kwargs: None

    assert ApprovalAuthority.is_repository_pinned(authority) is True


def test_custom_test_authority_remains_usable_for_verifier_tests_but_is_not_pinned(
    tmp_path,
):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0013")

    authority.verify(receipt, event, payload, now_epoch=now)
    assert ApprovalAuthority.is_repository_pinned(authority) is False


def test_owner_signer_and_verifier_bind_event_payload_and_target(tmp_path):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)

    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0001")

    assert receipt.request_id == event.request_id
    assert receipt.confirmation_event_id == event.request_id
    assert receipt.signed_claims()["payload_hash"] == event.payload_hash
    authority.verify(receipt, event, payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="approval_claim_mismatch"):
        authority.verify(receipt, event, {"value": {"status": "changed"}}, now_epoch=now)


def test_signature_tampering_is_rejected_before_claims_are_trusted(tmp_path):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0002")

    forged = replace(receipt, target_hash="b" * 64)

    with pytest.raises(ApprovalAuthorityError, match="approval_signature_invalid"):
        authority.verify(forged, event, payload, now_epoch=now)


def test_expired_and_future_receipts_fail_closed(tmp_path):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0003")

    with pytest.raises(ApprovalAuthorityError, match="approval_expired"):
        authority.verify(receipt, event, payload, now_epoch=receipt.expires_at)
    with pytest.raises(ApprovalAuthorityError, match="approval_not_yet_valid"):
        authority.verify(receipt, event, payload, now_epoch=receipt.issued_at - 1)


def test_missing_or_non_ed25519_pinned_key_is_not_replaced_by_a_fallback(tmp_path):
    with pytest.raises(ApprovalAuthorityError, match="approval_authority_unavailable"):
        ApprovalAuthority(tmp_path / "missing.pem")

    bad_key = tmp_path / "bad-key.pem"
    bad_key.write_text("not a public key", encoding="ascii")
    with pytest.raises(ApprovalAuthorityError, match="approval_authority_unavailable"):
        ApprovalAuthority(bad_key)


def test_private_key_must_be_outside_repo_and_owner_only(tmp_path):
    authority, _ = _test_authority(tmp_path)
    with pytest.raises(ApprovalAuthorityError, match="approval_signing_key_unavailable"):
        OwnerApprovalSigner(tmp_path / "missing-private.pem", authority)
    with pytest.raises(ApprovalAuthorityError, match="external_approval_unavailable"):
        OwnerApprovalSigner(tmp_path / "rfc8032-test-private.pem", object())
    repo_key = Path(__file__).resolve().parents[1] / "aion" / "pinned_public_key.pem"
    with pytest.raises(ApprovalAuthorityError, match="signing_key_must_be_outside_repository"):
        OwnerApprovalSigner(repo_key, authority)

    insecure_key = tmp_path / "insecure.pem"
    key = Ed25519PrivateKey.from_private_bytes(_RFC8032_TEST_SEED)
    insecure_key.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    os.chmod(insecure_key, 0o644)
    with pytest.raises(ApprovalAuthorityError, match="signing_key_permissions_invalid"):
        OwnerApprovalSigner(insecure_key, authority)


def test_verifier_rejects_wrong_receipt_event_clock_and_signature_shapes(tmp_path):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0010")

    with pytest.raises(ApprovalAuthorityError, match="approval_receipt_invalid"):
        authority.verify(None, event, payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="unissued_confirmation"):
        authority.verify(receipt, object(), payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        authority.verify(receipt, event, payload, now_epoch=True)
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        authority.verify(receipt, event, payload, now_epoch=now, allow_expired=1)
    with pytest.raises(ApprovalAuthorityError, match="approval_signature_invalid"):
        authority.verify(replace(receipt, signature="!"), event, payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="approval_signature_invalid"):
        authority.verify(replace(receipt, signature="AA=="), event, payload, now_epoch=now)


def test_verifier_rejects_naive_event_times_and_incomplete_target_binding(tmp_path):
    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0011")

    naive_event = replace(event, issued_at=datetime(2020, 1, 1))
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        authority.verify(receipt, naive_event, payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="target_binding_incomplete"):
        authority.verify(
            receipt,
            replace(event, expected_generation=0),
            payload,
            now_epoch=now,
        )
    with pytest.raises(ApprovalAuthorityError, match="target_binding_incomplete"):
        authority.verify(
            receipt,
            replace(event, target_version="01"),
            payload,
            now_epoch=now,
        )
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        authority.verify(receipt, event, object(), now_epoch=now)


def test_noncanonical_claims_and_signer_inputs_fail_closed(tmp_path):
    import base64

    from aion.approval_authority import SignedApprovalReceipt, _canonical_bytes

    authority, signer = _test_authority(tmp_path)
    event, payload = _event_and_payload()
    now = _db_epoch(tmp_path)
    receipt = signer.sign(event, payload, issued_at=now, jti="test-token-id-0012")
    private_key = Ed25519PrivateKey.from_private_bytes(_RFC8032_TEST_SEED)
    bad_jti = replace(receipt, jti="short", signature="")
    bad_jti = replace(
        bad_jti,
        signature=base64.b64encode(
            private_key.sign(_canonical_bytes(bad_jti.signed_claims()))
        ).decode("ascii"),
    )
    assert type(bad_jti) is SignedApprovalReceipt
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        authority.verify(bad_jti, event, payload, now_epoch=now)
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        _canonical_bytes({"bad": object()})
    with pytest.raises(ApprovalAuthorityError, match="unissued_confirmation"):
        signer.sign(object(), payload, issued_at=now)
    with pytest.raises(ApprovalAuthorityError, match="approval_protocol_invalid"):
        signer.sign(event, payload, issued_at=True)
