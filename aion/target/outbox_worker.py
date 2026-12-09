"""At-least-once delivery for the file-backed SQLite transactional outbox.

The worker deliberately knows no broker implementation. A publisher returns
True only after its destination durably accepts the message; normal delivery
is at-least-once, so the destination must deduplicate ``request_id`` values.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from aion.target.sqlite_outbox import OutboxMessage, SqliteOutboxTargetProvider


class OutboxPublisher(Protocol):
    """Destination adapter whose True response means durable acceptance."""

    def publish(self, message: OutboxMessage, *, idempotency_key: str) -> bool:
        """Durably accept a message or return False when no acknowledgement exists."""


@dataclass(frozen=True)
class OutboxDeliveryResult:
    attempted: int
    delivered: int
    blocked_outbox_id: int | None = None
    failure: str | None = None


class OutboxDeliveryWorker:
    """Deliver pending messages in order and leave failures eligible for retry.

    ``run_once`` is intended to be called repeatedly by an explicitly managed
    process. It stops at the first failure to preserve FIFO attempt order. A
    crash after publisher acceptance but before the SQLite acknowledgement will
    resend the same request ID on the next run.
    """

    def __init__(
        self,
        target: SqliteOutboxTargetProvider,
        publisher: OutboxPublisher,
    ) -> None:
        if type(target) is not SqliteOutboxTargetProvider:
            raise TypeError("target must be a SqliteOutboxTargetProvider")
        if not callable(getattr(publisher, "publish", None)):
            raise TypeError("publisher must implement publish(message, idempotency_key=)")
        self.target = target
        self.publisher = publisher

    def run_once(self, *, limit: int = 100) -> OutboxDeliveryResult:
        pending = self.target.pending_outbox(limit=limit)
        attempted = 0
        delivered = 0
        for message in pending:
            attempted += 1
            try:
                acknowledged = self.publisher.publish(
                    message, idempotency_key=message.request_id
                )
            except Exception as exc:  # noqa: BLE001 - preserve pending row for retry
                return OutboxDeliveryResult(
                    attempted,
                    delivered,
                    message.outbox_id,
                    f"publisher_error:{type(exc).__name__}",
                )
            if acknowledged is not True:
                return OutboxDeliveryResult(
                    attempted,
                    delivered,
                    message.outbox_id,
                    "publisher_acknowledgement_missing",
                )
            try:
                marked = self.target.mark_outbox_delivered(message.outbox_id)
            except Exception as exc:  # noqa: BLE001 - publish may already be durable
                return OutboxDeliveryResult(
                    attempted,
                    delivered,
                    message.outbox_id,
                    f"outbox_ack_error:{type(exc).__name__}",
                )
            if not marked:
                return OutboxDeliveryResult(
                    attempted,
                    delivered,
                    message.outbox_id,
                    "outbox_record_missing",
                )
            delivered += 1
        return OutboxDeliveryResult(attempted, delivered)
