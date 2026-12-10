from __future__ import annotations

import tempfile
from pathlib import Path

from aion.audit_chain import AuditChain

_TEMPORARY_DIRECTORIES: list[tempfile.TemporaryDirectory[str]] = []


def new_audit_chain() -> AuditChain:
    """Return a real file-backed chain whose directory lives through the test run."""
    directory = tempfile.TemporaryDirectory(prefix="aion-test-audit-")
    _TEMPORARY_DIRECTORIES.append(directory)
    return AuditChain(Path(directory.name) / "execution-audit.sqlite")
