# AION

Safety decision system with a scoped confirmation channel.

[![AION Tests](https://github.com/GuardrailEngine/AION/actions/workflows/aion-tests.yml/badge.svg)](https://github.com/GuardrailEngine/AION/actions/workflows/aion-tests.yml)

## What it is

AION separates proposal from policy decision and tool dispatch. The gateway can issue a channel-scoped `ConfirmationEvent`; that event records request context but is not evidence that an external user approved the action.

## Current execution status

The default `ExecutionBoundary` remains fail-closed. Unbound actions without a trusted approval verifier return `external_approval_unavailable`. Filesystem and other generic target-bound requests return `atomic_target_execution_unavailable`; a filesystem snapshot is not atomic with a handler call. Unsupported requests never invoke a registered tool handler.

There is one deliberately narrow **test-only** path: an explicitly injected `LocalTestApprovalProvider` plus `SqliteTargetProvider`, with `AION_ENV=test`. It supports only `update_resource` / `sqlite_target`, and updates one pre-existing row using a JSON payload shaped exactly as `{"value": ...}`. The target reference contains the stored `database_id`, resource ID, and file `st_dev`/`st_ino`; the confirmation event and signed receipt bind the resource snapshot's generation, version, and content hash. The receipt additionally binds `aion.confirmation_event_id`, action, tool, session, payload digest, expiry, and a one-time `jti`.

The test provider creates a temporary in-memory HMAC key and keeps its one-time-token ledger in a SQLite database separate from the target database. While the target's `BEGIN IMMEDIATE` transaction is open, the approval-side `jti` is consumed in its own transaction before the target row is changed. The row update, target-side `jti` record, and `request_id` idempotency record commit together in the target transaction. A persistent generation high-water mark prevents delete/recreate ABA reuse. This is test scaffolding, not a real approval authority or a production credential: it does not establish user identity or intent. A separate v0.1.0 test-of-production path uses an Ed25519 verifier and the pinned public key; it does not depend on `LocalTestApprovalProvider`.

The channel accepts only the exact event object it issued. Its provenance and one-shot checks do not replace the signed receipt. Do not call tools around the boundary or treat a returned event as approval.

## Test-only SQLite path

The simulator creates a receipt in-process; it does not display an approval prompt, authenticate a person, or prove user intent. Its HMAC key is generated in memory for that provider instance and is not a production signing key. The path is enabled only when `AION_ENV=test` and both test providers are explicitly injected. It updates only one pre-existing `aion_resources` row using `update_resource` / `sqlite_target`; the JSON payload must contain exactly one key, `value`. It exposes no create/delete or generic SQL operation. Tests seed rows directly before calling the boundary. The path does not call a registered tool handler.

The target reference binds the stored database ID, resource ID, and file `st_dev`/`st_ino`; generation, version, and content hash are bound separately in the event and receipt. A regular file copy gets a different file identity and invalidates old references. A hard link shares the same inode and is treated as the same underlying file, not as an independent clone. Device and inode values are operating-system file identifiers, not cryptographic or permanently unique identifiers; inode-number reuse after deletion is outside this test path's guarantee. File-backed target, approval-ledger, outbox, and audit-chain databases bind SQLite through `/proc/self/fd`; they fail closed when it is unavailable and do not fall back to path-only connections. The tests for copied files, hard-link separation between target and approval stores, and symlink repointing were run on Linux x86_64; other operating systems and filesystems have not been validated.

The approval-token ledger and target are separate SQLite databases, so there is no distributed transaction between them. If the target transaction fails after the approval-side `jti` is consumed, that approval remains spent and a fresh approval is needed. If the target transaction commits but its response is lost, a retry with the same request ID and receipt returns the saved result without applying the update again only while the same channel-issued event and test-provider instance (and its in-memory HMAC key) remain available. A process restart loses that in-memory state, so old receipts cannot be replayed to recover the result. This does not provide exactly-once behavior across independent databases.

For the behavior exercised by tests, see `tests/test_sqlite_approval_boundary.py`. These tests cover a test receipt and this single SQLite operation only; they do not validate the production signing protocol or authorize other target types.

## v0.1.0 signed SQLite, outbox, and audit status

`aion/approval_authority.py` verifies Ed25519 receipts against `aion/pinned_public_key.pem`. The production `ExecutionBoundary` additionally requires the exact repository-pinned key: it checks the canonical pinned-key path, code-pinned PEM SHA-256, and loaded public-key bytes before target snapshot access or event consumption. Custom public-key paths remain available for isolated verifier tests but are rejected by the production boundary. The matching private key is owner-controlled and stored outside the repository. For v0.1.0, the authority is Mohammed Chakir; this is **not** a third-party independent authority. A valid signature proves that the holder of this owner-controlled key signed the bound claims; it does not by itself prove a person's identity or that an interactive approval prompt was shown. The production path fails closed if the verifier key, signature, or required event/payload/target binding is missing or invalid.

`SqliteOutboxTargetProvider` supports only a file-backed SQLite database, one pre-existing `aion_resources` row, and the fixed `update_resource` / `sqlite_target` operation with a payload shaped exactly as `{"value": ...}`. It creates new target database files exclusively with owner-only mode (`0600`) and reapplies that mode on the verified descriptor before each SQLite connection. In one target-database write transaction it consumes the signed `jti`, updates the row, writes the idempotency result, and adds one pending `aion_outbox` record. Outbox delivery is not wired to a broker or worker here; consumers must handle at-least-once delivery and duplicates. SQLite has a single writer, and multi-host or high-write production deployment has not been validated. The execution channel itself remains in-memory, so durable request/event recovery across process restarts is not provided.

`AuditChain` stores canonical SHA-256-linked records in an owner-only (`0600`) SQLite file, created exclusively at that mode and reopened through a descriptor whose mode is reset before SQLite use. It checks contiguous indexes and a stored head, and uses SQLite triggers to block ordinary row mutation/deletion. Its hashes and triggers are tamper evidence, not protection against a privileged user who can rewrite the full database and head. A separately stored or externally anchored head is not implemented. This audit-chain component is not yet wired as a durable execution audit sink.

This scope is a test-of-production implementation, not a claim that AION is generally production-ready. A real third-party approval authority, identity/intent proof, broker delivery worker, durable confirmation/event recovery, external audit anchoring, and production deployment validation remain NOT production-ready.

## Core adapter

`aion.agency.real_gate_adapter` passes the canonical `aion_core.Request` and related Core objects through unchanged. It rejects dictionary-shaped substitutes rather than fabricating a Core request.

## Development checks

Run the local suite and configured checks with:

```sh
python -m pytest -q
make ci
```

Coverage and Bandit results describe the tested repository state only; they do not establish absence of vulnerabilities or production readiness.
