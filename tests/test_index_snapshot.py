"""Index snapshot equivalence and read-only database handling."""

import sqlite3
from contextlib import closing

import pytest

from codegraph.index_maintenance import check_index_consistency
from codegraph.index_snapshot import IndexSnapshot, diff_index_snapshots, snapshot_index


def test_duplicate_rows_matter_even_when_row_counts_match():
    a, b = ("caller", "a"), ("caller", "b")
    left = IndexSnapshot({"callees": [a, a, b]})
    right = IndexSnapshot({"callees": [a, b, b]})
    assert diff_index_snapshots(left, right) == {
        "callees": {"only_in_delta": [a], "only_in_full": [b]}
    }


def test_row_order_independent_with_repeated_rows():
    left = IndexSnapshot({"callers": [(1,), (2,), (1,)]})
    right = IndexSnapshot({"callers": [(1,), (1,), (2,)]})
    assert diff_index_snapshots(left, right) == {}


def test_diff_does_linear_work_for_one_changed_row():
    class Row(tuple):
        hashes = 0

        def __hash__(self):
            Row.hashes += 1
            return super().__hash__()

    rows = [Row([i]) for i in range(200)]
    left = IndexSnapshot({"nodes": rows})
    right = IndexSnapshot({"nodes": rows[:-1]})
    assert diff_index_snapshots(left, right)["nodes"]["only_in_delta"] == [(199,)]
    assert Row.hashes < 20 * len(rows)


def test_missing_index_does_not_create_database(tmp_path):
    assert snapshot_index(tmp_path) == IndexSnapshot()
    assert check_index_consistency(tmp_path)[0].table == "all"
    assert not (tmp_path / ".codegraph/index/codegraph.db").exists()


def test_wrong_schema_is_rejected_and_connection_released(tmp_path):
    path = tmp_path / ".codegraph/index/codegraph.db"
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript(
            "CREATE TABLE schema_version(version); INSERT INTO schema_version VALUES (-1);"
        )
    with pytest.raises(ValueError, match="schema version mismatch"):
        snapshot_index(tmp_path)
    assert check_index_consistency(tmp_path)[0].table == "schema"
    path.unlink()


def test_read_index_keeps_one_snapshot_across_a_concurrent_commit(tmp_path):
    from codegraph.index_connection import SCHEMA_VERSION, _connect, read_index

    path = tmp_path / ".codegraph/index/codegraph.db"
    with closing(_connect(path)) as writer:
        writer.execute("CREATE TABLE schema_version(version)")
        writer.execute("INSERT INTO schema_version VALUES (?)", (SCHEMA_VERSION,))
        writer.execute("CREATE TABLE example(value)")
        writer.commit()
        with read_index(tmp_path) as reader:
            writer.execute("INSERT INTO example VALUES (42)")
            writer.commit()
            assert reader.execute("SELECT value FROM example").fetchall() == []
        with read_index(tmp_path) as reader:
            assert reader.execute("SELECT value FROM example").fetchone()[0] == 42
