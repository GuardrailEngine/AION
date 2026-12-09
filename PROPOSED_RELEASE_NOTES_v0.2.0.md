# AION v0.2.0 — Proposed release notes

**Status: local draft for owner review only. No GitHub release was published and no tag was created.**

## What changed

- Added `SqliteConfirmationChannel`, a file-backed SQLite confirmation channel that persists issued event details and one-shot consumption state, supports event recovery by request ID after restart, and maintains a separate verifiable confirmation audit chain. Each append verifies the existing records and stored head first, refusing to extend a corrupt chain. A channel event remains request context, not proof of external approval.
- Added `OutboxDeliveryWorker` for pending SQLite outbox events. It uses `request_id` as the idempotency key and marks source events delivered only after a publisher acknowledges acceptance. Failures and missing acknowledgements remain retryable; duplicate delivery is expected and must be deduplicated by the destination.
- Made a real file-backed SQLite `AuditChain` mandatory at the execution boundary. Calls record an attempt before boundary checks or target mutation and a result after a returned outcome. Audit failure before the attempt is stored fails closed. For either supported SQLite target provider, the boundary rejects an audit sink with the same device/inode identity as the target, including a hard-link alias.
- Updated README provenance and readiness claims, linked the existing MIT license, documented the approved SQLite-only scope and operational limits, and added real-SQLite tests for persistence, restart recovery, duplicate delivery, refusal paths, audit verification, tampering, and audit-store failures.

## Scope and limitations

This version is SQLite-only and does not include a broker adapter, managed outbox process, `main.py`, or Redis integration. No Redis service was installed or tested. The worker depends on a caller-provided publisher whose positive acknowledgement must mean durable acceptance; destinations must deduplicate by request ID.

No general production deployment is claimed as ready. The execution scope remains narrow, single-host, file-backed SQLite reference code. The signed approval key is owner-controlled and does not independently prove a person's identity or intent. A crash or audit-store failure after a target commit can leave a verifiable execution-attempt record without a result because the target and audit databases use separate transactions. Hash chaining is local tamper evidence, not an externally anchored or privileged-rewrite-proof audit system. Confirmation-chain appends scan the full existing chain, so per-append cost grows with log length and high-volume use is unvalidated. Safe database binding currently relies on Linux `/proc/self/fd`.

Per the approved version plan, real Redis and a real `main.py` belong to the later v2.0.0 scope; neither is delivered or tested here.

## Verification performed

- `python -m pytest -q tests/test_durable_confirmation.py tests/test_outbox_worker.py tests/test_audit_sink.py`: **30 passed** after the fixes, including corruption fail-closed and same-database/hard-link rejection regressions.
- Final `make ci`: **passed**. Both the normal and coverage pytest runs reported **265 passed, 1 skipped**; configured `aion/*` coverage was **90%**; Ruff passed; Bandit reported **no issues identified**. The separate `aion_core.py` coverage report was **69%** and informational in the existing Makefile. An initial `make ci` run stopped at Ruff's nested-if style check; the condition was simplified and the final full rerun passed.
- The skipped test is `tests/test_outbox.py::test_pinned_owner_key_accepts_production_update_when_configured`; it requires `AION_OWNER_PRIVATE_KEY_PATH`, unavailable in this environment.
- `git diff --check`: **passed**.

These results are evidence for the exercised Linux sandbox and test cases only; they do not establish general production readiness.

## Release status

This file is a local draft for owner review. Do not publish a release or create a tag until the owner approves these notes.
