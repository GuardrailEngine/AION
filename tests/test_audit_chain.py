from __future__ import annotations

import os
import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from aion.audit_chain import AuditChain, AuditChainError


def _connection(chain):
    return chain._connect()


def test_empty_and_appended_chain_verifies_canonical_hash_links(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    empty = chain.verify()
    assert empty.valid is True
    assert empty.reason == "ok"
    assert empty.checked_records == 0
    assert empty.head_index == 0

    first = chain.append({"event": "created", "unicode": "مرحبا"})
    second = chain.append({"event": "updated", "version": 2})
    verification = chain.verify()

    assert first.record_index == 1
    assert first.previous_hash == "0" * 64
    assert second.record_index == 2
    assert second.previous_hash == first.record_hash
    assert verification.valid is True
    assert verification.checked_records == 2
    assert verification.head_hash == second.record_hash
    assert [item.record for item in chain.records()] == [
        {"event": "created", "unicode": "مرحبا"},
        {"event": "updated", "version": 2},
    ]


def test_append_rejects_empty_non_dict_and_non_json_records(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    for invalid in ({}, [], None):
        with pytest.raises(AuditChainError, match="audit_record_must_be_a_non_empty_dict"):
            chain.append(invalid)
    with pytest.raises(AuditChainError, match="audit_record_not_canonical_json"):
        chain.append({"bad": object()})
    with pytest.raises(AuditChainError, match="audit_record_not_canonical_json"):
        chain.append({"bad": float("nan")})
    assert chain.verify().head_index == 0


def test_record_update_and_deletion_triggers_block_ordinary_mutation(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    chain.append({"event": "immutable"})
    connection = _connection(chain)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="audit_records_are_append_only"):
            connection.execute(
                "UPDATE aion_audit_chain_records SET record_json = '{}' WHERE record_index = 1"
            )
        with pytest.raises(sqlite3.IntegrityError, match="audit_records_are_append_only"):
            connection.execute("DELETE FROM aion_audit_chain_records WHERE record_index = 1")
    finally:
        connection.close()
    assert chain.verify().valid is True


def test_broken_index_is_detected(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    chain.append({"event": "one"})
    chain.append({"event": "two"})
    connection = _connection(chain)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_index = 3 WHERE record_index = 1"
        )
        connection.commit()
    finally:
        connection.close()

    verification = chain.verify()
    assert verification.valid is False
    assert verification.reason == "index_gap_or_reordering"
    assert verification.checked_records == 0


def test_deleting_middle_or_tail_record_is_detected(tmp_path):
    middle = AuditChain(tmp_path / "middle-delete.sqlite")
    for number in range(1, 4):
        middle.append({"event": f"{number}"})
    connection = _connection(middle)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_delete")
        connection.execute("DELETE FROM aion_audit_chain_records WHERE record_index = 2")
        connection.commit()
    finally:
        connection.close()
    assert middle.verify().reason == "index_gap_or_reordering"

    tail = AuditChain(tmp_path / "tail-delete.sqlite")
    tail.append({"event": "one"})
    tail.append({"event": "two"})
    connection = _connection(tail)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_delete")
        connection.execute("DELETE FROM aion_audit_chain_records WHERE record_index = 2")
        connection.commit()
    finally:
        connection.close()
    assert tail.verify().reason == "tail_record_missing"


def test_reordering_and_record_mutation_break_hash_verification(tmp_path):
    reordered = AuditChain(tmp_path / "reordered.sqlite")
    reordered.append({"event": "first"})
    reordered.append({"event": "second"})
    connection = _connection(reordered)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_index = 3 WHERE record_index = 1"
        )
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_index = 1 WHERE record_index = 2"
        )
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_index = 2 WHERE record_index = 3"
        )
        connection.commit()
    finally:
        connection.close()
    assert reordered.verify().reason == "previous_hash_mismatch"

    mutated = AuditChain(tmp_path / "mutated.sqlite")
    mutated.append({"event": "original"})
    connection = _connection(mutated)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_json = ? WHERE record_index = 1",
            ('{"event":"changed"}',),
        )
        connection.commit()
    finally:
        connection.close()
    assert mutated.verify().reason == "record_hash_mismatch"


def test_previous_link_and_stored_head_tampering_are_detected(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    chain.append({"event": "one"})
    chain.append({"event": "two"})
    connection = _connection(chain)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET previous_hash = ? WHERE record_index = 2",
            ("f" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    assert chain.verify().reason == "previous_hash_mismatch"

    head = AuditChain(tmp_path / "head.sqlite")
    head.append({"event": "head"})
    connection = _connection(head)
    try:
        connection.execute(
            "UPDATE aion_audit_chain_state SET head_hash = ? WHERE singleton = 1",
            ("f" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    assert head.verify().reason == "stored_head_mismatch"


def test_missing_invalid_and_behind_chain_state_are_detected(tmp_path):
    missing = AuditChain(tmp_path / "missing-state.sqlite")
    connection = _connection(missing)
    try:
        connection.execute("DELETE FROM aion_audit_chain_state WHERE singleton = 1")
        connection.commit()
    finally:
        connection.close()
    assert missing.verify().reason == "state_missing"

    invalid = AuditChain(tmp_path / "invalid-state.sqlite")
    connection = _connection(invalid)
    try:
        connection.execute(
            "UPDATE aion_audit_chain_state SET head_hash = ? WHERE singleton = 1",
            ("short",),
        )
        connection.commit()
    finally:
        connection.close()
    assert invalid.verify().reason == "state_invalid"

    behind = AuditChain(tmp_path / "behind-state.sqlite")
    behind.append({"event": "record"})
    connection = _connection(behind)
    try:
        connection.execute(
            "UPDATE aion_audit_chain_state SET head_index = 0, head_hash = ? WHERE singleton = 1",
            ("0" * 64,),
        )
        connection.commit()
    finally:
        connection.close()
    assert behind.verify().reason == "state_behind_records"


def test_invalid_json_shape_and_noncanonical_record_encoding_are_detected(tmp_path):
    for suffix, value, expected_reason in (
        ("invalid-json", "{", "record_json_invalid"),
        ("wrong-shape", "[]", "record_shape_invalid"),
        ("encoding", '{ "event" : "x" }', "record_encoding_changed"),
    ):
        chain = AuditChain(tmp_path / f"{suffix}.sqlite")
        chain.append({"event": "x"})
        connection = _connection(chain)
        try:
            connection.execute("DROP TRIGGER aion_audit_chain_no_update")
            connection.execute(
                "UPDATE aion_audit_chain_records SET record_json = ? WHERE record_index = 1",
                (value,),
            )
            connection.commit()
        finally:
            connection.close()
        verification = chain.verify()
        assert verification.valid is False
        assert verification.reason == expected_reason


def test_append_refuses_to_extend_a_broken_chain(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    chain.append({"event": "original"})
    connection = _connection(chain)
    try:
        connection.execute("DROP TRIGGER aion_audit_chain_no_update")
        connection.execute(
            "UPDATE aion_audit_chain_records SET record_hash = ? WHERE record_index = 1",
            ("f" * 64,),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(AuditChainError, match="audit_chain_record_hash_mismatch"):
        chain.append({"event": "must-not-append"})
    assert chain.verify().reason == "record_hash_mismatch"


def test_concurrent_appends_remain_contiguous_and_verifiable(tmp_path):
    chain = AuditChain(tmp_path / "audit.sqlite")
    with ThreadPoolExecutor(max_workers=6) as pool:
        records = list(pool.map(lambda number: chain.append({"number": number}), range(18)))

    assert len(records) == 18
    verification = chain.verify()
    assert verification.valid is True
    assert verification.checked_records == 18
    assert verification.head_index == 18
    assert [record.record_index for record in chain.records()] == list(range(1, 19))


def test_verification_during_concurrent_appends_uses_a_consistent_snapshot(tmp_path):
    chain = AuditChain(tmp_path / "concurrent-verify.sqlite")

    def append_records():
        for number in range(30):
            chain.append({"number": number})

    def verify_repeatedly():
        results = []
        for _ in range(30):
            results.append(chain.verify())
        return results

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer = pool.submit(append_records)
        verifier = pool.submit(verify_repeatedly)
        writer.result()
        verifications = verifier.result()

    assert all(result.valid for result in verifications)
    assert chain.verify().head_index == 30


def test_sqlite_head_update_failures_roll_back_appends(tmp_path):
    ignored = AuditChain(tmp_path / "ignored-head-update.sqlite")
    connection = _connection(ignored)
    try:
        connection.execute(
            "CREATE TRIGGER ignore_head_update BEFORE UPDATE ON aion_audit_chain_state "
            "BEGIN SELECT RAISE(IGNORE); END"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(AuditChainError, match="audit_chain_head_update_conflict"):
        ignored.append({"event": "not-committed"})
    assert ignored.verify().head_index == 0

    aborted = AuditChain(tmp_path / "aborted-head-update.sqlite")
    connection = _connection(aborted)
    try:
        connection.execute(
            "CREATE TRIGGER abort_head_update BEFORE UPDATE ON aion_audit_chain_state "
            "BEGIN SELECT RAISE(ABORT, 'forced_head_failure'); END"
        )
        connection.commit()
    finally:
        connection.close()
    with pytest.raises(sqlite3.IntegrityError, match="forced_head_failure"):
        aborted.append({"event": "rolled-back"})
    assert aborted.verify().head_index == 0


def test_audit_chain_rejects_in_memory_database(tmp_path):
    with pytest.raises(ValueError, match="file-backed"):
        AuditChain(":memory:")


def test_audit_database_creation_and_reopens_are_private_before_sqlite_use(
    tmp_path, monkeypatch
):
    database_path = tmp_path / "private-audit.sqlite"
    canonical_path = str(database_path.resolve(strict=False))
    real_open = os.open
    creation_observations = []

    def observe_open(path, flags, *args, **kwargs):
        descriptor = real_open(path, flags, *args, **kwargs)
        if os.fspath(path) == canonical_path and flags & os.O_CREAT:
            mode_argument = args[0] if args else kwargs.get("mode")
            creation_observations.append(
                (flags, mode_argument, stat.S_IMODE(os.fstat(descriptor).st_mode))
            )
        return descriptor

    monkeypatch.setattr(os, "open", observe_open)
    real_connect = sqlite3.connect
    modes_at_sqlite_connect = []

    def observe_sqlite_connect(database, *args, **kwargs):
        database_value = os.fspath(database)
        assert database_value.startswith("file:/proc/self/fd/")
        descriptor = int(database_value.split("/proc/self/fd/", 1)[1].split("?", 1)[0])
        modes_at_sqlite_connect.append(stat.S_IMODE(os.fstat(descriptor).st_mode))
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", observe_sqlite_connect)
    previous_umask = os.umask(0o022)
    try:
        chain = AuditChain(database_path)
    finally:
        os.umask(previous_umask)
    database = chain.database_path
    assert creation_observations
    create_flags, requested_mode, observed_mode = creation_observations[0]
    assert create_flags & os.O_CREAT
    assert create_flags & os.O_EXCL
    assert requested_mode == 0o600
    assert observed_mode == 0o600
    assert stat.S_IMODE(os.stat(database).st_mode) == 0o600

    os.chmod(database, 0o644)
    assert chain.verify().valid is True
    assert stat.S_IMODE(os.stat(database).st_mode) == 0o600
    os.chmod(database, 0o644)
    AuditChain(database)
    assert stat.S_IMODE(os.stat(database).st_mode) == 0o600
    assert len(modes_at_sqlite_connect) >= 3
    assert all(mode == 0o600 for mode in modes_at_sqlite_connect)
