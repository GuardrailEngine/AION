"""File-backed SQLite confirmation channel for restart-safe event recovery.

A durable channel proves that AION issued and consumed a scoped event. It does
not prove that an external user approved the action; a trusted approval receipt
remains a separate requirement at the execution boundary.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any

from aion.execution.channel import (
    _AUDIT_GENESIS_HASH,
    ConfirmationChannel,
    ConfirmationEvent,
    _hash_audit_record,
    hash_payload,
)


class SqliteConfirmationChannel(ConfirmationChannel):
    """Persist confirmation events and one-shot state in file-backed SQLite."""

    def __init__(
        self, database_path: str | os.PathLike[str], ttl_seconds: int = 300
    ) -> None:
        super().__init__(ttl_seconds=ttl_seconds)
        raw_path = os.fspath(database_path)
        if raw_path == ":memory:":
            raise ValueError("SqliteConfirmationChannel requires a file-backed database")
        if not os.path.isdir("/proc/self/fd"):
            raise RuntimeError("safe SQLite descriptor binding requires /proc/self/fd")
        requested_path = Path(raw_path).expanduser()
        requested_path.parent.mkdir(parents=True, exist_ok=True)
        self.database_path = str(requested_path.resolve(strict=False))
        flags = os.O_RDWR | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(
                self.database_path, flags | os.O_CREAT | os.O_EXCL, 0o600
            )
        except FileExistsError:
            descriptor = os.open(self.database_path, flags)
        try:
            os.fchmod(descriptor, 0o600)
            file_stat = os.fstat(descriptor)
            self.database_identity = file_stat.st_dev, file_stat.st_ino
        finally:
            os.close(descriptor)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        try:
            descriptor = os.open(
                self.database_path,
                os.O_RDWR
                | getattr(os, "O_CLOEXEC", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
        except OSError as exc:
            raise RuntimeError("confirmation_database_identity_changed") from exc
        connection: sqlite3.Connection | None = None
        try:
            file_stat = os.fstat(descriptor)
            if (file_stat.st_dev, file_stat.st_ino) != self.database_identity:
                raise RuntimeError("confirmation_database_identity_changed")
            os.fchmod(descriptor, 0o600)
            connection = sqlite3.connect(
                f"file:/proc/self/fd/{descriptor}?mode=rw",
                timeout=10,
                isolation_level=None,
                uri=True,
            )
            current_stat = os.stat(self.database_path)
            if (current_stat.st_dev, current_stat.st_ino) != self.database_identity:
                raise RuntimeError("confirmation_database_identity_changed")
            main_path = next(
                (
                    row[2]
                    for row in connection.execute("PRAGMA database_list")
                    if row[1] == "main"
                ),
                None,
            )
            if main_path is None or os.path.realpath(main_path) != self.database_path:
                raise RuntimeError("confirmation_database_identity_changed")
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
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
                """CREATE TABLE IF NOT EXISTS aion_confirmation_events (
                       request_id TEXT PRIMARY KEY,
                       action TEXT NOT NULL,
                       tool TEXT NOT NULL,
                       session_id TEXT NOT NULL,
                       nonce TEXT NOT NULL UNIQUE,
                       issued_at TEXT NOT NULL,
                       expires_at TEXT NOT NULL,
                       payload_hash TEXT NOT NULL,
                       target_version TEXT,
                       target_hash TEXT,
                       target_ref TEXT,
                       expected_generation INTEGER,
                       consumed_at TEXT
                   );
                   CREATE TABLE IF NOT EXISTS aion_confirmation_audit_state (
                       singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                       head_index INTEGER NOT NULL CHECK (head_index >= 0),
                       head_hash TEXT NOT NULL
                   );
                   CREATE TABLE IF NOT EXISTS aion_confirmation_audit_records (
                       record_index INTEGER PRIMARY KEY CHECK (record_index > 0),
                       record_json TEXT NOT NULL,
                       previous_hash TEXT NOT NULL,
                       record_hash TEXT NOT NULL
                   );
                   CREATE TRIGGER IF NOT EXISTS aion_confirmation_audit_no_update
                   BEFORE UPDATE ON aion_confirmation_audit_records
                   BEGIN
                       SELECT RAISE(ABORT, 'confirmation_audit_records_are_append_only');
                   END;
                   CREATE TRIGGER IF NOT EXISTS aion_confirmation_audit_no_delete
                   BEFORE DELETE ON aion_confirmation_audit_records
                   BEGIN
                       SELECT RAISE(ABORT, 'confirmation_audit_records_are_append_only');
                   END;"""
            )
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO aion_confirmation_audit_state "
                "(singleton, head_index, head_hash) VALUES (1, 0, ?)",
                (_AUDIT_GENESIS_HASH,),
            )
            connection.execute("COMMIT")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _canonical_json(value: Any) -> str:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )

    def _verify_audit_integrity_in_connection(
        self, connection: sqlite3.Connection
    ) -> tuple[bool, int | None]:
        try:
            state = connection.execute(
                "SELECT head_index, head_hash FROM aion_confirmation_audit_state "
                "WHERE singleton = 1"
            ).fetchone()
            if state is None:
                return False, 0
            head_index = state["head_index"]
            head_hash = state["head_hash"]
            if (
                not isinstance(head_index, int)
                or isinstance(head_index, bool)
                or head_index < 0
                or not isinstance(head_hash, str)
                or len(head_hash) != 64
            ):
                return False, 0
            rows = connection.execute(
                "SELECT record_index, record_json, previous_hash, record_hash "
                "FROM aion_confirmation_audit_records ORDER BY record_index"
            ).fetchall()
            expected_previous = _AUDIT_GENESIS_HASH
            for index, row in enumerate(rows, start=1):
                if row["record_index"] != index or row["previous_hash"] != expected_previous:
                    return False, index - 1
                record = json.loads(row["record_json"])
                if (
                    type(record) is not dict
                    or self._canonical_json(record) != row["record_json"]
                ):
                    return False, index - 1
                calculated = _hash_audit_record(record)
                if calculated != row["record_hash"]:
                    return False, index - 1
                expected_previous = calculated
            if head_index != len(rows) or head_hash != expected_previous:
                return False, len(rows)
            return True, None
        except (sqlite3.Error, TypeError, ValueError, UnicodeError):
            return False, None

    def _append_audit(self, connection: sqlite3.Connection, record: dict[str, Any]) -> None:
        state = connection.execute(
            "SELECT head_index, head_hash FROM aion_confirmation_audit_state "
            "WHERE singleton = 1"
        ).fetchone()
        if state is None:
            raise RuntimeError("confirmation_audit_state_missing")
        valid, _ = self._verify_audit_integrity_in_connection(connection)
        if not valid:
            raise sqlite3.DatabaseError("confirmation_audit_integrity_failure")
        record_index = int(state["head_index"]) + 1
        chained = dict(record)
        chained["prev_hash"] = str(state["head_hash"])
        chained["record_hash"] = _hash_audit_record(chained)
        record_json = self._canonical_json(chained)
        connection.execute(
            "INSERT INTO aion_confirmation_audit_records "
            "(record_index, record_json, previous_hash, record_hash) "
            "VALUES (?, ?, ?, ?)",
            (record_index, record_json, state["head_hash"], chained["record_hash"]),
        )
        updated = connection.execute(
            "UPDATE aion_confirmation_audit_state SET head_index = ?, head_hash = ? "
            "WHERE singleton = 1 AND head_index = ? AND head_hash = ?",
            (record_index, chained["record_hash"], state["head_index"], state["head_hash"]),
        ).rowcount
        if updated != 1:
            raise RuntimeError("confirmation_audit_head_update_conflict")

    @staticmethod
    def _event_matches_row(event: Any, row: sqlite3.Row) -> bool:
        if type(event) is not ConfirmationEvent:
            return False
        if not hasattr(event.issued_at, "isoformat") or not hasattr(event.expires_at, "isoformat"):
            return False
        expected = (
            row["request_id"],
            row["action"],
            row["tool"],
            row["session_id"],
            row["nonce"],
            row["issued_at"],
            row["expires_at"],
            row["payload_hash"],
            row["target_version"],
            row["target_hash"],
            row["target_ref"],
            row["expected_generation"],
        )
        actual = (
            event.request_id,
            event.action,
            event.tool,
            event.session_id,
            event.nonce,
            event.issued_at.isoformat(),
            event.expires_at.isoformat(),
            event.payload_hash,
            event.target_version,
            event.target_hash,
            event.target_ref,
            event.expected_generation,
        )
        return actual == expected

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> ConfirmationEvent:
        from datetime import datetime

        issued_at = datetime.fromisoformat(str(row["issued_at"]))
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        return ConfirmationEvent(
            request_id=str(row["request_id"]),
            action=str(row["action"]),
            tool=str(row["tool"]),
            session_id=str(row["session_id"]),
            nonce=str(row["nonce"]),
            issued_at=issued_at,
            expires_at=expires_at,
            payload_hash=str(row["payload_hash"]),
            target_version=row["target_version"],
            target_hash=row["target_hash"],
            target_ref=row["target_ref"],
            expected_generation=row["expected_generation"],
            used=row["consumed_at"] is not None,
        )

    def get_event(self, request_id: str) -> ConfirmationEvent | None:
        """Rehydrate an issued event after the original process has exited."""
        if not isinstance(request_id, str) or not request_id:
            return None
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM aion_confirmation_events WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            return None if row is None else self._event_from_row(row)
        finally:
            connection.close()

    def _owns_event(self, event: Any) -> bool:
        if type(event) is not ConfirmationEvent or not isinstance(event.request_id, str):
            return False
        try:
            connection = self._connect()
            try:
                row = connection.execute(
                    "SELECT * FROM aion_confirmation_events WHERE request_id = ?",
                    (event.request_id,),
                ).fetchone()
                return row is not None and self._event_matches_row(event, row)
            finally:
                connection.close()
        except (OSError, RuntimeError, sqlite3.Error):
            return False

    def _is_consumed(self, event: Any) -> bool:
        if type(event) is not ConfirmationEvent or not isinstance(event.request_id, str):
            return False
        try:
            connection = self._connect()
            try:
                row = connection.execute(
                    "SELECT consumed_at FROM aion_confirmation_events WHERE request_id = ?",
                    (event.request_id,),
                ).fetchone()
                return row is None or row["consumed_at"] is not None
            finally:
                connection.close()
        except (OSError, RuntimeError, sqlite3.Error):
            return True

    def issue(
        self,
        action: str,
        tool: str,
        session_id: str,
        payload: Any | None = None,
        payload_hash: str | None = None,
        target_version: str | None = None,
        target_hash: str | None = None,
        target_ref: str | None = None,
        expected_generation: int | None = None,
    ) -> ConfirmationEvent:
        if payload_hash is None:
            payload_hash = hash_payload(payload)
        elif not isinstance(payload_hash, str) or not payload_hash:
            raise ValueError("payload_hash must be a non-empty string")
        elif payload_hash != hash_payload(payload):
            raise ValueError("payload_hash does not match payload")
        target_values = (target_ref, target_version, target_hash)
        if any(value is not None for value in target_values) and not all(
            isinstance(value, str) and value.strip() for value in target_values
        ):
            raise ValueError(
                "target_ref, target_version, and target_hash must be bound together"
            )
        if expected_generation is not None and (
            not isinstance(expected_generation, int)
            or isinstance(expected_generation, bool)
            or expected_generation <= 0
            or not all(value is not None for value in target_values)
        ):
            raise ValueError(
                "expected_generation must be positive and accompany a target binding"
            )
        from uuid import uuid4

        now = self._now()
        event = ConfirmationEvent(
            request_id=str(uuid4()),
            action=action,
            tool=tool,
            session_id=session_id,
            nonce=str(uuid4()),
            issued_at=now,
            expires_at=now + self.ttl,
            payload_hash=payload_hash,
            target_version=target_version,
            target_hash=target_hash,
            target_ref=target_ref,
            expected_generation=expected_generation,
        )
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO aion_confirmation_events "
                "(request_id, action, tool, session_id, nonce, issued_at, expires_at, "
                "payload_hash, target_version, target_hash, target_ref, expected_generation) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.request_id,
                    event.action,
                    event.tool,
                    event.session_id,
                    event.nonce,
                    event.issued_at.isoformat(),
                    event.expires_at.isoformat(),
                    event.payload_hash,
                    event.target_version,
                    event.target_hash,
                    event.target_ref,
                    event.expected_generation,
                ),
            )
            self._append_audit(
                connection,
                {
                    "event": "issued",
                    "request_id": event.request_id,
                    "action": action,
                    "tool": tool,
                    "session_id_hash": __import__("hashlib").sha256(
                        session_id.encode("utf-8")
                    ).hexdigest(),
                    "payload_hash": payload_hash,
                    "target_ref_hash": self._hash_target_ref(target_ref),
                    "target_version": target_version,
                    "target_hash": target_hash,
                    "expected_generation": expected_generation,
                    "timestamp": now.isoformat(),
                },
            )
            connection.execute("COMMIT")
            return event
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _hash_target_ref(target_ref: str | None) -> str | None:
        if target_ref is None:
            return None
        import hashlib

        return hashlib.sha256(target_ref.encode("utf-8")).hexdigest()

    def _verify_in_transaction(
        self,
        connection: sqlite3.Connection,
        event: ConfirmationEvent,
        action: str,
        tool: str,
        session_id: str,
        payload: Any | None,
        payload_hash: str | None,
        current_target_version: str | None,
        current_target_hash: str | None,
        request_id: str | None,
        current_target_ref: str | None,
        current_expected_generation: int | None,
    ) -> tuple[bool, str]:
        row = connection.execute(
            "SELECT * FROM aion_confirmation_events WHERE request_id = ?",
            (getattr(event, "request_id", None),),
        ).fetchone()
        if row is None or not self._event_matches_row(event, row):
            return False, "unissued_confirmation"
        if row["consumed_at"] is not None:
            return False, "already_used"
        stored_event = self._event_from_row(row)
        try:
            computed_payload_hash = hash_payload(payload)
        except (TypeError, ValueError, UnicodeError):
            return False, "payload_mismatch"
        if payload_hash is not None and payload_hash != computed_payload_hash:
            return False, "payload_mismatch"
        return stored_event.is_valid_for(
            action=action,
            tool=tool,
            session_id=session_id,
            now=self._now(),
            payload_hash=computed_payload_hash,
            current_target_version=current_target_version,
            current_target_hash=current_target_hash,
            request_id=request_id,
            current_target_ref=current_target_ref,
            current_expected_generation=current_expected_generation,
        )

    def verify(
        self,
        event: ConfirmationEvent,
        action: str,
        tool: str,
        session_id: str,
        payload: Any | None = None,
        payload_hash: str | None = None,
        current_target_version: str | None = None,
        current_target_hash: str | None = None,
        request_id: str | None = None,
        current_target_ref: str | None = None,
        current_expected_generation: int | None = None,
    ) -> tuple[bool, str]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            valid, reason = self._verify_in_transaction(
                connection,
                event,
                action,
                tool,
                session_id,
                payload,
                payload_hash,
                current_target_version,
                current_target_hash,
                request_id,
                current_target_ref,
                current_expected_generation,
            )
            self._append_audit(
                connection,
                {
                    "event": "verified",
                    "request_id": getattr(event, "request_id", None),
                    "result": "allowed" if valid else "refused",
                    "reason": reason,
                    "timestamp": self._now().isoformat(),
                },
            )
            connection.execute("COMMIT")
            return valid, reason
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return False, "durable_store_unavailable"
        finally:
            connection.close()

    def consume(self, event: ConfirmationEvent) -> None:
        if not self._owns_event(event):
            raise ValueError("unissued_confirmation")
        raise RuntimeError("unscoped consume is disabled; use verify_and_consume")

    def verify_and_consume(
        self,
        event: ConfirmationEvent,
        action: str,
        tool: str,
        session_id: str,
        payload: Any | None = None,
        payload_hash: str | None = None,
        current_target_version: str | None = None,
        current_target_hash: str | None = None,
        request_id: str | None = None,
        current_target_ref: str | None = None,
        current_expected_generation: int | None = None,
    ) -> tuple[bool, str]:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            valid, reason = self._verify_in_transaction(
                connection,
                event,
                action,
                tool,
                session_id,
                payload,
                payload_hash,
                current_target_version,
                current_target_hash,
                request_id,
                current_target_ref,
                current_expected_generation,
            )
            self._append_audit(
                connection,
                {
                    "event": "verified",
                    "request_id": getattr(event, "request_id", None),
                    "result": "allowed" if valid else "refused",
                    "reason": reason,
                    "timestamp": self._now().isoformat(),
                },
            )
            if valid:
                consumed_at = self._now().isoformat()
                changed = connection.execute(
                    "UPDATE aion_confirmation_events SET consumed_at = ? "
                    "WHERE request_id = ? AND consumed_at IS NULL",
                    (consumed_at, event.request_id),
                ).rowcount
                if changed != 1:
                    valid, reason = False, "already_used"
                else:
                    object.__setattr__(event, "used", True)
                    self._append_audit(
                        connection,
                        {
                            "event": "consumed",
                            "request_id": event.request_id,
                            "timestamp": consumed_at,
                        },
                    )
            connection.execute("COMMIT")
            return valid, reason
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            return False, "durable_store_unavailable"
        finally:
            connection.close()

    def audit_log(self) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT record_json FROM aion_confirmation_audit_records "
                "ORDER BY record_index"
            ).fetchall()
            return [json.loads(row[0]) for row in rows]
        finally:
            connection.close()

    def verify_audit_integrity(self) -> tuple[bool, int | None]:
        connection = self._connect()
        try:
            return self._verify_audit_integrity_in_connection(connection)
        finally:
            connection.close()
