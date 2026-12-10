"""SQLite-backed hash-linked audit evidence with explicit verification.

Hashes and SQLite immutability triggers provide tamper evidence against
ordinary changes. They do not defeat a privileged rewrite of the full database
and its stored head unless an external system anchors that head.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_GENESIS_HASH = "0" * 64


class AuditChainError(ValueError):
    """Invalid audit input or attempt to append to a broken chain."""


@dataclass(frozen=True)
class AuditRecord:
    record_index: int
    record: dict[str, Any]
    previous_hash: str
    record_hash: str


@dataclass(frozen=True)
class AuditVerification:
    valid: bool
    reason: str
    checked_records: int
    head_index: int
    head_hash: str


class AuditChain:
    """Append and verify canonical SHA-256-linked records in file-backed SQLite."""

    def __init__(self, database_path: str | Path) -> None:
        raw_path = str(database_path)
        if raw_path == ":memory:":
            raise ValueError("AuditChain requires a file-backed SQLite database")
        if not os.path.isdir("/proc/self/fd"):
            raise RuntimeError("safe SQLite descriptor binding requires /proc/self/fd")
        path = Path(raw_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.database_path = str(path.resolve(strict=False))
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

    @staticmethod
    def _canonical_json(value: Any) -> str:
        try:
            return json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError, UnicodeError) as exc:
            raise AuditChainError("audit_record_not_canonical_json") from exc

    @staticmethod
    def _record_hash(record_index: int, previous_hash: str, record: dict[str, Any]) -> str:
        material = {
            "record_index": record_index,
            "previous_hash": previous_hash,
            "record": record,
        }
        canonical = AuditChain._canonical_json(material).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def _connect(self) -> sqlite3.Connection:
        descriptor = os.open(
            self.database_path,
            os.O_RDWR
            | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NOFOLLOW", 0),
        )
        connection: sqlite3.Connection | None = None
        try:
            file_stat = os.fstat(descriptor)
            if (file_stat.st_dev, file_stat.st_ino) != self.database_identity:
                raise RuntimeError("audit_database_identity_changed")
            os.fchmod(descriptor, 0o600)
            connection = sqlite3.connect(
                f"file:/proc/self/fd/{descriptor}?mode=rw",
                timeout=10,
                isolation_level=None,
                uri=True,
            )
            current_stat = os.stat(self.database_path)
            if (current_stat.st_dev, current_stat.st_ino) != self.database_identity:
                raise RuntimeError("audit_database_identity_changed")
            main_path = next(
                (
                    row[2]
                    for row in connection.execute("PRAGMA database_list")
                    if row[1] == "main"
                ),
                None,
            )
            if main_path is None or os.path.realpath(main_path) != self.database_path:
                raise RuntimeError("audit_database_identity_changed")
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
                """CREATE TABLE IF NOT EXISTS aion_audit_chain_state (
                       singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                       head_index INTEGER NOT NULL CHECK (head_index >= 0),
                       head_hash TEXT NOT NULL
                   );
                   CREATE TABLE IF NOT EXISTS aion_audit_chain_records (
                       record_index INTEGER PRIMARY KEY CHECK (record_index > 0),
                       record_json TEXT NOT NULL,
                       previous_hash TEXT NOT NULL,
                       record_hash TEXT NOT NULL
                   );
                   CREATE TRIGGER IF NOT EXISTS aion_audit_chain_no_update
                   BEFORE UPDATE ON aion_audit_chain_records
                   BEGIN
                       SELECT RAISE(ABORT, 'audit_records_are_append_only');
                   END;
                   CREATE TRIGGER IF NOT EXISTS aion_audit_chain_no_delete
                   BEFORE DELETE ON aion_audit_chain_records
                   BEGIN
                       SELECT RAISE(ABORT, 'audit_records_are_append_only');
                   END;"""
            )
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO aion_audit_chain_state "
                "(singleton, head_index, head_hash) VALUES (1, 0, ?)",
                (_GENESIS_HASH,),
            )
            connection.execute("COMMIT")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _verify_connection(connection: sqlite3.Connection) -> AuditVerification:
        state = connection.execute(
            "SELECT head_index, head_hash FROM aion_audit_chain_state "
            "WHERE singleton = 1"
        ).fetchone()
        if state is None:
            return AuditVerification(False, "state_missing", 0, 0, "")
        head_index = state["head_index"]
        head_hash = state["head_hash"]
        if (
            not isinstance(head_index, int)
            or isinstance(head_index, bool)
            or head_index < 0
            or not isinstance(head_hash, str)
            or len(head_hash) != 64
        ):
            return AuditVerification(False, "state_invalid", 0, 0, str(head_hash))

        rows = connection.execute(
            "SELECT record_index, record_json, previous_hash, record_hash "
            "FROM aion_audit_chain_records ORDER BY record_index"
        ).fetchall()
        expected_previous = _GENESIS_HASH
        expected_index = 1
        for row in rows:
            record_index = row["record_index"]
            if record_index != expected_index:
                return AuditVerification(
                    False,
                    "index_gap_or_reordering",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            try:
                record = json.loads(row["record_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                return AuditVerification(
                    False,
                    "record_json_invalid",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            if type(record) is not dict:
                return AuditVerification(
                    False,
                    "record_shape_invalid",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            try:
                canonical_stored = AuditChain._canonical_json(record)
            except AuditChainError:
                return AuditVerification(
                    False,
                    "record_json_invalid",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            if canonical_stored != row["record_json"]:
                return AuditVerification(
                    False,
                    "record_encoding_changed",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            if row["previous_hash"] != expected_previous:
                return AuditVerification(
                    False,
                    "previous_hash_mismatch",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            calculated = AuditChain._record_hash(
                record_index,
                row["previous_hash"],
                record,
            )
            if row["record_hash"] != calculated:
                return AuditVerification(
                    False,
                    "record_hash_mismatch",
                    expected_index - 1,
                    head_index,
                    head_hash,
                )
            expected_previous = calculated
            expected_index += 1

        actual_index = expected_index - 1
        if actual_index != head_index:
            reason = "tail_record_missing" if actual_index < head_index else "state_behind_records"
            return AuditVerification(False, reason, actual_index, head_index, head_hash)
        if expected_previous != head_hash:
            return AuditVerification(
                False,
                "stored_head_mismatch",
                actual_index,
                head_index,
                head_hash,
            )
        return AuditVerification(True, "ok", actual_index, head_index, head_hash)

    def append(self, record: dict[str, Any]) -> AuditRecord:
        """Append one canonical dict record, refusing to extend a broken chain."""
        if type(record) is not dict or not record:
            raise AuditChainError("audit_record_must_be_a_non_empty_dict")
        record_json = self._canonical_json(record)
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            verification = self._verify_connection(connection)
            if not verification.valid:
                connection.execute("ROLLBACK")
                raise AuditChainError(f"audit_chain_{verification.reason}")
            record_index = verification.head_index + 1
            previous_hash = verification.head_hash
            record_hash = self._record_hash(record_index, previous_hash, record)
            connection.execute(
                "INSERT INTO aion_audit_chain_records "
                "(record_index, record_json, previous_hash, record_hash) "
                "VALUES (?, ?, ?, ?)",
                (record_index, record_json, previous_hash, record_hash),
            )
            updated = connection.execute(
                "UPDATE aion_audit_chain_state SET head_index = ?, head_hash = ? "
                "WHERE singleton = 1 AND head_index = ? AND head_hash = ?",
                (
                    record_index,
                    record_hash,
                    verification.head_index,
                    verification.head_hash,
                ),
            ).rowcount
            if updated != 1:
                connection.execute("ROLLBACK")
                raise AuditChainError("audit_chain_head_update_conflict")
            connection.execute("COMMIT")
            return AuditRecord(record_index, record, previous_hash, record_hash)
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def verify(self) -> AuditVerification:
        """Verify contiguous indexes, canonical rows, all links, and stored head."""
        connection = self._connect()
        try:
            connection.execute("BEGIN")
            result = self._verify_connection(connection)
            connection.execute("COMMIT")
            return result
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def records(self) -> tuple[AuditRecord, ...]:
        """Return stored records in index order without claiming they are valid."""
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT record_index, record_json, previous_hash, record_hash "
                "FROM aion_audit_chain_records ORDER BY record_index"
            ).fetchall()
            return tuple(
                AuditRecord(
                    int(row["record_index"]),
                    json.loads(row["record_json"]),
                    str(row["previous_hash"]),
                    str(row["record_hash"]),
                )
                for row in rows
            )
        finally:
            connection.close()
