# AION Supply Chain and CI

This document records the dependency and CI controls visible in the current AION repository, plus explicitly sourced point-in-time GitHub settings. The repository ruleset observation below was verified on 2026-12-21; it can change independently of a commit and does not generalize beyond `main`. Unknown registry configuration, ruleset ownership/review cadence, and results for future commits remain unknown rather than assumed.

## Dependencies and declared sources

The only dependency manifest found in the checkout is [`requirements.txt`](requirements.txt). It pins these five package versions:

| Package | Version in manifest | Use evidenced in repository | Declared source |
|---|---:|---|---|
| `pytest` | `9.2.0` | Test runner: `python -m pytest -q` in CI and the Makefile; tests import `pytest`. | `requirements.txt`; no package index or mirror is specified in the manifest. |
| `coverage` | `7.16.2` | Runs pytest under coverage and enforces the `aion/*` threshold in CI and `make ci`. | `requirements.txt`; no package index or mirror is specified in the manifest. |
| `bandit` | `1.9.4` | Python security scan with `-ll` in CI and the Makefile. | `requirements.txt`; no package index or mirror is specified in the manifest. |
| `ruff` | `0.17.5` | Python lint check in CI and the Makefile. | `requirements.txt`; no package index or mirror is specified in the manifest. |
| `cryptography` | `50.0.2` | Ed25519 approval signature verification and signing interfaces in [`aion/approval_authority.py`](aion/approval_authority.py); also used in tests. | `requirements.txt`; no package index or mirror is specified in the manifest. |

The GitHub workflow runs `python -m pip install --upgrade pip`, then `python -m pip install -r requirements.txt`. It does not pass an `--index-url` or `--extra-index-url`. Therefore the checked-in files identify the package names and versions but do not establish the effective package registry or mirror; that can depend on runner configuration. The workflow does not pin the pip version used for installation.

The manifest pins the listed package versions but contains no hashes and does not identify which entries are runtime, test, or development-only dependencies. No lockfile or resolved transitive dependency inventory was found. No SBOM is present in the checkout. Package provenance beyond the manifest and installer configuration is **TBD / not documented**.

## GitHub Actions workflow

Configuration: [`.github/workflows/aion-tests.yml`](.github/workflows/aion-tests.yml).

| Item | Checked-in configuration |
|---|---|
| Events | Runs on `push` and `pull_request`. |
| Job | One job named `test`. |
| Runner | `ubuntu-latest`. |
| Python matrix | `3.10`, `3.11`, and `3.12`. |
| Actions | `actions/checkout@v4` and `actions/setup-python@v5`, referenced by version tags rather than full commit SHAs. |
| Dependency install | Updates pip, then installs `requirements.txt`; setup-python enables pip caching. |
| Test command | `python -m pytest -q`. |
| Coverage gate | Runs pytest under coverage, then enforces at least 90% for `aion/*`. A separate report covers `aion_core.py` and `aion_core (1).py` without a configured fail-under threshold. |
| Lint | `ruff check aion aion_core.py tests`. |
| Source security scan | `bandit -r aion/ tests/ aion_core.py "aion_core (1).py" -ll`. |

The local [`Makefile`](Makefile) defines `make ci` as `test`, `coverage`, `lint`, and `security`; it runs the corresponding pytest, coverage, Ruff, and Bandit checks. The GitHub workflow runs those checks on its Python matrix and includes the pip installation/setup steps.

The workflow is configured to run for pull requests. GitHub settings verified externally on 2026-12-21 show active repository Ruleset `30129689` applied only to `refs/heads/main`: PRs are required; GitHub Actions contexts `test (3.10)`, `test (3.11)`, and `test (3.12)` are required; force-push and branch deletion are blocked; bypass actors are none. No approving review is required (`required_approving_review_count: 0`), and PR branches are not required to be up to date. This is a point-in-time observation, not a durable guarantee; no protection is established for other refs. The ruleset owner and review cadence remain TBD. The latest AION Tests workflow on the then-current main commit [`1559510`](https://github.com/GuardrailEngine/AION/commit/1559510d94740d178f22646ea3e5c8edf7239a33) completed successfully for all three contexts on 2026-12-21 ([workflow run](https://github.com/GuardrailEngine/AION/actions/runs/50822601055)); that result applies only to the cited commit. The workflow does not declare a job/workflow `permissions:` block; effective token permissions depend on repository settings and are not established here.

## Tests and security checks

The repository's configured automated checks are:

1. The pytest suite (`python -m pytest -q`).
2. Coverage for the `aion/*` package with a 90% minimum; the report for the two Core files has no minimum gate in the checked-in command.
3. Ruff linting on the listed package, Core entry, and tests.
4. Bandit static analysis at low-and-above severity (`-ll`) over the listed Python paths.

These are the checks configured in the workflow. The successful GitHub Actions run on main described above applies only to its cited commit, not future runs. The README records a **dated v0.2.0 verification snapshot** from 2026-12-09: 265 passed, 1 skipped, and 90% configured coverage for `aion/*`. The README explicitly says those figures are not current-branch test results. The v0.2.0 release notes also record a historical successful `make ci`; neither historical v0.2.0 record substitutes for a run on a later candidate/commit.

AION is a Python repository. No CMake/C++ build configuration, CTest, or C/C++ sanitizer job was found in the checkout; these are not configured CI checks here. The workflow contains Bandit source scanning, but no dependency-vulnerability scanner such as `pip-audit` or Safety is configured. No dependency license review, CodeQL workflow, or automated SBOM generation is present in the checked-in CI configuration.

## Supply-chain and CI gaps

The following remain open documentation or control gaps based on the repository contents:

- **Resolved dependencies:** no lockfile or pinned hashes; transitive resolution and integrity verification are not recorded.
- **Registry provenance:** no explicit package index/mirror in the checked-in install configuration; effective runner-level pip settings are unknown.
- **Dependency vulnerability monitoring:** Bandit is a source scanner; no package vulnerability scan is configured.
- **Action pinning:** GitHub Actions use `v4`/`v5` tags rather than immutable commit SHAs.
- **Runner reproducibility:** `ubuntu-latest` is a moving runner label; the exact image used for a run is not pinned here.
- **SBOM and attestations:** no SBOM or build/release provenance attestation workflow is present in the checkout.
- **Merge enforcement:** Ruleset `30129689` was verified as active for `main` only on 2026-12-21 (details above); its owner and periodic review cadence remain TBD, settings may change, and no protection is established for other refs.
- **Ownership:** no named owner for dependency updates, CI maintenance, security triage, or merge-rule administration is identified in these files.

See [AION_RISK_REGISTER.md](AION_RISK_REGISTER.md) for tracked supply-chain and CI risks, and [AION_ASSET_INVENTORY.md](AION_ASSET_INVENTORY.md) for the wider repository inventory.
