from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from aion.execution.durable_channel import SqliteConfirmationChannel


def _issue(channel: SqliteConfirmationChannel):
    payload = {"path": "approved.txt", "operation": "delete"}
    event = channel.issue("delete_file", "filesystem", "session-1", payload=payload)
    return event, payload


def test_confirmation_is_recovered_and_consumed_by_a_new_process(tmp_path):
    database = tmp_path / "confirmations.sqlite"
    channel = SqliteConfirmationChannel(database)
    event, payload = _issue(channel)
    request_id = event.request_id

    child_script = """
import json, sys
from aion.execution.durable_channel import SqliteConfirmationChannel
channel = SqliteConfirmationChannel(sys.argv[1])
event = channel.get_event(sys.argv[2])
if event is None:
    raise SystemExit('event_missing_after_restart')
valid, reason = channel.verify_and_consume(
    event, 'delete_file', 'filesystem', 'session-1',
    payload={'path': 'approved.txt', 'operation': 'delete'},
    request_id=sys.argv[2],
)
print(json.dumps({'valid': valid, 'reason': reason, 'integrity': channel.verify_audit_integrity()}))
"""
    completed = subprocess.run(
        [sys.executable, "-c", child_script, str(database), request_id],
        check=True,
        capture_output=True,
        text=True,
        cwd=Path(__file__).parent.parent,
    )

    assert json.loads(completed.stdout) == {
        "valid": True,
        "reason": "ok",
        "integrity": [True, None],
    }
    assert channel._is_consumed(event) is True
    restored = channel.get_event(request_id)
    assert restored is not None and restored.used is True
    assert channel.verify(restored, "delete_file", "filesystem", "session-1", payload) == (
        False,
        "already_used",
    )


def test_consumed_confirmation_cannot_be_replayed_after_reopen(tmp_path):
    database = tmp_path / "confirmation.sqlite"
    original = SqliteConfirmationChannel(database)
    event, payload = _issue(original)
    assert original.verify_and_consume(
        event, "delete_file", "filesystem", "session-1", payload
    ) == (True, "ok")

    reopened = SqliteConfirmationChannel(database)
    recovered = reopened.get_event(event.request_id)
    assert recovered is not None
    assert reopened.verify_and_consume(
        recovered, "delete_file", "filesystem", "session-1", payload
    ) == (False, "already_used")
    assert reopened.verify_audit_integrity() == (True, None)


def test_forged_or_mutated_event_is_not_owned_by_durable_channel(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite")
    event, payload = _issue(channel)

    forged = replace(event, action="run_shell")
    assert channel._owns_event(forged) is False
    assert channel.verify_and_consume(
        forged, "run_shell", "filesystem", "session-1", payload
    ) == (False, "unissued_confirmation")
    assert channel._is_consumed(event) is False


def test_competing_channel_instances_have_exactly_one_consumer(tmp_path):
    database = tmp_path / "confirmation.sqlite"
    issuing_channel = SqliteConfirmationChannel(database)
    event, payload = _issue(issuing_channel)
    consumers = [SqliteConfirmationChannel(database) for _ in range(8)]

    def consume(channel):
        return channel.verify_and_consume(
            event, "delete_file", "filesystem", "session-1", payload
        )

    with ThreadPoolExecutor(max_workers=len(consumers)) as pool:
        outcomes = list(pool.map(consume, consumers))

    assert outcomes.count((True, "ok")) == 1
    assert sum(reason == "already_used" for _, reason in outcomes) == len(consumers) - 1
    assert issuing_channel.verify_audit_integrity() == (True, None)
    assert [record["event"] for record in issuing_channel.audit_log()].count("consumed") == 1


def test_expiry_is_enforced_after_persistence(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite", ttl_seconds=1)
    event, payload = _issue(channel)
    time.sleep(1.05)

    reopened = SqliteConfirmationChannel(channel.database_path, ttl_seconds=1)
    recovered = reopened.get_event(event.request_id)
    assert recovered is not None
    assert reopened.verify_and_consume(
        recovered, "delete_file", "filesystem", "session-1", payload
    ) == (False, "expired")
    assert reopened._is_consumed(recovered) is False


def test_confirmation_audit_tampering_is_detected_and_database_is_private(tmp_path):
    database = tmp_path / "confirmation.sqlite"
    channel = SqliteConfirmationChannel(database)
    event, payload = _issue(channel)
    assert channel.verify(event, "delete_file", "filesystem", "session-1", payload) == (
        True,
        "ok",
    )
    assert channel.verify_audit_integrity() == (True, None)
    assert os.stat(database).st_mode & 0o777 == 0o600

    connection = sqlite3.connect(database)
    try:
        connection.execute("DROP TRIGGER aion_confirmation_audit_no_update")
        connection.execute(
            "UPDATE aion_confirmation_audit_records SET record_json = ? WHERE record_index = 1",
            ('{"event":"rewritten"}',),
        )
        connection.commit()
    finally:
        connection.close()

    assert channel.verify_audit_integrity() == (False, 0)


def test_issue_validation_and_missing_event_lookup_fail_closed(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite")
    event, payload = _issue(channel)

    assert channel.get_event("missing-request") is None
    assert channel.get_event(None) is None
    assert channel._owns_event(replace(event, issued_at="not-a-datetime")) is False
    with pytest.raises(ValueError, match="payload_hash must be a non-empty string"):
        channel.issue("read", "tool", "session", payload, payload_hash=123)
    with pytest.raises(ValueError, match="payload_hash does not match payload"):
        channel.issue("read", "tool", "session", payload, payload_hash="wrong")
    with pytest.raises(ValueError, match="must be bound together"):
        channel.issue("read", "tool", "session", payload, target_ref="unpaired")
    with pytest.raises(ValueError, match="expected_generation must be positive"):
        channel.issue("read", "tool", "session", payload, expected_generation=1)

    assert channel.verify_and_consume(
        event,
        "delete_file",
        "filesystem",
        "session-1",
        payload={"path": "other.txt", "operation": "delete"},
        payload_hash="not-the-payload-hash",
    ) == (False, "payload_mismatch")
    assert channel.verify_and_consume(
        event, "delete_file", "filesystem", "session-1", payload=object()
    ) == (False, "payload_mismatch")
    assert channel._is_consumed(event) is False


def test_confirmation_database_replacement_is_rejected(tmp_path):
    database = tmp_path / "confirmation.sqlite"
    channel = SqliteConfirmationChannel(database)
    event, _ = _issue(channel)
    replacement = tmp_path / "replacement.sqlite"
    connection = sqlite3.connect(replacement)
    connection.close()
    os.replace(replacement, database)

    assert channel._owns_event(event) is False
    assert channel._is_consumed(event) is True


def test_confirmation_audit_state_tampering_is_detected_and_blocks_new_events(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite")
    first, _ = _issue(channel)
    connection = sqlite3.connect(channel.database_path)
    try:
        connection.execute(
            "UPDATE aion_confirmation_audit_state SET head_index = 0, head_hash = ? "
            "WHERE singleton = 1",
            ("0" * 64,),
        )
        connection.commit()
    finally:
        connection.close()

    assert channel.verify_audit_integrity() == (False, 1)
    with pytest.raises(RuntimeError, match="confirmation_audit_state_missing"):
        connection = sqlite3.connect(channel.database_path)
        try:
            connection.execute(
                "DELETE FROM aion_confirmation_audit_state WHERE singleton = 1"
            )
            connection.commit()
        finally:
            connection.close()
        channel.issue("read", "tool", "session", payload={"id": 2})
    assert channel.get_event(first.request_id) is not None


def test_confirmation_audit_append_failure_rolls_back_issue_and_consumption(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite")
    event, payload = _issue(channel)
    connection = sqlite3.connect(channel.database_path)
    try:
        connection.execute(
            "CREATE TRIGGER reject_confirmation_audit BEFORE INSERT "
            "ON aion_confirmation_audit_records "
            "BEGIN SELECT RAISE(ABORT, 'confirmation_audit_unavailable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(sqlite3.IntegrityError, match="confirmation_audit_unavailable"):
        channel.issue("read", "tool", "session", payload={"id": 2})
    assert channel.verify_and_consume(
        event, "delete_file", "filesystem", "session-1", payload
    ) == (False, "durable_store_unavailable")
    assert channel._is_consumed(event) is False
    assert channel.get_event(event.request_id) is not None


@pytest.mark.parametrize("corruption", ["record", "head"])
def test_confirmation_audit_corruption_fails_closed_before_appending(
    tmp_path, corruption
):
    channel = SqliteConfirmationChannel(tmp_path / f"confirmation-{corruption}.sqlite")
    event, payload = _issue(channel)
    connection = sqlite3.connect(channel.database_path)
    try:
        if corruption == "record":
            connection.execute("DROP TRIGGER aion_confirmation_audit_no_update")
            connection.execute(
                "UPDATE aion_confirmation_audit_records SET record_json = ? "
                "WHERE record_index = 1",
                ('{"event":"rewritten"}',),
            )
        else:
            connection.execute(
                "UPDATE aion_confirmation_audit_state SET head_hash = ? "
                "WHERE singleton = 1",
                ("f" * 64,),
            )
        connection.commit()
    finally:
        connection.close()

    assert channel.verify_audit_integrity()[0] is False
    with pytest.raises(sqlite3.DatabaseError, match="confirmation_audit_integrity_failure"):
        channel.issue("read", "tool", "session", payload={"id": 2})

    assert channel.verify_and_consume(
        event, "delete_file", "filesystem", "session-1", payload
    ) == (False, "durable_store_unavailable")
    assert channel._is_consumed(event) is False
    assert channel.get_event(event.request_id) is not None

    connection = sqlite3.connect(channel.database_path)
    try:
        assert connection.execute(
            "SELECT count(*) FROM aion_confirmation_events"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT count(*) FROM aion_confirmation_audit_records"
        ).fetchone()[0] == 1
    finally:
        connection.close()


def test_missing_confirmation_event_table_fails_closed(tmp_path):
    channel = SqliteConfirmationChannel(tmp_path / "confirmation.sqlite")
    event, payload = _issue(channel)
    connection = sqlite3.connect(channel.database_path)
    try:
        connection.execute("DROP TABLE aion_confirmation_events")
        connection.commit()
    finally:
        connection.close()

    assert channel._owns_event(event) is False
    assert channel._is_consumed(event) is True
    assert channel.verify(
        event, "delete_file", "filesystem", "session-1", payload
    ) == (False, "durable_store_unavailable")
