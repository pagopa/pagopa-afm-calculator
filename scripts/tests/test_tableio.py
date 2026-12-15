from azure.data.tables import UpdateMode

from binmgr import tableio
from conftest import FakeTableClient


def entity(pk, rk, **extra):
    base = {"PartitionKey": pk, "RowKey": rk}
    base.update(extra)
    return base


def test_batches_split_a_large_partition():
    ops = [tableio.upsert_op(entity("441794", str(i))) for i in range(362)]
    sizes = [len(batch) for batch in tableio.batch_operations(ops)]
    assert sizes == [100, 100, 100, 62]


def test_batches_never_mix_partitions():
    ops = [tableio.upsert_op(entity(pk, "1")) for pk in ("a", "b", "a", "c", "b")]
    batches = list(tableio.batch_operations(ops))
    assert len(batches) == 3
    for batch in batches:
        assert len({op[1]["PartitionKey"] for op in batch}) == 1


def test_batches_preserve_order_within_a_partition():
    ops = [tableio.upsert_op(entity("a", str(i))) for i in range(5)]
    (batch,) = list(tableio.batch_operations(ops))
    assert [op[1]["RowKey"] for op in batch] == ["0", "1", "2", "3", "4"]


def test_delete_op_carries_only_keys():
    op = tableio.delete_op(entity("a", "1", ABI="x"))
    assert op[0] == "delete" and op[1] == {"PartitionKey": "a", "RowKey": "1"}


def test_replace_upsert_removes_properties_that_disappeared():
    table = FakeTableClient([entity("a", "1", ABI="x", EXTRA="y")])
    count = tableio.apply_operations(table, [tableio.upsert_op(entity("a", "1", ABI="z"))])
    assert count == 1
    assert table.rows[("a", "1")] == entity("a", "1", ABI="z")


def test_apply_operations_handles_362_rows():
    table = FakeTableClient()
    ops = [tableio.upsert_op(entity("441794", str(i), ABI="1")) for i in range(362)]
    assert tableio.apply_operations(table, ops) == 362
    assert len(table.rows) == 362 and table.transactions == 4


def test_read_snapshot_keeps_empty_rowkey_does_not_invent_columns_and_sorts():
    table = FakeTableClient([
        entity("b", "1", ABI="x"),
        entity("a", "", ABI="y", **{"odata.etag": "e"}),
    ])
    snapshot = tableio.read_snapshot(table)
    assert [(r["PartitionKey"], r["RowKey"]) for r in snapshot] == [("a", ""), ("b", "1")]
    assert "PRODUCT_TYPE" not in snapshot[0]
    assert "odata.etag" not in snapshot[0]
    assert snapshot[0]["ABI"] == "y"
