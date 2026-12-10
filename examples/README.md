# AION proof examples

Run these commands from the repository root with the project's Python dependencies installed (for example, `python -m pip install -r requirements.txt`):

```sh
python examples/outbox_duplicate_handling.py
python examples/durable_confirmation_recovery.py
python examples/audit_tamper_fails_closed.py
```

Each example creates synthetic records in temporary, file-backed SQLite databases, checks its expected result, and removes the temporary files on exit. `I ran it` means the example's assertions passed; `I did not run it` means an unexpected failure occurred and the process exits nonzero.

The outbox example simulates a destination that commits but loses its acknowledgement; it is not a live broker or an end-to-end signed-approval test. The confirmation example uses a fresh Python subprocess to simulate recovery after a process restart; it does not force an operating-system crash or power loss. The audit example alters its test database after dropping the ordinary append-only trigger; it demonstrates detection and append refusal, not resistance to a privileged rewrite of the complete database and stored head. None of these examples establishes general production readiness.
