# AION v0.1.0 — Proposed release notes

**Draft for Mohammed Chakir’s review. Do not create or publish this release, or create its tag, until the owner approves these notes.**

## Production-ready

No general AION deployment, independent approval authority, or production environment is claimed as production-ready in this draft. The only implementation evidence is for the constrained, single-host, file-backed SQLite scope below; it has not been validated in a production deployment, and Redis was not run.

## Implemented and verified for controlled evaluation

The code supports only `update_resource` / `sqlite_target` for one pre-existing resource row. An Ed25519 verifier checks a signed receipt against the repository-pinned public key. Within one SQLite write transaction, the provider consumes the signed `jti`, updates the target, records the idempotency result, and inserts one outbox event. SQLite database files are restricted to owner-only mode (`0600`). This scope was exercised with real file-backed SQLite, including rollback, concurrent execution, replay, and retry cases.

The v0.1.0 signing key is owner-controlled by Mohammed Chakir. A valid signature proves that the holder of this key signed the bound claims; it does **not** prove a person’s identity, intent, or that an interactive approval prompt was presented. The audit-chain component checks canonical records, linked hashes, contiguous indexes, and the stored head, and provides local tamper evidence only.

The production `ExecutionBoundary` accepts only an exact `ApprovalAuthority` that uses the canonical repository-pinned PEM and matches its code-pinned SHA-256 and public-key bytes. Explicit custom key paths remain usable for verifier unit tests, but the production boundary rejects them before target snapshot access or event consumption.

## Review correction

Review found a real local file-permission race: the outbox database could be created with mode `0666` before a later permission change. The path now creates new SQLite files exclusively at `0600`, and sets `0600` on the verified descriptor before SQLite uses it on each connection. All application file-backed SQLite creation and connection paths were audited; regression tests under umask `022` check the mode immediately after creation and on the exact descriptor passed to SQLite. This records a found-and-fixed issue, not a claim that the code has no vulnerabilities.

A further review found that the production boundary could accept an injected `ApprovalAuthority` loaded from an alternate Ed25519 public-key path. The boundary now fails closed unless the authority matches the exact repository-pinned PEM path, code-pinned digest, and public-key bytes. Adversarial tests verify that an alternate key is rejected before event consumption or target mutation; an acceptance test exercises the actual owner signing flow when its private-key path is supplied outside the repository.

## Not production-ready

- A third-party independent approval authority, human identity verification, proof of user intent, or an interactive approval workflow.
- Production key custody, rotation, revocation, or recovery beyond the owner-controlled key kept outside the repository for this v0.1.0 test-of-production scope.
- An outbox delivery worker or broker integration. Pending events are stored transactionally, but delivery is not implemented and consumers must tolerate at-least-once delivery and duplicates.
- Durable confirmation-channel or request recovery across process restarts; the confirmation channel remains in memory.
- An audit chain wired as a durable execution audit sink, or an externally stored/anchored head. A privileged actor able to rewrite the full SQLite database and head can rewrite the chain.
- Multi-host, high-write, or other production deployment validation. The target database is SQLite with a single writer.
- Redis integration. No Redis server/client or Redis integration/configuration code is present in the project, and no `main.py` exists; Redis execution was not performed.

## Verification performed

- `make ci` (with `AION_OWNER_PRIVATE_KEY_PATH` supplied externally): **passed** — 236 tests passed in each of its two test runs (plain and coverage); `aion/*` total coverage was 91% against the configured 90% threshold; Ruff passed; Bandit reported no issues.
- Focused task tests (with `AION_OWNER_PRIVATE_KEY_PATH` supplied externally): **85 passed** across `tests/test_approval_authority.py`, `tests/test_outbox.py`, `tests/test_audit_chain.py`, and `tests/test_sqlite_approval_boundary.py`, including the valid pinned-owner signing acceptance test.
- Standalone `ruff check aion aion_core.py tests`, standalone Bandit scan, and `git diff --check`: **passed**.
- These checks ran on the current Linux sandbox with real, file-backed SQLite. They are test evidence, not proof of general production readiness.

## Release status

This is a proposed note only. No GitHub release or v0.1.0 tag has been created or published. Owner approval is still required before any release or tag is made.
