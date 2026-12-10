"""Demonstrate local audit tamper detection and fail-closed append refusal.

This example tampers with a temporary SQLite audit database after dropping the
ordinary append-only trigger. Verification must fail, and AuditChain.append
must refuse to extend the damaged chain.
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def run() -> list[str]:
    from aion.audit_chain import AuditChain, AuditChainError

    with tempfile.TemporaryDirectory(prefix="aion-audit-proof-") as directory:
        database = Path(directory) / "audit.sqlite"
        chain = AuditChain(database)
        chain.append({"event": "proof_record", "request_id": "synthetic-audit-001"})
        if not chain.verify().valid:
            raise AssertionError("fresh audit chain did not verify before tampering")

        with closing(sqlite3.connect(database)) as connection:
            connection.execute("DROP TRIGGER aion_audit_chain_no_update")
            connection.execute(
                "UPDATE aion_audit_chain_records SET record_json = ? "
                "WHERE record_index = 1",
                ('{"event":"rewritten"}',),
            )
            connection.commit()

        verification = chain.verify()
        if verification.valid or verification.reason != "record_hash_mismatch":
            raise AssertionError(
                "tampering was not identified as a record hash mismatch: "
                f"{verification!r}"
            )

        try:
            chain.append({"event": "should_not_be_appended"})
        except AuditChainError as exc:
            if str(exc) != "audit_chain_record_hash_mismatch":
                raise AssertionError(f"unexpected append refusal: {exc}") from exc
        else:
            raise AssertionError("AuditChain.append unexpectedly extended a broken chain")

        with closing(sqlite3.connect(database)) as connection:
            record_count = int(
                connection.execute(
                    "SELECT count(*) FROM aion_audit_chain_records"
                ).fetchone()[0]
            )
        if record_count != 1:
            raise AssertionError(
                f"broken chain changed after refused append; record count is {record_count}"
            )

    return [
        "Observed: verify() returned valid=False, reason=record_hash_mismatch after a test-database rewrite.",
        "Observed: append() raised audit_chain_record_hash_mismatch and did not add a record.",
    ]


def main() -> int:
    try:
        lines = run()
    except Exception as exc:  # noqa: BLE001 - report unexpected example failures honestly
        print("I did not run it", file=sys.stderr)
        print(f"Unexpected failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        print(
            "What is still NOT production-ready: local hash chaining has no external anchor and cannot prevent a privileged rewrite of the full database and stored head.",
            file=sys.stderr,
        )
        return 1

    print("I ran it")
    for line in lines:
        print(line)
    print(
        "What is still NOT production-ready: local hash chaining has no external anchor and cannot prevent a privileged rewrite of the full database and stored head."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
