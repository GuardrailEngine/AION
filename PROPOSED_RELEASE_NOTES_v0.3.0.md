# AION v0.3.0 — Proposed release notes (draft only)

## What changed

- Added three self-checking runnable examples that use synthetic data and temporary, file-backed SQLite databases: outbox retry with receiver deduplication after a simulated lost acknowledgement; durable confirmation recovery and replay refusal across a fresh subprocess; and audit tamper detection with fail-closed append refusal.
- Updated the README with a live GitHub Actions status badge for the tests-and-coverage workflow, a live latest-release badge, a clearly dated v0.2.0 verification snapshot, a transparency section describing what AION does not do, and a narrowly framed comparison between AION's documented execution boundary and a hypothetical fail-open pattern.
- Added `examples/README.md` with commands and scope notes for running the proof examples.

## Scope

The examples do not change AION runtime behavior or specifications. They use temporary real SQLite files and synthetic records; they do not need private keys, external credentials, or external services. The outbox example seeds a real pending SQLite event and uses a real SQLite receiver whose primary key deduplicates by `request_id`. It simulates a receiver commit followed by a lost acknowledgement, then verifies retry leaves one receiver row and delivers the source event. This is not end-to-end signed approval or a live broker test.

The confirmation example issues the event in the parent process and recovers and consumes it in a fresh Python subprocess, then checks replay refusal. This demonstrates recovery across a process restart simulation, not a forced operating-system crash or power-loss test. A channel event does not establish external approval, identity, or intent.

The audit example alters a temporary SQLite audit record after dropping the ordinary append-only trigger. It verifies that the hash mismatch is detected and that `AuditChain.append` refuses to extend the broken chain. This is local tamper evidence, not an externally anchored or privileged-rewrite-proof audit system.

The workflow badge is a live workflow status, not a live numeric test-count or coverage badge. The `265 passed, 1 skipped` and `90%` figures below are the dated v0.2.0 verification snapshot only. The latest-release badge currently resolves to the published v0.2.0 release. These v0.3.0 changes remain local and unpublished; no v0.3.0 tag or release is created.

## Verification

- Each example was launched as a separate subprocess by a Python assertion harness using the real temporary SQLite files. All **3/3** exited successfully, printed `I ran it` as their first output line, included scenario-specific evidence, and printed `What is still NOT production-ready`.
- `ruff check examples`: **passed**.
- `make ci`: **passed**. The normal and coverage pytest runs each reported **265 passed, 1 skipped**. Configured coverage for `aion/*` was **90%**; the separate informational `aion_core.py` report was **69%**. Ruff passed and Bandit reported **no issues identified**. These checks do not establish that the repository is vulnerability-free.
- The skipped test is `tests/test_outbox.py::test_pinned_owner_key_accepts_production_update_when_configured`; it requires `AION_OWNER_PRIVATE_KEY_PATH`, unavailable in this environment. The examples and CI run used no private key or external credentials.
- `git diff --check`: **passed**.

## What is still NOT production-ready

AION is not claimed to be generally production-ready. The demonstrated execution scope remains narrow, single-host, file-backed SQLite reference code that currently relies on Linux `/proc/self/fd`; cross-platform, multi-host, high-write, and production deployment behavior is not established. No broker adapter or managed outbox worker is included, and a real destination must provide durable acknowledgement and deduplicate `request_id`. The confirmation example does not test power loss or a forced OS crash, and the channel is not proof of a person's identity, intent, or external approval. Audit hash chaining has no external anchor and cannot prevent a privileged actor from rewriting the entire database and its stored head. No user-count or revenue claim is made.
