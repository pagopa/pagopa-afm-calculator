"""Reading the table and writing to it in Azure-compatible batches."""
from collections import OrderedDict
from collections.abc import Iterator

from azure.data.tables import UpdateMode

from .model import KEY_COLUMNS, entity_key, is_property

# Azure Table Storage limits a transaction to 100 operations on ONE PartitionKey.
MAX_BATCH_SIZE = 100


def read_snapshot(table_client) -> list[dict]:
    """Read the whole table into memory, sorted by (PartitionKey, RowKey).

    Values are stringified and system metadata is dropped, but missing properties are
    deliberately NOT filled in: a row that lacks a schema column must stay visibly
    incomplete so that a restore can detect and repair it.
    """
    rows = []
    for entity in table_client.list_entities():
        row = {name: str(value) for name, value in entity.items() if is_property(name) and value is not None}
        for key in KEY_COLUMNS:
            row.setdefault(key, "")
        rows.append(row)
    rows.sort(key=entity_key)
    return rows


def upsert_op(entity: dict) -> tuple:
    """Transaction operation that writes ``entity`` in REPLACE mode.

    REPLACE (not MERGE) so that a property absent from ``entity`` really disappears.
    """
    return ("upsert", entity, {"mode": UpdateMode.REPLACE})


def delete_op(entity: dict) -> tuple:
    """Transaction operation that deletes the row identified by the entity's keys."""
    return ("delete", {"PartitionKey": entity["PartitionKey"], "RowKey": entity["RowKey"]})


def batch_operations(ops: list[tuple]) -> Iterator[list[tuple]]:
    """Group operations by PartitionKey and yield chunks of at most 100.

    Order is preserved inside each partition; partitions are emitted in order of first
    appearance. Operations on different rows are independent, so reordering between
    partitions is safe.
    """
    by_partition: "OrderedDict[str, list[tuple]]" = OrderedDict()
    for op in ops:
        by_partition.setdefault(op[1]["PartitionKey"], []).append(op)
    for partition_ops in by_partition.values():
        for start in range(0, len(partition_ops), MAX_BATCH_SIZE):
            yield partition_ops[start:start + MAX_BATCH_SIZE]


def apply_operations(table_client, ops: list[tuple]) -> int:
    """Submit ``ops`` in batches; return how many operations were applied."""
    applied = 0
    for batch in batch_operations(ops):
        table_client.submit_transaction(batch)
        applied += len(batch)
    return applied
