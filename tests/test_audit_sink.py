from __future__ import annotations

import hashlib
import json
import sqlite3

import pytest

from aion.audit_chain import AuditChain
from aion.execution.boundary import ExecutionBoundary, ToolRegistry
from aion.execution.channel import ConfirmationChannel
from aion.execution.durable_channel import SqliteConfirmationChannel
from aion.execution.local_test_approval import LocalTestApprovalProvider
from aion.target.sqlite_authority import SqliteTargetProvider
from aion.target.sqlite_outbox import SqliteOutboxTargetProvider


def _canonical_json(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _seed_resource(provider):
    value_json = _canonical_json({"status": "initial"})
    content_hash = hashlib.sha256(value_json.encode("utf-8")).hexdigest()
    connection = sqlite3.connect(provider.database_path)
    try:
        connection.execute(
            "INSERT INTO aion_resources "
            "(resource_id, generation, version, value_json, content_hash) "
            "VALUES ('resource-1', 1, 1, ?, ?)",
            (value_json, content_hash),
        )
        connection.commit()
    finally:
        connection.close()


def _resource_version(provider):
    connection = sqlite3.connect(provider.database_path)
    try:
        row = connection.execute(
            "SELECT version, value_json FROM aion_resources WHERE resource_id = ?",
            ("resource-1",),
        ).fetchone()
        return int(row[0]), json.loads(row[1])
    finally:
        connection.close()


@pytest.fixture
def stack(tmp_path, monkeypatch):
    monkeypatch.setenv("AION_ENV", "test")
    target = SqliteTargetProvider(tmp_path / "target.sqlite")
    _seed_resource(target)
    approvals = LocalTestApprovalProvider(tmp_path / "approval-jti.sqlite")
    channel = SqliteConfirmationChannel(tmp_path / "confirmations.sqlite")
    audit = AuditChain(tmp_path / "audit.sqlite")
    registry = ToolRegistry()
    registry.register(SqliteTargetProvider.TOOL, lambda _payload: None)
    boundary = ExecutionBoundary(
        channel,
        registry,
        target_authority=target,
        approval_provider=approvals,
        audit_sink=audit,
    )
    return {
        "approvals": approvals,
        "audit": audit,
        "boundary": boundary,
        "channel": channel,
        "target": target,
    }


def _request(stack, value):
    target = stack["target"]
    target_ref = target.ref("resource-1")
    snapshot = target.snapshot(target.ACTION, target_ref)
    payload = {"value": value}
    event = stack["channel"].issue(
        target.ACTION,
        target.TOOL,
        "audit-session-1",
        payload=payload,
        target_ref=target_ref.identity,
        target_version=snapshot.version,
        target_hash=snapshot.content_hash,
        expected_generation=snapshot.generation,
    )
    receipt = stack["approvals"].issue_test_approval(event, payload)
    return event, receipt, payload, target_ref


def _execute(stack, request):
    event, receipt, payload, target_ref = request
    return stack["boundary"].execute(
        event,
        stack["target"].ACTION,
        stack["target"].TOOL,
        "audit-session-1",
        payload,
        target_ref=target_ref,
        approval_receipt=receipt,
    )


def test_successful_execution_has_separate_verifiable_attempt_and_result(stack):
    request = _request(stack, {"status": "approved"})
    result = _execute(stack, request)

    assert result.executed is True
    assert result.reason == "ok"
    assert _resource_version(stack["target"]) == (2, {"status": "approved"})
    records = [record.record for record in stack["audit"].records()]
    assert [record["event"] for record in records] == [
        "execution_attempt",
        "execution_result",
    ]
    assert records[0]["attempt_id"] == records[1]["attempt_id"]
    assert records[0]["request_id"] == request[0].request_id
    assert records[1]["executed"] is True
    assert records[1]["status"] == "executed"
    assert records[1]["reason"] == "ok"
    assert "approved" not in json.dumps(records, ensure_ascii=False)
    assert stack["audit"].verify().valid is True
    reopened = AuditChain(stack["audit"].database_path)
    assert reopened.verify().valid is True


def test_refused_attempt_has_durable_attempt_and_refusal_records(stack):
    event = stack["channel"].issue(
        "read_resource", "sqlite_target", "audit-session-1", payload={"id": 1}
    )
    result = stack["boundary"].execute(
        event, "read_resource", "sqlite_target", "audit-session-1", {"id": 1}
    )

    assert result.executed is False
    assert result.reason == "external_approval_unavailable"
    records = [record.record for record in stack["audit"].records()]
    assert [record["event"] for record in records] == [
        "execution_attempt",
        "execution_result",
    ]
    assert records[1]["status"] == "refused"
    assert records[1]["reason"] == "external_approval_unavailable"
    assert stack["audit"].verify().valid is True


def test_audit_failure_before_execution_fails_closed(stack):
    request = _request(stack, {"status": "must-not-apply"})
    connection = sqlite3.connect(stack["audit"].database_path)
    try:
        connection.execute(
            "CREATE TRIGGER fail_audit_append BEFORE INSERT ON aion_audit_chain_records "
            "BEGIN SELECT RAISE(ABORT, 'audit_unavailable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    result = _execute(stack, request)

    assert result.executed is False
    assert result.reason == "audit_sink_unavailable"
    assert _resource_version(stack["target"])[0] == 1
    assert stack["audit"].verify().valid is True
    assert stack["audit"].verify().checked_records == 0


def test_failed_outcome_append_keeps_durable_attempt_and_reports_uncertainty(stack):
    request = _request(stack, {"status": "committed"})
    connection = sqlite3.connect(stack["audit"].database_path)
    try:
        connection.execute(
            "CREATE TRIGGER fail_result_append BEFORE INSERT ON aion_audit_chain_records "
            "WHEN NEW.record_json LIKE '%\"event\":\"execution_result\"%' "
            "BEGIN SELECT RAISE(ABORT, 'result_audit_unavailable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    result = _execute(stack, request)

    assert result.executed is True
    assert result.reason == "audit_result_persistence_failed"
    assert _resource_version(stack["target"]) == (2, {"status": "committed"})
    records = [record.record for record in stack["audit"].records()]
    assert [record["event"] for record in records] == ["execution_attempt"]
    assert stack["audit"].verify().valid is True


def test_execution_audit_tampering_is_detected_after_reopen(stack):
    event = stack["channel"].issue(
        "read_resource", "sqlite_target", "audit-session-1", payload={"id": 1}
    )
    result = stack["boundary"].execute(
        event, "read_resource", "sqlite_target", "audit-session-1", {"id": 1}
    )
    assert result.executed is False
    assert stack["audit"].verify().valid is True

    connection = sqlite3.connect(stack["audit"].database_path)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_json = ? WHERE record_index = 1",
            ('{"event":"rewritten"}',),
        )
        connection.commit()
    finally:
        connection.close()

    reopened = AuditChain(stack["audit"].database_path)
    verification = reopened.verify()
    assert verification.valid is False
    assert verification.reason == "record_hash_mismatch"


def test_execution_boundary_requires_a_real_audit_chain():
    with pytest.raises(TypeError, match="audit_sink must be a real file-backed AuditChain"):
        ExecutionBoundary(ConfirmationChannel(), ToolRegistry(), audit_sink=object())


@pytest.mark.parametrize(
    "target_provider",
    [SqliteTargetProvider, SqliteOutboxTargetProvider],
)
def test_execution_boundary_rejects_audit_chain_sharing_target_database(
    tmp_path, monkeypatch, target_provider
):
    monkeypatch.setenv("AION_ENV", "test")
    target = target_provider(tmp_path / "shared.sqlite")
    audit = AuditChain(target.database_path)

    assert audit.database_identity == target.database_identity
    with pytest.raises(
        ValueError,
        match="audit_sink must use a separate SQLite database from the target",
    ):
        ExecutionBoundary(
            ConfirmationChannel(),
            ToolRegistry(),
            target_authority=target,
            audit_sink=audit,
        )


def test_execution_boundary_rejects_audit_database_hard_link_to_target(tmp_path, monkeypatch):
    monkeypatch.setenv("AION_ENV", "test")
    target_path = tmp_path / "target.sqlite"
    audit_path = tmp_path / "audit-hard-link.sqlite"
    target = SqliteOutboxTargetProvider(target_path)
    audit_path.hardlink_to(target_path)
    audit = AuditChain(audit_path)

    assert audit.database_path != target.database_path
    assert audit.database_identity == target.database_identity
    with pytest.raises(
        ValueError,
        match="audit_sink must use a separate SQLite database from the target",
    ):
        ExecutionBoundary(
            ConfirmationChannel(),
            ToolRegistry(),
            target_authority=target,
            audit_sink=audit,
        )


def test_malformed_attempt_is_refused_and_audited_without_payload_storage(stack):
    result = stack["boundary"].execute(
        None, 42, "sqlite_target", None, object()
    )

    assert result.executed is False
    assert result.reason == "unissued_confirmation"
    records = [record.record for record in stack["audit"].records()]
    assert [record["event"] for record in records] == [
        "execution_attempt",
        "execution_result",
    ]
    assert records[0]["action"] is None
    assert records[0]["request_id"] is None
    assert records[0]["session_id_hash"] is None
    assert records[0]["payload_hash"] is None
    assert stack["audit"].verify().valid is True


def test_sqlite_execution_refuses_in_memory_confirmation_channel(stack):
    target = stack["target"]
    target_ref = target.ref("resource-1")
    snapshot = target.snapshot(target.ACTION, target_ref)
    payload = {"value": {"status": "must-not-apply"}}
    channel = ConfirmationChannel()
    event = channel.issue(
        target.ACTION,
        target.TOOL,
        "audit-session-1",
        payload=payload,
        target_ref=target_ref.identity,
        target_version=snapshot.version,
        target_hash=snapshot.content_hash,
        expected_generation=snapshot.generation,
    )
    boundary = ExecutionBoundary(
        channel,
        stack["boundary"].registry,
        target_authority=target,
        approval_provider=stack["approvals"],
        audit_sink=stack["audit"],
    )

    result = boundary.execute(
        event,
        target.ACTION,
        target.TOOL,
        "audit-session-1",
        payload,
        target_ref=target_ref,
    )

    assert result.executed is False
    assert result.reason == "durable_confirmation_required"
    assert _resource_version(target)[0] == 1
    assert stack["audit"].verify().valid is True
