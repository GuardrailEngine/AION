from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from aion.approval_authority import ApprovalAuthority, OwnerApprovalSigner
from aion.audit_chain import AuditChain
from aion.execution.boundary import ExecutionBoundary, ToolRegistry
from aion.execution.durable_channel import SqliteConfirmationChannel
from aion.target.sqlite_outbox import SqliteOutboxTargetProvider

_TEST_SEED = bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
)


def _canonical_json(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def _seed_resource(provider, resource_id="resource-1", value=None, *, generation=1):
    if value is None:
        value = {"status": "initial"}
    value_json = _canonical_json(value)
    content_hash = hashlib.sha256(value_json.encode("utf-8")).hexdigest()
    connection = sqlite3.connect(provider.database_path)
    try:
        connection.execute(
            "INSERT INTO aion_resources "
            "(resource_id, generation, version, value_json, content_hash) "
            "VALUES (?, ?, 1, ?, ?)",
            (resource_id, generation, value_json, content_hash),
        )
        connection.commit()
    finally:
        connection.close()


def _read_resource(provider, resource_id="resource-1"):
    connection = sqlite3.connect(provider.database_path)
    try:
        return connection.execute(
            "SELECT generation, version, value_json, content_hash "
            "FROM aion_resources WHERE resource_id = ?",
            (resource_id,),
        ).fetchone()
    finally:
        connection.close()


def _db_epoch(provider):
    connection = sqlite3.connect(provider.database_path)
    try:
        return int(
            connection.execute("SELECT CAST(strftime('%s', 'now') AS INTEGER)").fetchone()[0]
        )
    finally:
        connection.close()


def _counts(provider):
    connection = sqlite3.connect(provider.database_path)
    try:
        return {
            "aion_signed_approval_consumptions": connection.execute(
                "SELECT count(*) FROM aion_signed_approval_consumptions"
            ).fetchone()[0],
            "aion_signed_approval_executions": connection.execute(
                "SELECT count(*) FROM aion_signed_approval_executions"
            ).fetchone()[0],
            "aion_outbox": connection.execute(
                "SELECT count(*) FROM aion_outbox"
            ).fetchone()[0],
        }
    finally:
        connection.close()


@pytest.fixture
def stack(tmp_path):
    key = Ed25519PrivateKey.from_private_bytes(_TEST_SEED)
    private_path = tmp_path / "test-owner-private.pem"
    public_path = tmp_path / "test-owner-public.pem"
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
    target = SqliteOutboxTargetProvider(tmp_path / "target.sqlite")
    _seed_resource(target)
    channel = SqliteConfirmationChannel(tmp_path / "confirmations.sqlite")
    audit_sink = AuditChain(tmp_path / "audit.sqlite")
    registry = ToolRegistry()
    handler_calls = []
    registry.register(SqliteOutboxTargetProvider.TOOL, lambda data: handler_calls.append(data))
    boundary = ExecutionBoundary(
        channel,
        registry,
        target_authority=target,
        approval_provider=authority,
        audit_sink=audit_sink,
    )
    return {
        "authority": authority,
        "audit_sink": audit_sink,
        "boundary": boundary,
        "channel": channel,
        "handler_calls": handler_calls,
        "signer": signer,
        "target": target,
    }


def _request(stack, value, *, resource_id="resource-1", jti=None):
    target = stack["target"]
    target_ref = target.ref(resource_id)
    snapshot = target.snapshot(target.ACTION, target_ref)
    payload = {"value": value}
    event = stack["channel"].issue(
        action=target.ACTION,
        tool=target.TOOL,
        session_id="outbox-session-1",
        payload=payload,
        target_ref=target_ref.identity,
        target_version=snapshot.version,
        target_hash=snapshot.content_hash,
        expected_generation=snapshot.generation,
    )
    receipt = stack["signer"].sign(
        event,
        payload,
        issued_at=_db_epoch(target),
        jti=jti,
    )
    return event, receipt, payload, target_ref


def _execute(stack, request):
    event, receipt, payload, target_ref = request
    return stack["target"].apply_approved_update(
        authority=stack["authority"],
        receipt=receipt,
        event=event,
        payload=payload,
        target_ref=target_ref,
    )


def test_signed_update_commits_consumption_target_execution_and_outbox_together(stack):
    request = _request(stack, {"status": "approved"}, jti="test-outbox-token-0001")
    event, receipt, _, _ = request

    result = _execute(stack, request)

    assert result.executed is True
    assert result.reason == "ok"
    assert result.payload["request_id"] == event.request_id
    assert result.payload["version"] == 2
    assert result.payload["outbox_id"] == 1
    assert receipt.signed_claims()["aion.confirmation_event_id"] == event.request_id
    row = _read_resource(stack["target"])
    assert row[0:2] == (1, 2)
    assert json.loads(row[2]) == {"status": "approved"}
    assert row[3] == result.payload["content_hash"]
    assert stack["handler_calls"] == []
    assert stack["channel"]._is_consumed(event) is False
    assert _counts(stack["target"]) == {
        "aion_signed_approval_consumptions": 1,
        "aion_signed_approval_executions": 1,
        "aion_outbox": 1,
    }
    messages = stack["target"].pending_outbox()
    assert len(messages) == 1
    assert messages[0].request_id == event.request_id
    assert messages[0].event_type == stack["target"].OUTBOX_EVENT_TYPE
    assert messages[0].payload == {
        key: value for key, value in result.payload.items() if key != "outbox_id"
    }


def test_same_receipt_retry_returns_saved_result_without_second_update(stack):
    request = _request(stack, {"status": "approved"}, jti="test-outbox-token-0002")

    first = _execute(stack, request)
    second = _execute(stack, request)

    assert first.executed is True
    assert second.executed is True
    assert second.payload == first.payload
    assert second.payload is not first.payload
    assert _read_resource(stack["target"])[1] == 2
    assert _counts(stack["target"])["aion_outbox"] == 1


def test_concurrent_retry_of_same_approval_is_idempotent(stack):
    request = _request(stack, {"status": "concurrent"}, jti="test-outbox-token-0003")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: _execute(stack, request), range(2)))

    assert all(result.executed for result in results)
    assert results[0].payload == results[1].payload
    assert _read_resource(stack["target"])[1] == 2
    assert _counts(stack["target"])["aion_outbox"] == 1
    assert stack["handler_calls"] == []


def test_competing_updates_on_same_snapshot_allow_only_one(stack):
    requests = [
        _request(stack, {"status": "left"}, jti="test-outbox-token-0004"),
        _request(stack, {"status": "right"}, jti="test-outbox-token-0005"),
    ]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda request: _execute(stack, request), requests))

    assert sum(result.executed for result in results) == 1
    assert _read_resource(stack["target"])[1] == 2
    assert _counts(stack["target"])["aion_outbox"] == 1


def test_outbox_insert_failure_rolls_back_target_consumption_and_ledger_then_retry_succeeds(stack):
    request = _request(stack, {"status": "retry"}, jti="test-outbox-token-0006")
    connection = sqlite3.connect(stack["target"].database_path)
    try:
        connection.execute(
            "CREATE TRIGGER fail_outbox_insert BEFORE INSERT ON aion_outbox "
            "BEGIN SELECT RAISE(ABORT, 'forced_outbox_failure'); END"
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(sqlite3.IntegrityError, match="forced_outbox_failure"):
        _execute(stack, request)

    assert _read_resource(stack["target"])[1] == 1
    assert _counts(stack["target"]) == {
        "aion_signed_approval_consumptions": 0,
        "aion_signed_approval_executions": 0,
        "aion_outbox": 0,
    }
    connection = sqlite3.connect(stack["target"].database_path)
    try:
        connection.execute("DROP TRIGGER fail_outbox_insert")
        connection.commit()
    finally:
        connection.close()

    retried = _execute(stack, request)

    assert retried.executed is True
    assert _read_resource(stack["target"])[1] == 2
    assert _counts(stack["target"]) == {
        "aion_signed_approval_consumptions": 1,
        "aion_signed_approval_executions": 1,
        "aion_outbox": 1,
    }


def test_zero_row_compare_and_update_rolls_back_consumption_and_outbox(stack):
    request = _request(stack, {"status": "ignored"}, jti="test-outbox-token-0007")
    connection = sqlite3.connect(stack["target"].database_path)
    try:
        connection.execute(
            "CREATE TRIGGER ignore_resource_update BEFORE UPDATE ON aion_resources "
            "BEGIN SELECT RAISE(IGNORE); END"
        )
        connection.commit()
    finally:
        connection.close()

    result = _execute(stack, request)

    assert result.executed is False
    assert result.reason == "target_compare_and_update_failed"
    assert _read_resource(stack["target"])[1] == 1
    assert _counts(stack["target"]) == {
        "aion_signed_approval_consumptions": 0,
        "aion_signed_approval_executions": 0,
        "aion_outbox": 0,
    }


def test_reused_jti_cannot_authorize_a_second_signed_request(stack):
    first = _request(stack, {"status": "first"}, jti="test-outbox-token-0008")
    assert _execute(stack, first).executed is True
    second = _request(stack, {"status": "second"}, jti="test-outbox-token-0008")

    result = _execute(stack, second)

    assert result.executed is False
    assert result.reason == "approval_replayed"
    assert _read_resource(stack["target"])[1] == 2
    assert _counts(stack["target"])["aion_outbox"] == 1


def test_bad_signature_and_changed_payload_do_not_mutate_target(stack):
    request = _request(stack, {"status": "approved"}, jti="test-outbox-token-0009")
    event, receipt, payload, target_ref = request
    forged = replace(receipt, target_hash="f" * 64)
    result = stack["target"].apply_approved_update(
        stack["authority"], forged, event, payload, target_ref
    )
    assert result.executed is False
    assert result.reason == "approval_signature_invalid"

    changed = stack["target"].apply_approved_update(
        stack["authority"], receipt, event, {"value": {"status": "changed"}}, target_ref
    )
    assert changed.executed is False
    assert changed.reason == "approval_claim_mismatch"
    assert _read_resource(stack["target"])[1] == 1
    assert _counts(stack["target"])["aion_outbox"] == 0


def test_boundary_rejects_alternate_authority_before_consumption_or_mutation(stack):
    request = _request(
        stack,
        {"status": "must-not-apply"},
        jti="alternate-key-token-0001",
    )
    event, receipt, payload, target_ref = request
    assert ApprovalAuthority.is_repository_pinned(stack["authority"]) is False

    result = stack["boundary"].execute(
        event,
        event.action,
        event.tool,
        event.session_id,
        payload,
        target_ref=target_ref,
        approval_receipt=receipt,
    )

    assert result.executed is False
    assert result.reason == "approval_authority_not_pinned"
    assert stack["channel"]._is_consumed(event) is False
    assert _read_resource(stack["target"])[1] == 1
    assert _counts(stack["target"]) == {
        "aion_signed_approval_consumptions": 0,
        "aion_signed_approval_executions": 0,
        "aion_outbox": 0,
    }
    assert stack["handler_calls"] == []


def test_pinned_owner_key_accepts_production_update_when_configured(stack):
    private_key_path = os.environ.get("AION_OWNER_PRIVATE_KEY_PATH")
    if not private_key_path:
        pytest.skip("AION_OWNER_PRIVATE_KEY_PATH is required for pinned signing acceptance")

    authority = ApprovalAuthority()
    assert ApprovalAuthority.is_repository_pinned(authority) is True
    signer = OwnerApprovalSigner(private_key_path, authority)
    target = stack["target"]
    channel = stack["channel"]
    target_ref = target.ref("resource-1")
    snapshot = target.snapshot(target.ACTION, target_ref)
    payload = {"value": {"status": "pinned-approved"}}
    event = channel.issue(
        action=target.ACTION,
        tool=target.TOOL,
        session_id="pinned-owner-session",
        payload=payload,
        target_ref=target_ref.identity,
        target_version=snapshot.version,
        target_hash=snapshot.content_hash,
        expected_generation=snapshot.generation,
    )
    receipt = signer.sign(
        event,
        payload,
        issued_at=_db_epoch(target),
        jti="pinned-owner-acceptance-token-01",
    )
    boundary = ExecutionBoundary(
        channel,
        stack["boundary"].registry,
        target_authority=target,
        approval_provider=authority,
        audit_sink=stack["audit_sink"],
    )

    result = boundary.execute(
        event,
        target.ACTION,
        target.TOOL,
        "pinned-owner-session",
        payload,
        target_ref=target_ref,
        approval_receipt=receipt,
    )

    assert result.executed is True
    assert result.reason == "ok"
    assert channel._is_consumed(event) is True
    assert _read_resource(target)[1] == 2
    assert _counts(target) == {
        "aion_signed_approval_consumptions": 1,
        "aion_signed_approval_executions": 1,
        "aion_outbox": 1,
    }


def test_duplicate_request_id_with_changed_receipt_and_missing_outbox_fail_closed(stack):
    request = _request(stack, {"status": "first"}, jti="test-outbox-token-0010")
    assert _execute(stack, request).executed is True
    event, _, payload, target_ref = request
    different_receipt = stack["signer"].sign(
        event,
        payload,
        issued_at=_db_epoch(stack["target"]),
        jti="test-outbox-token-0011",
    )
    conflict = stack["target"].apply_approved_update(
        stack["authority"], different_receipt, event, payload, target_ref
    )
    assert conflict.reason == "request_id_conflict"

    connection = sqlite3.connect(stack["target"].database_path)
    try:
        connection.execute("DELETE FROM aion_outbox WHERE request_id = ?", (event.request_id,))
        connection.commit()
    finally:
        connection.close()
    missing = stack["target"].apply_approved_update(
        stack["authority"], request[1], event, payload, target_ref
    )
    assert missing.reason == "outbox_record_missing"


def test_target_integrity_drift_and_generation_are_checked(stack):
    request = _request(stack, {"status": "expected"}, jti="test-outbox-token-0012")
    event, receipt, payload, target_ref = request
    connection = sqlite3.connect(stack["target"].database_path)
    try:
        connection.execute(
            "UPDATE aion_resources SET content_hash = ? WHERE resource_id = ?",
            ("f" * 64, "resource-1"),
        )
        connection.commit()
    finally:
        connection.close()
    corrupted = stack["target"].apply_approved_update(
        stack["authority"], receipt, event, payload, target_ref
    )
    assert corrupted.reason == "target_integrity_error"

    connection = sqlite3.connect(stack["target"].database_path)
    try:
        value_json = _canonical_json({"status": "changed-elsewhere"})
        content_hash = hashlib.sha256(value_json.encode("utf-8")).hexdigest()
        connection.execute(
            "UPDATE aion_resources SET version = 2, value_json = ?, content_hash = ? "
            "WHERE resource_id = ?",
            (value_json, content_hash, "resource-1"),
        )
        connection.commit()
    finally:
        connection.close()
    drift = stack["target"].apply_approved_update(
        stack["authority"], receipt, event, payload, target_ref
    )
    assert drift.reason == "target_drift"
    assert _counts(stack["target"])["aion_outbox"] == 0


def test_provider_rejects_memory_path_and_replaced_database_file(tmp_path):
    with pytest.raises(ValueError, match="file-backed"):
        SqliteOutboxTargetProvider(":memory:")

    provider = SqliteOutboxTargetProvider(tmp_path / "target.sqlite")
    _seed_resource(provider)
    target_ref = provider.ref("resource-1")
    original = Path(provider.database_path)
    original.rename(tmp_path / "renamed.sqlite")
    original.write_bytes(b"")
    with pytest.raises(RuntimeError, match="target_database_identity_changed"):
        provider.snapshot(provider.ACTION, target_ref)


def test_target_database_creation_and_reopens_are_private_before_sqlite_use(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "private-target.sqlite"
    canonical_path = str(database_path.resolve(strict=False))
    real_open = os.open
    creation_observations = []

    def observe_open(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        if os.fspath(path) == canonical_path and flags & os.O_CREAT:
            mode_argument = args[0] if args else kwargs.get("mode")
            creation_observations.append(
                (flags, mode_argument, stat.S_IMODE(os.fstat(descriptor).st_mode))
            )
        return descriptor

    monkeypatch.setattr(os, "open", observe_open)
    previous_umask = os.umask(0o022)
    try:
        provider = SqliteOutboxTargetProvider(database_path)
    finally:
        os.umask(previous_umask)
    database = Path(provider.database_path)
    assert creation_observations
    create_flags, requested_mode, observed_mode = creation_observations[0]
    assert create_flags & os.O_CREAT
    assert create_flags & os.O_EXCL
    assert requested_mode == 0o600
    assert observed_mode == 0o600
    assert stat.S_IMODE(database.stat().st_mode) == 0o600

    real_connect = sqlite3.connect
    modes_at_sqlite_connect = []

    def observe_sqlite_connect(database, *args, **kwargs):
        database_value = os.fspath(database)
        assert database_value.startswith("file:/proc/self/fd/")
        descriptor = int(database_value.split("/proc/self/fd/", 1)[1].split("?", 1)[0])
        modes_at_sqlite_connect.append(stat.S_IMODE(os.fstat(descriptor).st_mode))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", observe_sqlite_connect)
    os.chmod(database, 0o644)
    reopened = SqliteOutboxTargetProvider(database)
    assert stat.S_IMODE(database.stat().st_mode) == 0o600
    os.chmod(database, 0o644)
    with pytest.raises(FileNotFoundError, match="target_not_found"):
        reopened.snapshot(reopened.ACTION, reopened.ref("missing"))
    assert stat.S_IMODE(database.stat().st_mode) == 0o600
    assert len(modes_at_sqlite_connect) >= 2
    assert all(mode == 0o600 for mode in modes_at_sqlite_connect)


def test_schema_initialization_fails_on_incompatible_existing_table(tmp_path):
    database = tmp_path / "bad-schema.sqlite"
    connection = sqlite3.connect(database)
    try:
        connection.execute("CREATE TABLE aion_resources (wrong_column TEXT)")
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(sqlite3.OperationalError):
        SqliteOutboxTargetProvider(database)


def test_reference_snapshot_and_payload_validation_fail_closed(stack):
    target = stack["target"]
    with pytest.raises(ValueError, match="non-empty string"):
        target.ref("")
    assert target.identity(object()) is None
    with pytest.raises(ValueError, match="atomic_target_execution_unavailable"):
        target.snapshot("delete_resource", target.ref("resource-1"))
    with pytest.raises(FileNotFoundError, match="target_not_found"):
        target.snapshot(target.ACTION, target.ref("missing"))

    event, receipt, payload, target_ref = _request(
        stack, {"status": "not-applied"}, jti="test-outbox-token-0013"
    )
    provider = target
    assert provider.apply_approved_update(None, receipt, event, payload, target_ref).reason == "external_approval_unavailable"
    assert provider.apply_approved_update(stack["authority"], None, event, payload, target_ref).reason == "approval_receipt_invalid"
    assert provider.apply_approved_update(stack["authority"], receipt, object(), payload, target_ref).reason == "unissued_confirmation"
    assert provider.apply_approved_update(stack["authority"], receipt, event, payload, object()).reason == "target_ref_mismatch"
    assert provider.apply_approved_update(stack["authority"], receipt, event, [], target_ref).reason == "atomic_target_execution_unavailable"
    assert provider.apply_approved_update(
        stack["authority"], receipt, replace(event, action="different"), payload, target_ref
    ).reason == "target_binding_incomplete"
    assert provider.apply_approved_update(
        stack["authority"], receipt, replace(event, target_version="01"), payload, target_ref
    ).reason == "target_binding_incomplete"
    assert provider.apply_approved_update(
        stack["authority"], receipt, event, {"value": float("nan")}, target_ref
    ).reason == "payload_invalid"
    assert _read_resource(target)[1] == 1


def test_boundary_rejects_scope_mismatches_and_invalid_references(stack):
    event, receipt, payload, target_ref = _request(
        stack, {"status": "scope"}, jti="test-outbox-token-0014"
    )
    stack["boundary"].registry.register("other-tool", lambda _: None)
    result = stack["boundary"].execute(
        event, "other-action", SqliteOutboxTargetProvider.TOOL, "outbox-session-1",
        payload, target_ref=target_ref, approval_receipt=receipt,
    )
    assert result.reason == "action_mismatch"
    result = stack["boundary"].execute(
        event, SqliteOutboxTargetProvider.ACTION, "other-tool", "outbox-session-1",
        payload, target_ref=target_ref, approval_receipt=receipt,
    )
    assert result.reason == "tool_mismatch"
    result = stack["boundary"].execute(
        event, SqliteOutboxTargetProvider.ACTION, SqliteOutboxTargetProvider.TOOL, "other-session",
        payload, target_ref=target_ref, approval_receipt=receipt,
    )
    assert result.reason == "session_mismatch"
    result = stack["boundary"].execute(
        event, SqliteOutboxTargetProvider.ACTION, SqliteOutboxTargetProvider.TOOL,
        "outbox-session-1", payload, target_ref=object(), approval_receipt=receipt,
    )
    assert result.reason == "atomic_target_execution_unavailable"
    result = stack["boundary"].execute(
        event, SqliteOutboxTargetProvider.ACTION, SqliteOutboxTargetProvider.TOOL,
        "outbox-session-1", payload,
        target_ref=replace(target_ref, resource_id="other-resource"),
        approval_receipt=receipt,
    )
    assert result.reason == "target_ref_mismatch"
    assert stack["channel"]._is_consumed(event) is False
    assert _read_resource(stack["target"])[1] == 1


def test_outbox_delivery_is_ordered_and_idempotently_marked(stack):
    first = _execute(
        stack, _request(stack, {"status": "first"}, jti="test-outbox-token-0015")
    )
    second = _execute(
        stack, _request(stack, {"status": "second"}, jti="test-outbox-token-0016")
    )
    assert first.executed and second.executed
    pending = stack["target"].pending_outbox(limit=1)
    assert len(pending) == 1
    assert pending[0].outbox_id == first.payload["outbox_id"]
    assert stack["target"].mark_outbox_delivered(pending[0].outbox_id) is True
    assert stack["target"].mark_outbox_delivered(pending[0].outbox_id) is True
    assert [message.outbox_id for message in stack["target"].pending_outbox()] == [
        second.payload["outbox_id"]
    ]
    assert stack["target"].mark_outbox_delivered(9999) is False


def test_outbox_limit_and_delivery_identifier_validation(stack):
    for invalid_limit in (0, -1, True, 1001):
        with pytest.raises(ValueError, match="limit"):
            stack["target"].pending_outbox(limit=invalid_limit)
    for invalid_id in (0, -1, True, "1"):
        with pytest.raises(ValueError, match="outbox_id"):
            stack["target"].mark_outbox_delivered(invalid_id)
