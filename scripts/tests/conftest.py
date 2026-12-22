"""In-memory fakes of the Azure clients used by binmgr.

They implement only the methods binmgr calls, with the same semantics that matter
for correctness: unique (PartitionKey, RowKey), single-partition transactions of at
most 100 operations, ASCII-only blob metadata, and injectable failures.
"""
import types

import pytest
from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError


def _key(entity):
    return entity["PartitionKey"], entity["RowKey"]


class FakeTableClient:
    def __init__(self, entities=None):
        self.rows = {}
        for entity in entities or []:
            self.rows[_key(entity)] = dict(entity)
        self.fail_on = set()          # any of: "create", "update", "delete", "transaction"
        self.fail_after_transactions = None  # raise on the transaction after N successful ones
        self.transactions = 0
        self.row_counts = []          # len(rows) observed before each transaction

    # -- reads ---------------------------------------------------------------------
    def list_entities(self):
        return [dict(row) for row in self.rows.values()]

    # -- single operations ---------------------------------------------------------
    def create_entity(self, entity):
        self._maybe_fail("create")
        if _key(entity) in self.rows:
            raise ResourceExistsError(message="entity already exists")
        self.rows[_key(entity)] = dict(entity)

    def update_entity(self, entity, mode):
        self._maybe_fail("update")
        key = _key(entity)
        if key not in self.rows:
            raise ResourceNotFoundError(message="entity not found")
        self._write(entity, mode)

    def upsert_entity(self, entity, mode):
        self._write(entity, mode)

    def delete_entity(self, partition_key, row_key):
        self._maybe_fail("delete")
        self.rows.pop((partition_key, row_key), None)

    # -- transactions --------------------------------------------------------------
    def submit_transaction(self, operations):
        operations = list(operations)
        self._maybe_fail("transaction")
        if self.fail_after_transactions is not None and self.transactions >= self.fail_after_transactions:
            raise HttpResponseError(message="injected failure")
        assert 0 < len(operations) <= 100, "a transaction holds at most 100 operations"
        partitions = {op[1]["PartitionKey"] for op in operations}
        assert len(partitions) == 1, "a transaction must target a single PartitionKey"
        self.row_counts.append(len(self.rows))
        for op in operations:
            name, entity = op[0], op[1]
            if name == "upsert":
                self._write(entity, op[2]["mode"])
            elif name == "delete":
                self.rows.pop(_key(entity), None)
            elif name == "create":
                self.create_entity(entity)
            else:
                raise AssertionError("unknown operation %r" % name)
        self.transactions += 1
        return []

    # -- helpers -------------------------------------------------------------------
    def _write(self, entity, mode):
        key = _key(entity)
        mode_name = getattr(mode, "name", str(mode)).upper()
        if mode_name == "MERGE" and key in self.rows:
            merged = dict(self.rows[key])
            merged.update(entity)
            self.rows[key] = merged
        else:
            self.rows[key] = dict(entity)  # REPLACE: removed properties really disappear

    def _maybe_fail(self, what):
        if what in self.fail_on:
            raise HttpResponseError(message="injected %s failure" % what)


class FakeContainerClient:
    def __init__(self):
        self.blobs = {}  # name -> (bytes, metadata)
        self.fail_upload = False

    def upload_blob(self, name, data, metadata=None, overwrite=False):
        if self.fail_upload:
            raise HttpResponseError(message="injected upload failure")
        if name in self.blobs and not overwrite:
            raise ResourceExistsError(message="blob exists")
        for key, value in (metadata or {}).items():
            str(value).encode("ascii")  # Azure rejects non-ASCII metadata values
            assert str(value) != "", "empty metadata value %r (be safe: omit the key)" % key
        payload = data if isinstance(data, bytes) else data.encode("utf-8")
        self.blobs[name] = (payload, dict(metadata or {}))

    def list_blobs(self, name_starts_with=None, include=None):
        return [
            types.SimpleNamespace(name=name, metadata=dict(meta))
            for name, (_, meta) in sorted(self.blobs.items())
            if not name_starts_with or name.startswith(name_starts_with)
        ]

    def download_blob(self, name):
        data = self.blobs[name][0]
        return types.SimpleNamespace(readall=lambda: data)

    def get_blob_properties(self, name):
        return types.SimpleNamespace(metadata=dict(self.blobs[name][1]))


@pytest.fixture
def table():
    return FakeTableClient()


@pytest.fixture
def container():
    return FakeContainerClient()
