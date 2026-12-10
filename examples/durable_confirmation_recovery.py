"""Demonstrate durable confirmation recovery in a fresh process.

The issuing process stores a synthetic event in a temporary file-backed SQLite
database. A separate Python subprocess rehydrates and consumes it. The issuer
then observes persistent one-shot state and confirms replay is refused. This is
a restart simulation, not a forced OS crash or power-loss test.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

_RECOVERY_CHILD = r"""
import json
import sys
from aion.execution.durable_channel import SqliteConfirmationChannel

database_path, request_id = sys.argv[1], sys.argv[2]
action, tool, session_id = "inspect_record", "sqlite_demo", "proof-session"
payload = {"record_id": "synthetic-record-001"}
channel = SqliteConfirmationChannel(database_path)
event = channel.get_event(request_id)
if event is None:
    raise SystemExit("event_missing_after_restart")
valid, reason = channel.verify_and_consume(
    event,
    action,
    tool,
    session_id,
    payload=payload,
    request_id=request_id,
)
print(json.dumps({"valid": valid, "reason": reason, "integrity": channel.verify_audit_integrity()}))
"""


def run() -> list[str]:
    from aion.execution.durable_channel import SqliteConfirmationChannel

    action, tool, session_id = "inspect_record", "sqlite_demo", "proof-session"
    payload = {"record_id": "synthetic-record-001"}

    with tempfile.TemporaryDirectory(prefix="aion-confirmation-proof-") as directory:
        database = Path(directory) / "confirmations.sqlite"
        issuer = SqliteConfirmationChannel(database)
        issued = issuer.issue(action, tool, session_id, payload=payload)

        child = subprocess.run(
            [
                sys.executable,
                "-c",
                _RECOVERY_CHILD,
                str(database),
                issued.request_id,
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if child.returncode != 0:
            raise RuntimeError(
                f"recovery subprocess exited {child.returncode}: {child.stderr.strip()}"
            )
        try:
            recovered_result = json.loads(child.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"recovery subprocess returned invalid output: {child.stdout!r}"
            ) from exc
        if recovered_result != {
            "valid": True,
            "reason": "ok",
            "integrity": [True, None],
        }:
            raise AssertionError(f"unexpected recovery result: {recovered_result!r}")

        recovered = issuer.get_event(issued.request_id)
        if recovered is None or recovered.used is not True:
            raise AssertionError("consumption state was not persisted for the issuer")
        replay = issuer.verify_and_consume(
            recovered,
            action,
            tool,
            session_id,
            payload=payload,
            request_id=issued.request_id,
        )
        if replay != (False, "already_used"):
            raise AssertionError(f"replay was not refused: {replay!r}")
        if issuer.verify_audit_integrity() != (True, None):
            raise AssertionError("confirmation audit chain did not verify after recovery")

    return [
        "Observed: a separate Python process recovered and consumed the event from file-backed SQLite.",
        "Observed: consumption persisted; a replay returned (False, 'already_used').",
        "Scope: a fresh-process restart simulation with synthetic data; no identity or external approval is established.",
    ]


def main() -> int:
    try:
        lines = run()
    except Exception as exc:  # noqa: BLE001 - report unexpected example failures honestly
        print("I did not run it", file=sys.stderr)
        print(f"Unexpected failure: {type(exc).__name__}: {exc}", file=sys.stderr)
        print(
            "What is still NOT production-ready: this does not test a forced OS crash, power loss, multi-host operation, or external approval.",
            file=sys.stderr,
        )
        return 1

    print("I ran it")
    for line in lines:
        print(line)
    print(
        "What is still NOT production-ready: this does not test a forced OS crash, power loss, multi-host operation, or external approval."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
