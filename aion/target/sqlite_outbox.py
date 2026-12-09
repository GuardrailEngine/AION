"""Production-signature SQLite target path with a transactional outbox.

This narrow provider supports one compare-and-update operation on a pre-existing
resource row. The signed jti consumption, target mutation, execution idempotency
record, and outbox event commit or roll back in the same target database.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from aion.approval_authority import (
    ApprovalAuthority,
    ApprovalAuthorityError,
    SignedApprovalReceipt,
)
from aion.execution.channel import ConfirmationEvent, hash_payload


@dataclass(frozen=True)
class SqliteOutboxTargetRef:
    """Database/resource identity without exposing a filesystem path."""

    database_id: str
    resource_id: str
    file_device: int
    file_inode: int

    @property
    def identity(self) -> str:
        return (
            f"sqlite:{self.database_id}:{self.file_device}:"
            f"{self.file_inode}:{self.resource_id}"
        )


@dataclass(frozen=True)
class SqliteOutboxSnapshot:
    target_ref: SqliteOutboxTargetRef
    version: str
    content_hash: str
    generation: int
    value_json: str


@dataclass(frozen=True)
class OutboxExecutionResult:
    executed: bool
    reason: str
    payload: dict[str, Any] | None = None
    replayed: bool = False


@dataclass(frozen=True)
class OutboxMessage:
    outbox_id: int
    request_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: str
    delivered_at: str | None


class SqliteOutboxTargetProvider:
    """Apply a signed, target-bound update and enqueue its event atomically.

    The provider does not contact a broker or dispatch a tool. Consumers should
    treat delivery as at-least-once: a crash after external publish but before
    ``mark_outbox_delivered`` can cause a duplicate delivery.
    """

    ACTION = "update_resource"
    TOOL = "sqlite_target"
    OUTBOX_EVENT_TYPE = "aion.resource.updated.v1"

    def __init__(self, database_path: str | os.PathLike[str]) -> None:
        raw_path = os.fspath(database_path)
        if raw_path == ":memory:":
            raise ValueError("SqliteOutboxTargetProvider requires a file-backed database")
        if not os.path.isdir("/proc/self/fd"):
            raise RuntimeError("safe SQLite descriptor binding requires /proc/self/fd")
        requested_path = Path(raw_path).expanduser()
        requested_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_path = str(requested_path.resolve(strict=False))
        descriptor = self._open_database_file(self.database_path, create=True)
        try:
            os.fchmod(descriptor, 0o600)
            file_stat = os.fstat(descriptor)
            self.database_identity = file_stat.st_dev, file_stat.st_ino
        finally:
            os.close(descriptor)
        self.database_id = ""
        self._initialize()

    @staticmethod
    def _open_database_file(path: str, *, create: bool = False) -> int:
        flags = os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        if create:
            try:
                return os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
        return os.open(path, flags)

    @staticmethod
    def _canonical_json(value: Any) -> str:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    @staticmethod
    def _hash_json_text(value_json: str) -> str:
        return hashlib.sha256(value_json.encode("utf-8")).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        try:
            descriptor = self._open_database_file(self.database_path)
        except OSError as exc:
            raise RuntimeError("target_database_identity_changed") from exc
        connection: sqlite3.Connection | None = None
        try:
            file_stat = os.fstat(descriptor)
            if (file_stat.st_dev, file_stat.st_ino) != self.database_identity:
                raise RuntimeError("target_database_identity_changed")
            os.fchmod(descriptor, 0o600)
            connection = sqlite3.connect(
                f"file:/proc/self/fd/{descriptor}?mode=rw",
                timeout=10,
                isolation_level=None,
                uri=True,
            )
            current_stat = os.stat(self.database_path)
            if (current_stat.st_dev, current_stat.st_ino) != self.database_identity:
                raise RuntimeError("target_database_identity_changed")
            main_path = next(
                (
                    row[2]
                    for row in connection.execute("PRAGMA database_list")
                    if row[1] == "main"
                ),
                None,
            )
            if main_path is None or os.path.realpath(main_path) != self.database_path:
                raise RuntimeError("target_database_identity_changed")
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA foreign_keys = ON")
            return connection
        except Exception:
            if connection is not None:
                connection.close()
            raise
        finally:
            os.close(descriptor)

    def _initialize(self) -> None:
        connection = self._connect()
        try:
            connection.executescript(
                """CREATE TABLE IF NOT EXISTS aion_meta (
                       key TEXT PRIMARY KEY,
                       value TEXT NOT NULL
                   );
                   CREATE TABLE IF NOT EXISTS aion_resources (
                       resource_id TEXT PRIMARY KEY CHECK (length(resource_id) > 0),
                       generation INTEGER NOT NULL CHECK (generation > 0),
                       version INTEGER NOT NULL CHECK (version > 0),
                       value_json TEXT NOT NULL,
                       content_hash TEXT NOT NULL
                   );
                   CREATE TABLE IF NOT EXISTS aion_resource_generations (
                       resource_id TEXT PRIMARY KEY,
                       last_generation INTEGER NOT NULL CHECK (last_generation > 0)
                   );
                   CREATE TABLE IF NOT EXISTS aion_signed_approval_consumptions (
                       jti TEXT PRIMARY KEY,
                       request_id TEXT NOT NULL UNIQUE
                   );
                   CREATE TABLE IF NOT EXISTS aion_signed_approval_executions (
                       request_id TEXT PRIMARY KEY,
                       request_hash TEXT NOT NULL,
                       jti TEXT NOT NULL UNIQUE,
                       result_json TEXT NOT NULL
                   );
                   CREATE TABLE IF NOT EXISTS aion_outbox (
                       outbox_id INTEGER PRIMARY KEY AUTOINCREMENT,
                       request_id TEXT NOT NULL UNIQUE,
                       event_type TEXT NOT NULL,
                       payload_json TEXT NOT NULL,
                       created_at TEXT NOT NULL DEFAULT
                           (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                       delivered_at TEXT
                   );
                   CREATE TRIGGER IF NOT EXISTS aion_generation_must_increase
                   BEFORE INSERT ON aion_resources
                   WHEN EXISTS (
                       SELECT 1 FROM aion_resource_generations
                       WHERE resource_id = NEW.resource_id
                         AND NEW.generation <= last_generation
                   )
                   BEGIN
                       SELECT RAISE(ABORT, 'generation_must_increase');
                   END;
                   CREATE TRIGGER IF NOT EXISTS aion_generation_record_insert
                   AFTER INSERT ON aion_resources
                   BEGIN
                       INSERT INTO aion_resource_generations(resource_id, last_generation)
                       VALUES (NEW.resource_id, NEW.generation)
                       ON CONFLICT(resource_id) DO UPDATE
                       SET last_generation = excluded.last_generation;
                   END;
                   CREATE TRIGGER IF NOT EXISTS aion_generation_immutable
                   BEFORE UPDATE OF generation ON aion_resources
                   WHEN NEW.generation != OLD.generation
                   BEGIN
                       SELECT RAISE(ABORT, 'generation_is_immutable');
                   END;
                   CREATE TRIGGER IF NOT EXISTS aion_version_monotonic
                   BEFORE UPDATE OF version ON aion_resources
                   WHEN NEW.version != OLD.version + 1
                   BEGIN
                       SELECT RAISE(ABORT, 'version_must_increment_by_one');
                   END;"""
            )
            connection.execute("BEGIN IMMEDIATE")
            for resource in connection.execute(
                "SELECT resource_id, generation FROM aion_resources"
            ).fetchall():
                connection.execute(
                    "INSERT INTO aion_resource_generations "
                    "(resource_id, last_generation) VALUES (?, ?) "
                    "ON CONFLICT(resource_id) DO UPDATE SET last_generation = "
                    "MAX(last_generation, excluded.last_generation)",
                    (resource["resource_id"], resource["generation"]),
                )
            row = connection.execute(
                "SELECT value FROM aion_meta WHERE key = 'database_id'"
            ).fetchone()
            if row is None:
                self.database_id = str(uuid4())
                connection.execute(
                    "INSERT INTO aion_meta(key, value) VALUES ('database_id', ?)",
                    (self.database_id,),
                )
            else:
                self.database_id = str(row[0])
            connection.execute("COMMIT")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def ref(self, resource_id: str) -> SqliteOutboxTargetRef:
        if not isinstance(resource_id, str) or not resource_id.strip():
            raise ValueError("resource_id must be a non-empty string")
        return SqliteOutboxTargetRef(
            self.database_id,
            resource_id,
            self.database_identity[0],
            self.database_identity[1],
        )

    def identity(self, target_ref: SqliteOutboxTargetRef) -> str | None:
        if type(target_ref) is not SqliteOutboxTargetRef:
            return None
        if target_ref.database_id != self.database_id:
            return None
        if (
            not isinstance(target_ref.file_device, int)
            or isinstance(target_ref.file_device, bool)
            or not isinstance(target_ref.file_inode, int)
            or isinstance(target_ref.file_inode, bool)
            or (target_ref.file_device, target_ref.file_inode) != self.database_identity
            or not isinstance(target_ref.resource_id, str)
            or not target_ref.resource_id.strip()
        ):
            return None
        return target_ref.identity

    def snapshot(
        self, action: str, target_ref: SqliteOutboxTargetRef
    ) -> SqliteOutboxSnapshot:
        if action != self.ACTION or self.identity(target_ref) is None:
            raise ValueError("atomic_target_execution_unavailable")
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT generation, version, value_json, content_hash "
                "FROM aion_resources WHERE resource_id = ?",
                (target_ref.resource_id,),
            ).fetchone()
            if row is None:
                raise FileNotFoundError("target_not_found")
            if self._hash_json_text(row["value_json"]) != row["content_hash"]:
                raise ValueError("target_integrity_error")
            return SqliteOutboxSnapshot(
                target_ref=target_ref,
                version=str(row["version"]),
                content_hash=row["content_hash"],
                generation=int(row["generation"]),
                value_json=row["value_json"],
            )
        finally:
            connection.close()

    @staticmethod
    def _request_hash(
        event: ConfirmationEvent,
        receipt: SignedApprovalReceipt,
        payload_digest: str,
    ) -> str:
        claims = {
            **receipt.signed_claims(),
            "request_id": event.request_id,
            "payload_hash": payload_digest,
        }
        encoded = json.dumps(
            claims,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _database_epoch(connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT CAST(strftime('%s', 'now') AS INTEGER)"
        ).fetchone()
        if row is None or not isinstance(row[0], int):
            raise RuntimeError("sqlite_clock_unavailable")
        return int(row[0])

    def validate_approval(
        self,
        authority: ApprovalAuthority,
        receipt: SignedApprovalReceipt,
        event: ConfirmationEvent,
        payload: Any,
    ) -> None:
        """Preflight a receipt without consuming it; the write path rechecks it."""
        if type(authority) is not ApprovalAuthority:
            raise ApprovalAuthorityError("external_approval_unavailable")
        connection = self._connect()
        try:
            authority.verify(
                receipt,
                event,
                payload,
                now_epoch=self._database_epoch(connection),
            )
        finally:
            connection.close()

    def apply_approved_update(
        self,
        authority: ApprovalAuthority,
        receipt: SignedApprovalReceipt,
        event: ConfirmationEvent,
        payload: Any,
        target_ref: SqliteOutboxTargetRef,
    ) -> OutboxExecutionResult:
        """Verify and apply one signed update with its outbox record atomically."""
        if type(authority) is not ApprovalAuthority:
            return OutboxExecutionResult(False, "external_approval_unavailable")
        if type(receipt) is not SignedApprovalReceipt:
            return OutboxExecutionResult(False, "approval_receipt_invalid")
        if not isinstance(event, ConfirmationEvent):
            return OutboxExecutionResult(False, "unissued_confirmation")
        if self.identity(target_ref) is None:
            return OutboxExecutionResult(False, "target_ref_mismatch")
        if type(payload) is not dict or set(payload) != {"value"}:
            return OutboxExecutionResult(False, "atomic_target_execution_unavailable")
        if (
            event.action != self.ACTION
            or event.tool != self.TOOL
            or event.target_ref != target_ref.identity
            or not isinstance(event.expected_generation, int)
            or isinstance(event.expected_generation, bool)
            or event.expected_generation <= 0
            or not isinstance(event.target_version, str)
            or not event.target_version.strip()
            or not isinstance(event.target_hash, str)
            or not event.target_hash.strip()
        ):
            return OutboxExecutionResult(False, "target_binding_incomplete")
        try:
            expected_version = int(event.target_version)
            if expected_version <= 0 or str(expected_version) != event.target_version:
                return OutboxExecutionResult(False, "target_binding_incomplete")
            value_json = self._canonical_json(payload["value"])
            new_hash = self._hash_json_text(value_json)
            payload_digest = hash_payload(payload)
            request_hash = self._request_hash(event, receipt, payload_digest)
        except (TypeError, ValueError, UnicodeError):
            return OutboxExecutionResult(False, "payload_invalid")

        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            database_now = self._database_epoch(connection)
            previous = connection.execute(
                "SELECT request_hash, jti, result_json "
                "FROM aion_signed_approval_executions WHERE request_id = ?",
                (event.request_id,),
            ).fetchone()
            try:
                authority.verify(
                    receipt,
                    event,
                    payload,
                    now_epoch=database_now,
                    allow_expired=previous is not None,
                )
            except ApprovalAuthorityError as exc:
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, exc.reason)

            if previous is not None:
                if (
                    previous["request_hash"] != request_hash
                    or previous["jti"] != receipt.jti
                ):
                    connection.execute("ROLLBACK")
                    return OutboxExecutionResult(False, "request_id_conflict")
                outbox = connection.execute(
                    "SELECT 1 FROM aion_outbox WHERE request_id = ?",
                    (event.request_id,),
                ).fetchone()
                if outbox is None:
                    connection.execute("ROLLBACK")
                    return OutboxExecutionResult(False, "outbox_record_missing")
                connection.execute("COMMIT")
                return OutboxExecutionResult(
                    True,
                    "ok",
                    json.loads(previous["result_json"]),
                    replayed=True,
                )

            consumed = connection.execute(
                "SELECT request_id FROM aion_signed_approval_consumptions WHERE jti = ?",
                (receipt.jti,),
            ).fetchone()
            if consumed is not None:
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, "approval_replayed")

            row = connection.execute(
                "SELECT generation, version, value_json, content_hash "
                "FROM aion_resources WHERE resource_id = ?",
                (target_ref.resource_id,),
            ).fetchone()
            if row is None:
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, "target_not_found")
            if self._hash_json_text(row["value_json"]) != row["content_hash"]:
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, "target_integrity_error")
            if (
                int(row["generation"]) != event.expected_generation
                or int(row["version"]) != expected_version
                or row["content_hash"] != event.target_hash
            ):
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, "target_drift")

            connection.execute(
                "INSERT INTO aion_signed_approval_consumptions(jti, request_id) "
                "VALUES (?, ?)",
                (receipt.jti, event.request_id),
            )
            updated = connection.execute(
                "UPDATE aion_resources "
                "SET value_json = ?, content_hash = ?, version = version + 1 "
                "WHERE resource_id = ? AND version = ? AND content_hash = ? "
                "AND generation = ? AND value_json = ?",
                (
                    value_json,
                    new_hash,
                    target_ref.resource_id,
                    expected_version,
                    event.target_hash,
                    event.expected_generation,
                    row["value_json"],
                ),
            ).rowcount
            if updated != 1:
                connection.execute("ROLLBACK")
                return OutboxExecutionResult(False, "target_compare_and_update_failed")

            outbox_payload = {
                "approval_jti": receipt.jti,
                "content_hash": new_hash,
                "database_id": self.database_id,
                "generation": event.expected_generation,
                "previous_version": expected_version,
                "request_id": event.request_id,
                "resource_id": target_ref.resource_id,
                "version": expected_version + 1,
            }
            outbox_payload_json = self._canonical_json(outbox_payload)
            connection.execute(
                "INSERT INTO aion_outbox(request_id, event_type, payload_json) "
                "VALUES (?, ?, ?)",
                (event.request_id, self.OUTBOX_EVENT_TYPE, outbox_payload_json),
            )
            outbox_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            result_payload = {
                **outbox_payload,
                "outbox_id": outbox_id,
            }
            connection.execute(
                "INSERT INTO aion_signed_approval_executions "
                "(request_id, request_hash, jti, result_json) VALUES (?, ?, ?, ?)",
                (
                    event.request_id,
                    request_hash,
                    receipt.jti,
                    self._canonical_json(result_payload),
                ),
            )
            connection.execute("COMMIT")
            return OutboxExecutionResult(True, "ok", result_payload)
        except ApprovalAuthorityError as exc:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return OutboxExecutionResult(False, exc.reason)
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def pending_outbox(self, *, limit: int = 100) -> tuple[OutboxMessage, ...]:
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000:
            raise ValueError("limit must be an integer from 1 through 1000")
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT outbox_id, request_id, event_type, payload_json, created_at, "
                "delivered_at FROM aion_outbox WHERE delivered_at IS NULL "
                "ORDER BY outbox_id LIMIT ?",
                (limit,),
            ).fetchall()
            return tuple(
                OutboxMessage(
                    outbox_id=int(row["outbox_id"]),
                    request_id=str(row["request_id"]),
                    event_type=str(row["event_type"]),
                    payload=json.loads(row["payload_json"]),
                    created_at=str(row["created_at"]),
                    delivered_at=row["delivered_at"],
                )
                for row in rows
            )
        finally:
            connection.close()

    def mark_outbox_delivered(self, outbox_id: int) -> bool:
        if not isinstance(outbox_id, int) or isinstance(outbox_id, bool) or outbox_id <= 0:
            raise ValueError("outbox_id must be a positive integer")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "UPDATE aion_outbox SET delivered_at = "
                "strftime('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE outbox_id = ? AND delivered_at IS NULL",
                (outbox_id,),
            )
            exists = connection.execute(
                "SELECT 1 FROM aion_outbox WHERE outbox_id = ?",
                (outbox_id,),
            ).fetchone()
            connection.execute("COMMIT")
            return exists is not None
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()
