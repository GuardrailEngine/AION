"""Demonstrate at-least-once SQLite outbox delivery with receiver deduplication.

The source contains one synthetic pending event. The receiver commits it, then
simulates a lost acknowledgement. A retry reaches the same SQLite receiver,
which deduplicates by request_id, leaving one received row.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def run() -> list[str]:
    from aion.target.outbox_worker import OutboxDeliveryWorker
    from aion.target.sqlite_outbox import OutboxMessage, SqliteOutboxTargetProvider

    class SQLiteDeduplicatingReceiver:
        def __init__(self, database_path: Path) -> None:
            self.database_path = str(database_path)
            with closing(sqlite3.connect(self.database_path)) as connection:
                connection.execute(
                    "CREATE TABLE received_events ("
                    "request_id TEXT PRIMARY KEY, event_json TEXT NOT NULL)"
                )
                connection.commit()

        def publish(self, message: OutboxMessage, *, idempotency_key: str) -> bool:
            if idempotency_key != message.request_id:
                return False
            event_json = json.dumps(
                {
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
            with closing(sqlite3.connect(self.database_path)) as connection:
                connection.execute(
                    "INSERT INTO received_events(request_id, event_json) "
                    "VALUES (?, ?) ON CONFLICT(request_id) DO NOTHING",
                    (idempotency_key, event_json),
                )
                connection.commit()
            return True

        def count(self) -> int:
            with closing(sqlite3.connect(self.database_path)) as connection:
                return int(
                    connection.execute(
                        "SELECT count(*) FROM received_events"
                    ).fetchone()[0]
                )

    class LoseFirstAcknowledgement:
        def __init__(self, receiver: SQLiteDeduplicatingReceiver) -> None:
            self.receiver = receiver
            self.calls = 0

        def publish(self, message: OutboxMessage, *, idempotency_key: str) -> bool:
            self.calls += 1
            accepted = self.receiver.publish(
                message, idempotency_key=idempotency_key
            )
            if self.calls == 1:
                return False
            return accepted

    with tempfile.TemporaryDirectory(prefix="aion-outbox-proof-") as directory:
        root = Path(directory)
        source = SqliteOutboxTargetProvider(root / "source.sqlite")
        receiver = SQLiteDeduplicatingReceiver(root / "receiver.sqlite")
        request_id = "synthetic-request-001"
        payload = {"resource_id": "demo-resource", "version": 2}
        with closing(sqlite3.connect(source.database_path)) as connection:
            connection.execute(
                "INSERT INTO aion_outbox(request_id, event_type, payload_json) "
                "VALUES (?, ?, ?)",
                (
                    request_id,
                    SqliteOutboxTargetProvider.OUTBOX_EVENT_TYPE,
                    json.dumps(
                        payload,
                        sort_keys=True,
                        separators=(",", ":"),
                        ensure_ascii=False,
                        allow_nan=False,
                    ),
                ),
            )
            connection.commit()

        flaky_publisher = LoseFirstAcknowledgement(receiver)
        worker = OutboxDeliveryWorker(source, flaky_publisher)
        first = worker.run_once(limit=10)
        if (
            first.attempted != 1
            or first.delivered != 0
            or first.failure != "publisher_acknowledgement_missing"
            or len(source.pending_outbox()) != 1
            or receiver.count() != 1
        ):
            raise AssertionError(
                "lost-ack attempt did not leave one pending source event and one receiver row"
            )

        retry = worker.run_once(limit=10)
        if (
            retry.attempted != 1
            or retry.delivered != 1
            or retry.failure is not None
            or source.pending_outbox()
            or receiver.count() != 1
            or flaky_publisher.calls != 2
        ):
            raise AssertionError(
                "retry did not acknowledge the source while deduplicating the receiver row"
            )

    return [
        "Observed: first receiver commit had a simulated lost acknowledgement; the source event stayed pending.",
        "Observed: retry sent the same request_id; the receiver still has exactly one row and the source event is delivered.",
        "Scope: synthetic data and temporary real SQLite databases; this is not end-to-end signed approval or a live broker.",
    ]


def main() -> int:
    try:
        lines = run()
    except Exception as exc:  # noqa: BLE001 - report unexpected example failures honestly
        print("I did not run it", file=sys.stderr)
        print(f"Unexpected failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        print(
            "What is still NOT production-ready: no live broker adapter, managed worker, or destination service is exercised.",
            file=sys.stderr,
        )
        return 1

    print("I ran it")
    for line in lines:
        print(line)
    print(
        "What is still NOT production-ready: no live broker adapter, managed worker, or destination service is exercised."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
