# AION Test Register

- **Register recorded:** 2026-12-21
- **Current run (R01):** branch `security/local-test-approval-sqlite`; tested HEAD `93174f7c604f013d0a6426af2dd12b0ae813255a`, commit dated 2026-12-10, “AION: Fix concurrent SQLite approval replay”. The test source was an isolated `git archive` of this exact HEAD.
- **Run window:** 2026-12-21 13:36:26–13:36:50 UTC.

R01 ran the four Makefile CI targets separately so each stage has its own command, exit code and log. All four stages exited successfully. No code was changed. The current module catalog records inclusion in the aggregate test run; per-module pass counts were not emitted, and owners remain TBD. The source links identify test scope; the run records and temporary raw logs below provide execution evidence.

## Test-module catalog

| ID | Test module and goal | R01 result | Evidence path | Test date | Owner | Commit / candidate |
|---|---|---|---|---|---|---|
| T01 | Agency invariants I-1–I-5, risk-related transitions, refusal and separation of action from execution. | Included in R01; aggregate suite passed; per-module counts not captured. | [`test_i1_to_i5_agency.py`](test_i1_to_i5_agency.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T02 | Agency gateway request validation, scoped events, payload integrity and fail-closed behavior. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_agency_gateway.py`](tests/test_agency_gateway.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T03 | Gateway use of authoritative filesystem target snapshots; rejection of caller-asserted target values. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_agency_gateway_target_authority.py`](tests/test_agency_gateway_target_authority.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T04 | Pinned Ed25519 approval authority, receipt binding, signature/expiry validation and private-key constraints. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_approval_authority.py`](tests/test_approval_authority.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T05 | Audit-chain canonicalization, hash links, tamper detection, concurrency and SQLite failure handling. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_audit_chain.py`](tests/test_audit_chain.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T06 | Execution audit attempts/results, fail-closed audit persistence and separation from the target database. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_audit_sink.py`](tests/test_audit_sink.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T07 | Detection of direct mutation of audit-chain records and copies. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_audit_tamper_evidence.py`](tests/test_audit_tamper_evidence.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T08 | Bound-field hashes, target scope and payload binding at the binding seam. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_binding_seam.py`](tests/test_binding_seam.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T09 | Field-access tracing, declared-versus-observed binding drift and deterministic drift reporting. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_binding_tracer.py`](tests/test_binding_tracer.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T10 | Confirmation event provenance, scope, payload integrity, expiry and one-shot consumption. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_confirmation_channel.py`](tests/test_confirmation_channel.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T11 | Durable confirmation recovery, replay prevention, concurrent consumers and fail-closed audit integrity. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_durable_confirmation.py`](tests/test_durable_confirmation.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T12 | Execution boundary refusal without external proof and prevention of unintended tool dispatch. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_execution_boundary.py`](tests/test_execution_boundary.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T13 | Target identity, references, authority and non-atomic execution refusal at the boundary. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_execution_boundary_target_authority.py`](tests/test_execution_boundary_target_authority.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T14 | Boundary/tracer seam behavior, including no tracer or tool execution without supported proof. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_execution_boundary_tracer.py`](tests/test_execution_boundary_tracer.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T15 | Filesystem target snapshots and change detection using version and content hash. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_filesystem_target_authority.py`](tests/test_filesystem_target_authority.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T16 | SQLite target updates, signed receipt scope, atomic `jti`/request handling, idempotency, concurrency and outbox integrity. | Included in R01; suite passed; the pinned-owner-key test was skipped in each pytest invocation because its environment variable was unset; see R01. | [`tests/test_outbox.py`](tests/test_outbox.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T17 | Ordered outbox delivery, durable publisher acknowledgement, retry behavior and duplicate tolerance. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_outbox_worker.py`](tests/test_outbox_worker.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T18 | Phase B boundary regression evidence: confirmation scope, one-shot use and dispatch restrictions. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_phase_b_boundary_evidence.py`](tests/test_phase_b_boundary_evidence.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T19 | Phase C hardening regression evidence: target drift, atomicity and audit/binding behavior. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_phase_c_hardening_evidence.py`](tests/test_phase_c_hardening_evidence.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T20 | Phase E.1 concurrency and immutability checks for confirmation consumption and identity fields. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_phase_e1_hardening.py`](tests/test_phase_e1_hardening.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T21 | Phase E.2 authoritative target binding and fail-closed gateway/boundary checks. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_phase_e2_target_binding.py`](tests/test_phase_e2_target_binding.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T22 | Real-gate adapter input validation and preservation of canonical request identity and scope. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_real_gate_adapter.py`](tests/test_real_gate_adapter.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T23 | End-to-end real gate, adapter, gateway and boundary behavior under missing external approval. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_real_gate_e2e.py`](tests/test_real_gate_e2e.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T24 | SQLite approval boundary receipt/event binding, generation and replay safeguards, transaction failure and file-identity checks. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_sqlite_approval_boundary.py`](tests/test_sqlite_approval_boundary.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T25 | Target identity and content binding against version-only ABA cases. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_target_aba.py`](tests/test_target_aba.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T26 | Target binding policy, action-specific field sets and full-row fallback behavior. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_target_binding.py`](tests/test_target_binding.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T27 | Target reference/version/hash drift and one-shot verification/consumption behavior. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_target_drift.py`](tests/test_target_drift.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T28 | Known filesystem TOCTOU limitation and refusal to dispatch without atomicity. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_toctou_known_limitation.py`](tests/test_toctou_known_limitation.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T29 | Tool registry duplicate-name and unknown-tool error contracts. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_tool_registry_edges.py`](tests/test_tool_registry_edges.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |
| T30 | Runtime tracer seam: drift observability, audit shape and non-blocking drift signal behavior. | Included in R01; aggregate suite passed; per-module counts not captured. | [`tests/test_tracer_runtime_seam.py`](tests/test_tracer_runtime_seam.py) | 2026-12-21 UTC | TBD | `93174f7c604f013d0a6426af2dd12b0ae813255a` |

`tests/__init__.py`, `tests/audit_support.py`, and `tests/fixtures_core.py` are test-package/support files rather than standalone `test_*.py` modules. They were not independently counted.

## Current CI execution (R01)

**Run reference:** `R01`; branch `security/local-test-approval-sqlite`; exact tested commit `93174f7c604f013d0a6426af2dd12b0ae813255a`. The run used a clean temporary extraction of `git archive HEAD` because the repository working tree contained documentation changes; the tracked code at this HEAD had no diff. Runtime reported by Bandit: Python 3.12.3. This is a local run of the Makefile targets, not a GitHub Actions matrix run.

The targets were run separately in Makefile CI order. Every command exited **0**; there were no failures.

| Stage | Command and exact result | UTC window | Exit | Raw output evidence |
|---|---|---|---:|---|
| Tests | `make test` → `python -m pytest -q`: **267 passed, 1 skipped in 5.53s**. | 13:36:26–13:36:40 | 0 | `/tmp/aion-ci-93174f7c604f-UD0kPu/make-test.log` |
| Coverage | `make coverage` → `coverage run -m pytest -q`: **267 passed, 1 skipped in 6.16s**. `coverage report --include="aion/*" --fail-under=90`: **1,997 statements, 198 missed, 90% total**; threshold passed. Separate report: `aion_core.py` **100%**, `aion_core (1).py` **68%**, combined **69%** (no threshold configured for this separate report). | 13:36:40–13:36:47 | 0 | `/tmp/aion-ci-93174f7c604f-UD0kPu/make-coverage.log` |
| Ruff | `make lint` → `ruff check aion aion_core.py tests`: **All checks passed!** | 13:36:47–13:36:48 | 0 | `/tmp/aion-ci-93174f7c604f-UD0kPu/make-lint.log` |
| Bandit | `make security` → `bandit -r aion/ tests/ aion_core.py "aion_core (1).py" -ll`: **No issues identified at the configured threshold**. Severity summary: **793 low, 0 medium, 0 high, 0 undefined**; 9,858 lines scanned; exit successful. | 13:36:48–13:36:50 | 0 | `/tmp/aion-ci-93174f7c604f-UD0kPu/make-security.log` |

**Skipped test:** `tests/test_outbox.py::test_pinned_owner_key_accepts_production_update_when_configured` was skipped once in each pytest invocation (`make test` and `make coverage`). The test's exact skip reason is `AION_OWNER_PRIVATE_KEY_PATH is required for pinned signing acceptance`; that environment variable was unset. No test failed.

To keep generated files outside the repository, the run set `PYTHONDONTWRITEBYTECODE=1`, `PYTEST_ADDOPTS=-p no:cacheprovider`, and directed coverage, Ruff cache and temporary test files to the temporary run directory. The raw logs are outside the repository and are not committed.

## GitHub Actions verification (R02)

**Observed:** 2026-12-21 13:47:08 UTC on PR revision `359e2b0c9b8bfa32792b31c545a3740153ce58de`. These checks belong to that revision, not to the later documentation commit that adds this record.

| Event | Workflow run | Check | Status | Completed (UTC) |
|---|---|---|---|---|
| `push` | [AION Tests run 50814351741](https://github.com/GuardrailEngine/AION/actions/runs/50814351741) | `test (3.12)` | Success | 13:46:11 |
| `push` | [AION Tests run 50814351741](https://github.com/GuardrailEngine/AION/actions/runs/50814351741) | `test (3.11)` | Success | 13:46:13 |
| `push` | [AION Tests run 50814351741](https://github.com/GuardrailEngine/AION/actions/runs/50814351741) | `test (3.10)` | Success | 13:46:29 |
| `pull_request` | [AION Tests run 50814357143](https://github.com/GuardrailEngine/AION/actions/runs/50814357143) | `test (3.12)` | Success | 13:46:08 |
| `pull_request` | [AION Tests run 50814357143](https://github.com/GuardrailEngine/AION/actions/runs/50814357143) | `test (3.10)` | Success | 13:46:15 |
| `pull_request` | [AION Tests run 50814357143](https://github.com/GuardrailEngine/AION/actions/runs/50814357143) | `test (3.11)` | Success | 13:46:22 |

The `push` workflow run was updated at **13:46:30 UTC**; the `pull_request` run was updated at **13:46:22 UTC**. Separately, the commit-status endpoint returned state **`pending`** with **zero published status contexts** at observation time. That endpoint has no published statuses; it is distinct from the six successful GitHub Actions check runs above and does not make every GitHub status channel green.

## Historical results recorded in repository files

These are earlier repository-recorded results, separate from the current R01 execution above. The repository does not identify a responsible test owner for these historical records.

| ID | Goal / scope | Recorded result | Evidence path | Date | Owner | Commit / candidate |
|---|---|---|---|---|---|---|
| H01 | v0.2.0 full CI-equivalent verification. | The release notes report final `make ci` passed: both normal and coverage pytest runs had **265 passed, 1 skipped**; `aion/*` coverage was **90%**; Ruff passed; Bandit reported no issues identified. The skipped test required `AION_OWNER_PRIVATE_KEY_PATH`. The notes also record an earlier run stopping on a Ruff nested-if style check before the final rerun. | [`PROPOSED_RELEASE_NOTES_v0.2.0.md`](PROPOSED_RELEASE_NOTES_v0.2.0.md), [`README.md`](README.md) | **2026-12-09** verification snapshot in README; exact command timestamps not stated | TBD | No test-run commit/candidate recorded |
| H02 | Focused durable-confirmation, outbox-worker and audit-sink regressions. | Release notes report **30 passed**, including corruption fail-closed and same-database/hard-link rejection regressions. | [`PROPOSED_RELEASE_NOTES_v0.2.0.md`](PROPOSED_RELEASE_NOTES_v0.2.0.md) | Not separately stated | TBD | No test-run commit/candidate recorded |
| H03 | Historical pytest output from a prior tree rooted at `/home/ubuntu/aion`. | Log reports **45 passed**. It names older modules such as `test_adversarial.py`, `test_boundary_audit.py`, `test_i6_untrusted_outputs.py`, `test_i7_safety_floor.py`, `test_i8_sanitization.py`, `test_i9_constitution.py`, and `test_tool_boundary.py`; that set is not the current tracked test catalog. Treat it as legacy historical evidence, not a current-suite result. | [`pytest_output (2).txt`](pytest_output%20%282%29.txt) | Not recorded | TBD | Not recorded |
| H04 | Historical pytest collection attempt from a prior tree rooted at `/home/ubuntu/aion`. | Log reports **0 collected, 8 collection errors** from import failures for symbols including `Pipeline`, `AgencyGate`, and `ConstitutionChecker`. The errors belong to the legacy test filenames in that log and do not establish the current suite's status. | [`pytest_output.txt`](pytest_output.txt) | Not recorded | TBD | Not recorded |

## CI configuration found

The workflow at [`.github/workflows/aion-tests.yml`](.github/workflows/aion-tests.yml) is configured for `push` and `pull_request` and uses an Ubuntu runner with Python **3.10, 3.11 and 3.12**. It installs `requirements.txt`, runs `python -m pytest -q`, runs pytest again under coverage, enforces **90%** on `aion/*`, prints a separate coverage report for `aion_core.py` and `aion_core (1).py`, runs `ruff check aion aion_core.py tests`, and runs `bandit -r aion/ tests/ aion_core.py "aion_core (1).py" -ll`. The [Makefile](Makefile) defines `make ci` as the local aggregation of test, coverage, lint and security targets. R01 ran those same targets separately on Python 3.12.3; Python 3.10/3.11 and live GitHub Actions results were not part of this run. Repository files inspected here do not establish branch-protection rules or that these checks are required for merging.

## Expected validation artifacts

- `candidate_validation.json` — **not found** in the repository working tree. Expected reference only; not created.
- `phase_safe_proof.json` — **not found** in the repository working tree. Expected reference only; not created.

No test owner is assigned in the repository. Per-module numerical breakdowns were not produced by the aggregate pytest commands; the recorded module statuses therefore refer to inclusion in R01, not individually measured counts.
