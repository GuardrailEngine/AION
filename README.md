# AION

Safety decision system with a scoped confirmation channel.

[![AION CI status: tests and coverage gate](https://github.com/GuardrailEngine/AION/actions/workflows/aion-tests.yml/badge.svg?branch=security%2Flocal-test-approval-sqlite)](https://github.com/GuardrailEngine/AION/actions/workflows/aion-tests.yml?query=branch%3Asecurity%2Flocal-test-approval-sqlite)
[![Latest release](https://img.shields.io/github/v/release/GuardrailEngine/AION?label=latest%20release)](https://github.com/GuardrailEngine/AION/releases/latest)

**v0.2.0 verification snapshot (2026-12-09):** 265 passed, 1 skipped; configured `aion/*` coverage was 90%. This is a dated result from the v0.2.0 verification run, not a live numeric badge or a current-branch test count. See the [recorded v0.2.0 verification evidence](PROPOSED_RELEASE_NOTES_v0.2.0.md#verification-performed).

## What it is

AION separates proposal from policy decision and tool dispatch. The gateway can issue a channel-scoped `ConfirmationEvent`; that event records request context but is not evidence that an external user approved the action.

## Why trust AION? We list what we DON'T do

Trust should come from inspectable boundaries and explicit limits, not broad promises. The live CI badge above tracks the repository workflow, which runs the test suite and enforces its configured coverage gate. The dated v0.2.0 numbers are linked above rather than presented as live metrics.

- A confirmation event does **not** prove a person's identity, intent, or external approval. The local test approval provider is test-only; the signed path uses an owner-controlled key.
- AION does **not** include a live broker adapter or managed outbox worker. A caller must operate the worker and provide a publisher that handles durable acknowledgements and request-ID deduplication.
- AION does **not** externally anchor its audit chain. Hash links detect the tested record/head inconsistencies, but a privileged actor able to rewrite the complete database and stored head can defeat local-only evidence.
- AION does **not** claim general production readiness. The demonstrated execution scope is narrow, single-host, file-backed SQLite reference code; platform and deployment validation remain limited.
- No user-count or revenue claim is made here.

### Comparison: AION's documented boundary vs a hypothetical fail-open pattern

This is a narrow design comparison, not a claim about every AI agent or product. Other AI products and deployments vary; “fail-open” below describes a hypothetical execution pattern only.

| Situation | AION's documented execution boundary | Hypothetical fail-open tool-execution pattern |
|---|---|---|
| Trusted external approval is unavailable | The default boundary refuses execution; a channel event alone is not approval. | Could allow a tool call to proceed without verified approval if the design does not block on that failure. |
| Audit attempt cannot be durably stored before execution | Fails closed before target mutation when the required audit sink cannot store the attempt. | Could continue execution despite missing audit evidence. |
| Audit chain is already inconsistent | The audit append path verifies before extending and refuses a broken chain. | Could append or continue without first verifying the existing record chain. |
| What this establishes | Evidence for the specific documented and tested SQLite paths—not a universal guarantee. | A comparison point for one possible design—not a description of all “normal AI agents.” |

## Runnable proof examples

These self-checking examples use synthetic data and temporary, file-backed SQLite databases. Run them from the repository root; see [examples/README.md](examples/README.md) for details:

```sh
python examples/outbox_duplicate_handling.py
python examples/durable_confirmation_recovery.py
python examples/audit_tamper_fails_closed.py
```

The outbox example demonstrates retry and receiver deduplication after a simulated lost acknowledgement; it is not a live broker or end-to-end signed-approval flow. The confirmation example recovers and consumes an event in a fresh subprocess, simulating a process restart but not forcing an OS crash or power loss. The audit example demonstrates that a test-database tamper is detected and that append is refused; it does not provide an external audit anchor or resistance to a privileged full-database rewrite.

## Repository identity and license

This repository is [GuardrailEngine/AION](https://github.com/GuardrailEngine/AION), described in its provenance records as the AION Reference Implementation. `ORIGIN.md` documents its collaborative construction and separates specification, execution, and runtime evidence. The older `AION_Repository_Manifest.md` is explicitly archived and describes the pre-rename `aion-confirmation-channel` repository; its historical file list and test counts are not current status claims.

The project is licensed under the [MIT License](LICENSE).

## Current execution status

The default `ExecutionBoundary` remains fail-closed. Unbound actions without a trusted approval verifier return `external_approval_unavailable`. Filesystem and other generic target-bound requests return `atomic_target_execution_unavailable`; a filesystem snapshot is not atomic with a handler call. Unsupported requests never invoke a registered tool handler.

There is one deliberately narrow **test-only** path: an explicitly injected `LocalTestApprovalProvider` plus `SqliteTargetProvider`, with `AION_ENV=test`. It supports only `update_resource` / `sqlite_target`, and updates one pre-existing row using a JSON payload shaped exactly as `{"value": ...}`. The target reference contains the stored `database_id`, resource ID, and file `st_dev`/`st_ino`; the confirmation event and signed receipt bind the resource snapshot's generation, version, and content hash. The receipt additionally binds `aion.confirmation_event_id`, action, tool, session, payload digest, expiry, and a one-time `jti`.

The test provider creates a temporary in-memory HMAC key and keeps its one-time-token ledger in a SQLite database separate from the target database. While the target's `BEGIN IMMEDIATE` transaction is open, the approval-side `jti` is consumed in its own transaction before the target row is changed. The row update, target-side `jti` record, and `request_id` idempotency record commit together in the target transaction. A persistent generation high-water mark prevents delete/recreate ABA reuse. This is test scaffolding, not a real approval authority or a production credential: it does not establish user identity or intent. A separate signed path uses an Ed25519 verifier and the repository-pinned public key; it does not depend on `LocalTestApprovalProvider`.

The channel accepts only the exact event object it issued, or the matching event recovered from its durable SQLite store. Its provenance and one-shot checks do not replace the signed approval receipt. Do not call tools around the boundary or treat a returned event as approval.

## Test-only SQLite path

The simulator creates a receipt in-process; it does not display an approval prompt, authenticate a person, or prove user intent. Its HMAC key is generated in memory for each provider instance and is not a production signing key. The path is enabled only when `AION_ENV=test` and both test providers are explicitly injected. It updates only one pre-existing `aion_resources` row using `update_resource` / `sqlite_target`; the JSON payload must contain exactly one key, `value`. It exposes no create/delete or generic SQL operation. Tests seed rows directly before calling the boundary. The path does not call a registered tool handler.

The target reference binds the stored database ID, resource ID, and file `st_dev`/`st_ino`; generation, version, and content hash are bound separately in the event and receipt. A regular file copy gets a different file identity and invalidates old references. A hard link shares the same inode and is treated as the same underlying file, not as an independent clone. Device and inode values are operating-system file identifiers, not cryptographic or permanently unique identifiers; inode-number reuse after deletion is outside this test path's guarantee. File-backed target, approval-ledger, outbox, confirmation, and audit-chain databases bind SQLite through `/proc/self/fd`; they fail closed when it is unavailable and do not fall back to path-only connections. The tests for copied files, hard-link separation between target and approval stores, and symlink repointing were run on Linux x86_64; other operating systems and filesystems have not been validated.

The approval-token ledger and target are separate SQLite databases, so there is no distributed transaction between them. If the target transaction fails after the approval-side `jti` is consumed, that approval remains spent and a fresh approval is needed. If the target transaction commits but its response is lost, a retry with the same request ID and receipt can return the saved result without applying the update again only while the same channel event and test-provider instance (including its in-memory HMAC key) remain available. The durable channel can recover the event after a restart, but the local test provider's HMAC key is not persisted, so its old receipt cannot be verified after restart. This test path does not provide exactly-once behavior across independent databases.

## v0.2.0 SQLite scope: outbox, confirmation, and audit

`SqliteOutboxTargetProvider` supports only a file-backed SQLite database, one pre-existing `aion_resources` row, and the fixed `update_resource` / `sqlite_target` operation with a payload shaped exactly as `{"value": ...}`. It creates new target database files exclusively with owner-only mode (`0600`) and reapplies that mode on the verified descriptor before each SQLite connection. In one target-database write transaction it consumes the signed `jti`, updates the row, writes the idempotency result, and adds one pending `aion_outbox` record.

`OutboxDeliveryWorker` reads pending events, passes the event's `request_id` as the publisher idempotency key, and marks an event delivered only after the publisher reports durable acceptance. A failure or missing acknowledgement leaves that event pending and stops the pass. If the destination accepts an event but the source acknowledgement fails or the worker exits, the event can be sent again: delivery is at-least-once, and destinations must deduplicate by `request_id`. The worker defines a publisher interface but includes **no broker adapter or managed worker process**. A caller must supply and operate the publisher/worker. SQLite has a single writer; multi-host or high-write production deployment has not been validated.

`SqliteConfirmationChannel` stores issued event fields, payload and target hashes, expiry, one-shot consumption state, and a separate hash-linked confirmation log in a file-backed SQLite database. Each audit append verifies the existing records and stored head first, and fails closed if the chain is corrupt. This full-chain check runs on every append, so per-append cost grows with log length; high-volume use has not been validated. `get_event(request_id)` can rehydrate an event after process restart, and verification/consumption state persists. The channel stores no plaintext payload and proves only that the channel issued the event; it does not prove external approval. A caller still has to recover or supply the matching payload and a valid approval receipt.

`AuditChain` is wired to `ExecutionBoundary` as a required file-backed SQLite sink. For either supported SQLite target provider, the boundary rejects an audit sink whose file device/inode identity matches the target database, including a hard-link alias. Each boundary call writes a hashed-context `execution_attempt` before boundary checks or target mutation, then writes an `execution_result` for a refusal or returned outcome. The audit records include request and payload digests rather than the payload itself. If the audit sink is unavailable before the attempt is stored, execution fails closed. A crash or audit-store failure after a target commit can still leave a verifiable attempt without a result record; the boundary reports `audit_result_persistence_failed` if it can return. Target and audit writes remain separate transactions and are not atomic.

The audit chain checks canonical records, linked hashes, contiguous indexes, and its stored head. SQLite triggers block ordinary row updates/deletions. These properties provide local tamper evidence, not protection against a privileged actor who can rewrite the database and stored head. There is no independently stored or externally anchored head.

## Production readiness and limitations

**Production-ready:** no general AION deployment or end-to-end approval workflow is claimed as production-ready. The v0.2.0 work is a constrained, single-host, file-backed SQLite reference implementation with tests for specific paths; passing tests do not certify a production deployment.

**Not production-ready:**

- The test approval simulator does not authenticate a person, prove intent, or show an interactive approval prompt. The signed path uses an owner-controlled key, not a third-party independent authority; identity and intent are not independently established.
- No broker adapter, managed worker service, or destination-side idempotency enforcement is provided. An operator must ensure that a real publisher's positive acknowledgement means durable acceptance and that the destination deduplicates request IDs.
- Target updates and audit outcomes use separate SQLite transactions. Process failure can leave an unresolved audit attempt; local hash chaining has no external anchor and cannot resist a privileged full-database rewrite.
- No multi-host, high-write, cross-platform, or production deployment validation is claimed. The safe file-backed SQLite path currently relies on Linux `/proc/self/fd`.
- The runtime is not integrated into a `main.py` application entry point. Per the approved version scope, v0.2.0 through v1.0.0 is SQLite-only. Real Redis and a real `main.py` are requirements for the later v2.0.0 scope; neither is implemented or tested here, and no Redis test is claimed.

## Core adapter

`aion.agency.real_gate_adapter` passes the canonical `aion_core.Request` and related Core objects through unchanged. It rejects dictionary-shaped substitutes rather than fabricating a Core request.

## Development checks

Run the local suite and configured checks with:

```sh
python -m pytest -q
make ci
```

Coverage and Bandit results describe the tested repository state only; they do not establish absence of vulnerabilities or production readiness.
