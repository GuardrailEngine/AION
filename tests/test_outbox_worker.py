from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from aion.target.outbox_worker import OutboxDeliveryWorker
from aion.target.sqlite_outbox import OutboxMessage, SqliteOutboxTargetProvider


class SqliteIdempotentReceiver:
    """Test destination backed by real SQLite with request-ID deduplication."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = str(database_path)
        connection = sqlite3.connect(self.database_path)
        try:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS received_events ("
                "idempotency_key TEXT PRIMARY KEY, event_json TEXT NOT NULL)"
            )
            connection.commit()
        finally:
            connection.close()

    def publish(self, message: OutboxMessage, *, idempotency_key: str) -> bool:
        if idempotency_key != message.request_id:
            return False
        event_json = json.dumps(
            {
                "outbox_id": message.outbox_id,
                "request_id": message.request_id,
                "event_type": message.event_type,
                "payload": message.payload,
                "created_at": message.created_at,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        connection = sqlite3.connect(self.database_path)
        try:
            connection.execute(
                "INSERT INTO received_events(idempotency_key, event_json) VALUES (?, ?) "
                "ON CONFLICT(idempotency_key) DO NOTHING",
                (idempotency_key, event_json),
            )
            connection.commit()
            return True
        finally:
            connection.close()

    def count(self) -> int:
        connection = sqlite3.connect(self.database_path)
        try:
            return int(connection.execute("SELECT count(*) FROM received_events").fetchone()[0])
        finally:
            connection.close()


class SqliteReceiverWithLostAcknowledgement:
    """Persist the event in SQLite but simulate losing the acknowledgement."""

    def __init__(self, receiver: SqliteIdempotentReceiver) -> None:
        self.receiver = receiver

    def publish(self, message: OutboxMessage, *, idempotency_key: str) -> bool:
        self.receiver.publish(message, idempotency_key=idempotency_key)
        return False


def _provider(tmp_path: Path) -> SqliteOutboxTargetProvider:
    return SqliteOutboxTargetProvider(tmp_path / "target.sqlite")


def _enqueue(provider: SqliteOutboxTargetProvider, request_id: str, event_type: str) -> int:
    payload = {"request_id": request_id, "sequence": int(request_id.rsplit("-", 1)[-1])}
    connection = sqlite3.connect(provider.database_path)
    try:
        connection.execute(
            "INSERT INTO aion_outbox(request_id, event_type, payload_json) VALUES (?, ?, ?)",
            (
                request_id,
                event_type,
                json.dumps(payload, sort_keys=True, separators=(",", ":")),
            ),
        )
        outbox_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
        connection.commit()
        return outbox_id
    finally:
        connection.close()


def test_worker_delivers_pending_events_and_marks_only_after_durable_acceptance(tmp_path):
    target = _provider(tmp_path)
    first_id = _enqueue(target, "request-1", "aion.resource.updated.v1")
    second_id = _enqueue(target, "request-2", "aion.resource.updated.v1")
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")

    result = OutboxDeliveryWorker(target, receiver).run_once(limit=10)

    assert result.attempted == 2
    assert result.delivered == 2
    assert result.blocked_outbox_id is None
    assert result.failure is None
    assert receiver.count() == 2
    assert [message.outbox_id for message in target.pending_outbox()] == []
    assert target.mark_outbox_delivered(first_id) is True
    assert target.mark_outbox_delivered(second_id) is True


def test_publisher_failure_leaves_event_pending_for_later_retry(tmp_path):
    target = _provider(tmp_path)
    outbox_id = _enqueue(target, "request-1", "aion.resource.updated.v1")
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")
    connection = sqlite3.connect(receiver.database_path)
    try:
        connection.execute(
            "CREATE TRIGGER reject_publish BEFORE INSERT ON received_events "
            "BEGIN SELECT RAISE(ABORT, 'receiver_unavailable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    worker = OutboxDeliveryWorker(target, receiver)
    failed = worker.run_once()
    assert failed.attempted == 1
    assert failed.delivered == 0
    assert failed.blocked_outbox_id == outbox_id
    assert failed.failure == "publisher_error:IntegrityError"
    assert [message.outbox_id for message in target.pending_outbox()] == [outbox_id]

    connection = sqlite3.connect(receiver.database_path)
    try:
        connection.execute("DROP TRIGGER reject_publish")
        connection.commit()
    finally:
        connection.close()
    retried = worker.run_once()
    assert retried.delivered == 1
    assert receiver.count() == 1
    assert target.pending_outbox() == ()


def test_missing_ack_keeps_event_pending_and_duplicate_is_tolerated(tmp_path):
    target = _provider(tmp_path)
    outbox_id = _enqueue(target, "request-1", "aion.resource.updated.v1")
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")

    first = OutboxDeliveryWorker(
        target, SqliteReceiverWithLostAcknowledgement(receiver)
    ).run_once()

    assert first.attempted == 1
    assert first.delivered == 0
    assert first.blocked_outbox_id == outbox_id
    assert first.failure == "publisher_acknowledgement_missing"
    assert receiver.count() == 1
    assert [message.outbox_id for message in target.pending_outbox()] == [outbox_id]

    retry = OutboxDeliveryWorker(target, receiver).run_once()
    assert retry.delivered == 1
    assert receiver.count() == 1
    assert target.pending_outbox() == ()


def test_duplicate_publish_after_source_ack_failure_is_tolerated(tmp_path):
    target = _provider(tmp_path)
    outbox_id = _enqueue(target, "request-1", "aion.resource.updated.v1")
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")
    connection = sqlite3.connect(target.database_path)
    try:
        connection.execute(
            "CREATE TRIGGER fail_source_ack BEFORE UPDATE OF delivered_at ON aion_outbox "
            "WHEN NEW.delivered_at IS NOT NULL "
            "BEGIN SELECT RAISE(ABORT, 'source_ack_unavailable'); END"
        )
        connection.commit()
    finally:
        connection.close()

    worker = OutboxDeliveryWorker(target, receiver)
    first = worker.run_once()
    assert first.attempted == 1
    assert first.delivered == 0
    assert first.blocked_outbox_id == outbox_id
    assert first.failure == "outbox_ack_error:IntegrityError"
    assert receiver.count() == 1
    assert [message.outbox_id for message in target.pending_outbox()] == [outbox_id]

    connection = sqlite3.connect(target.database_path)
    try:
        connection.execute("DROP TRIGGER fail_source_ack")
        connection.commit()
    finally:
        connection.close()
    second = worker.run_once()
    assert second.delivered == 1
    assert receiver.count() == 1
    assert target.pending_outbox() == ()


def test_worker_stops_at_first_unacknowledged_event_to_preserve_fifo(tmp_path):
    target = _provider(tmp_path)
    first_id = _enqueue(target, "request-1", "aion.resource.updated.v1")
    second_id = _enqueue(target, "request-2", "aion.resource.updated.v1")
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")
    connection = sqlite3.connect(receiver.database_path)
    try:
        connection.execute(
            "CREATE TRIGGER reject_first BEFORE INSERT ON received_events "
            "WHEN NEW.idempotency_key = 'request-1' "
            "BEGIN SELECT RAISE(ABORT, 'first_event_blocked'); END"
        )
        connection.commit()
    finally:
        connection.close()

    result = OutboxDeliveryWorker(target, receiver).run_once()

    assert result.attempted == 1
    assert result.delivered == 0
    assert result.blocked_outbox_id == first_id
    assert receiver.count() == 0
    assert [message.outbox_id for message in target.pending_outbox()] == [first_id, second_id]


def test_worker_rejects_non_sqlite_target_contract(tmp_path):
    receiver = SqliteIdempotentReceiver(tmp_path / "receiver.sqlite")
    try:
        OutboxDeliveryWorker(object(), receiver)
    except TypeError as error:
        assert "SqliteOutboxTargetProvider" in str(error)
    else:
        raise AssertionError("non-SQLite target unexpectedly accepted")
