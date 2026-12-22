from datetime import datetime, timezone

import pytest

from binmgr import backup
from conftest import FakeContainerClient, FakeTableClient

TABLE = "pagopapweuafmsaissuerrangetable"


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def entity(pk, rk, **extra):
    base = {"PartitionKey": pk, "RowKey": rk, "ABI": "01030"}
    base.update(extra)
    return base


def test_round_trip_with_heterogeneous_columns_and_empty_rowkey():
    rows = [entity("b", "2", EXTRA="x"), entity("a", "", PRODUCT_TYPE="1")]
    parsed = backup.parse_rows(backup.serialize_rows(rows))
    assert [(r["PartitionKey"], r["RowKey"]) for r in parsed] == [("a", ""), ("b", "2")]
    assert parsed[0]["PRODUCT_TYPE"] == "1" and parsed[0].get("EXTRA", "") == ""
    assert parsed[1]["EXTRA"] == "x" and parsed[1]["PRODUCT_TYPE"] == ""


def test_empty_table_is_a_header_only_file():
    data = backup.serialize_rows([])
    assert data == b"PartitionKey,RowKey\n"
    assert backup.parse_rows(data) == []


def test_identical_content_gives_identical_bytes():
    a = [entity("a", "1"), entity("b", "1")]
    assert backup.serialize_rows(a) == backup.serialize_rows(list(reversed(a)))


def test_parse_rejects_missing_key_columns_and_duplicate_keys():
    with pytest.raises(backup.BackupError):
        backup.parse_rows(b"ABI\n1\n")
    with pytest.raises(backup.BackupError):
        backup.parse_rows(b"PartitionKey,RowKey,ABI\na,1,x\na,1,y\n")


def test_blob_name_round_trip():
    name = backup.blob_name(TABLE, utc(2026, 12, 9, 10, 14, 51), "add")
    assert name == TABLE + "/20261209T101451Z_add.csv"
    assert backup.parse_blob_name(name) == (TABLE, utc(2026, 12, 9, 10, 14, 51), "add")
    with pytest.raises(backup.BackupError):
        backup.parse_blob_name("garbage.csv")


def test_create_backup_stores_metadata_and_label_round_trips():
    table = FakeTableClient([entity("a", "1"), entity("b", "1")])
    container = FakeContainerClient()
    label = 'Unicredit è ; "x"'
    source_file = "tabella è.xlsx"
    info = backup.create_backup(table, container, TABLE, "add", label, now=utc(2026, 12, 9, 10, 0, 0),
                                source_file=source_file)
    assert info.row_count == 2 and info.operation == "add"
    metadata = container.blobs[info.blob_name][1]
    assert metadata["row_count"] == "2" and metadata["operation"] == "add"
    assert metadata["source_file"] == "tabella%20%C3%A8.xlsx"
    assert len(metadata["sha256"]) == 64 and "created_by" in metadata
    listed = backup.list_backups(container, TABLE)
    assert [b.label for b in listed] == [label]
    assert listed[0].row_count == 2 and listed[0].source_table == TABLE
    assert listed[0].source_file == source_file


def test_create_backup_of_empty_table_works():
    container = FakeContainerClient()
    info = backup.create_backup(FakeTableClient(), container, TABLE, "manual", now=utc(2026, 12, 9, 10, 0, 0))
    assert info.row_count == 0 and container.blobs[info.blob_name][0] == b"PartitionKey,RowKey\n"


def test_upload_failure_raises_backup_error():
    container = FakeContainerClient()
    container.fail_upload = True
    with pytest.raises(backup.BackupError):
        backup.create_backup(FakeTableClient([entity("a", "1")]), container, TABLE, "add")


def test_unknown_operation_is_rejected():
    with pytest.raises(backup.BackupError):
        backup.create_backup(FakeTableClient(), FakeContainerClient(), TABLE, "nonsense")


def make_backups(container):
    table = FakeTableClient([entity("a", "1")])
    for when in [(2026, 12, 9, 10, 0, 0), (2026, 12, 10, 23, 0, 0), (2026, 12, 11, 0, 0, 0)]:
        backup.create_backup(table, container, TABLE, "manual", now=utc(*when))


def test_list_filters_by_range_and_date_only_end_includes_whole_day():
    container = FakeContainerClient()
    make_backups(container)
    end = backup.parse_when("2026-12-10", end_of_day=True)
    names = [b.created_utc for b in backup.list_backups(container, TABLE, end=end)]
    assert names == [utc(2026, 12, 9, 10), utc(2026, 12, 10, 23)]
    start = backup.parse_when("2026-12-10")
    assert len(backup.list_backups(container, TABLE, start=start)) == 2


def test_list_includes_blobs_without_metadata():
    container = FakeContainerClient()
    container.upload_blob(TABLE + "/20261201T000000Z_manual.csv", b"PartitionKey,RowKey\n")
    (info,) = backup.list_backups(container, TABLE)
    assert info.row_count is None and info.label == ""


def test_download_verifies_integrity():
    container = FakeContainerClient()
    table = FakeTableClient([entity("a", "1"), entity("b", "1")])
    info = backup.create_backup(table, container, TABLE, "manual", now=utc(2026, 12, 9, 10))
    rows, findings = backup.download_backup(container, backup.list_backups(container, TABLE)[0])
    assert len(rows) == 2 and findings == []
    data, meta = container.blobs[info.blob_name]
    container.blobs[info.blob_name] = (data.replace(b"01030", b"99999"), meta)
    with pytest.raises(backup.BackupIntegrityError):
        backup.download_backup(container, backup.list_backups(container, TABLE)[0])


def test_download_detects_row_count_mismatch():
    container = FakeContainerClient()
    table = FakeTableClient([entity("a", "1"), entity("b", "1")])
    info = backup.create_backup(table, container, TABLE, "manual", now=utc(2026, 12, 9, 10))
    data, meta = container.blobs[info.blob_name]
    meta = dict(meta, row_count="5")
    container.blobs[info.blob_name] = (data, meta)
    with pytest.raises(backup.BackupIntegrityError):
        backup.download_backup(container, backup.list_backups(container, TABLE)[0])


def test_download_without_metadata_warns_and_returns_rows():
    container = FakeContainerClient()
    name = TABLE + "/20261201T000000Z_manual.csv"
    container.upload_blob(name, backup.serialize_rows([entity("a", "1")]))
    (info,) = backup.list_backups(container, TABLE)
    rows, findings = backup.download_backup(container, info)
    assert len(rows) == 1 and [f.level for f in findings] == ["warning"]


def test_parse_when():
    assert backup.parse_when("2026-12-10T10:00") == utc(2026, 12, 10, 10)
    assert backup.parse_when("2026-12-10T10:00:00Z") == utc(2026, 12, 10, 10)
    assert backup.parse_when("2026-12-10T12:00:00+02:00") == utc(2026, 12, 10, 10)
    assert backup.parse_when("2026-12-10") == utc(2026, 12, 10)
    assert backup.parse_when("2026-12-10", end_of_day=True).hour == 23
    with pytest.raises(backup.BackupError):
        backup.parse_when("yesterday")


def test_missing_optional_metadata_is_omitted():
    container = FakeContainerClient()
    info = backup.create_backup(FakeTableClient([entity("a", "1")]), container, TABLE, "manual")
    assert "label" not in container.blobs[info.blob_name][1]
    assert "source_file" not in container.blobs[info.blob_name][1]
    assert backup.list_backups(container, TABLE)[0].label == ""
    assert backup.list_backups(container, TABLE)[0].source_file == ""


def test_backup_still_works_when_the_os_user_cannot_be_determined(monkeypatch):
    import getpass

    def boom():
        raise KeyError("uid not found")

    monkeypatch.setattr(getpass, "getuser", boom)
    container = FakeContainerClient()
    info = backup.create_backup(FakeTableClient([entity("a", "1")]), container, TABLE, "manual")
    assert info.created_by == "unknown"
    assert backup.list_backups(container, TABLE)[0].created_by == "unknown"


# --------------------------------------------------------------------------- container must already exist
class _FakeBlobService:
    """Stands in for BlobServiceClient: records whether anyone tried to create the container."""

    def __init__(self, exists):
        self.exists, self.created = exists, False
        service = self

        class _Container:
            def get_container_properties(self):
                if not service.exists:
                    from azure.core.exceptions import ResourceNotFoundError
                    raise ResourceNotFoundError(message="ContainerNotFound")
                return object()

            def create_container(self):
                service.created = True

        self._container = _Container()

    def get_container_client(self, name):
        return self._container


def _patch_blob_service(monkeypatch, service):
    import azure.storage.blob as blob_module
    monkeypatch.setattr(blob_module.BlobServiceClient, "from_connection_string",
                        staticmethod(lambda connection_string: service))


def test_get_container_client_returns_the_existing_container(monkeypatch):
    service = _FakeBlobService(exists=True)
    _patch_blob_service(monkeypatch, service)
    assert backup.get_container_client("cs", "bin-table-backups") is service._container
    assert service.created is False


def test_get_container_client_fails_when_the_container_is_missing_and_never_creates_it(monkeypatch):
    service = _FakeBlobService(exists=False)
    _patch_blob_service(monkeypatch, service)
    with pytest.raises(backup.BackupError) as error:
        backup.get_container_client("cs", "bin-table-backups")
    assert "bin-table-backups" in str(error.value) and "does not exist" in str(error.value)
    assert service.created is False


def test_backup_errors_carry_the_restore_codes():
    for data in (b"ABI\n1\n", b"PartitionKey,RowKey,ABI\na,1,x\na,1,y\n", b"\xff\xfe"):
        with pytest.raises(backup.BackupError) as error:
            backup.parse_rows(data)
        assert error.value.code == "RST-E03"
    container = FakeContainerClient()
    table = FakeTableClient([entity("a", "1")])
    info = backup.create_backup(table, container, TABLE, "manual", now=utc(2026, 12, 9, 10))
    data, meta = container.blobs[info.blob_name]
    container.blobs[info.blob_name] = (data.replace(b"01030", b"99999"), meta)
    with pytest.raises(backup.BackupIntegrityError) as tampered:
        backup.download_backup(container, backup.list_backups(container, TABLE)[0])
    assert tampered.value.code == "RST-E02"
    container.blobs[info.blob_name] = (data, dict(meta, row_count="5"))
    with pytest.raises(backup.BackupIntegrityError) as counted:
        backup.download_backup(container, backup.list_backups(container, TABLE)[0])
    assert counted.value.code == "RST-E02"


def test_missing_integrity_metadata_warning_has_its_code():
    container = FakeContainerClient()
    container.upload_blob(TABLE + "/20261201T000000Z_manual.csv", backup.serialize_rows([entity("a", "1")]))
    (info,) = backup.list_backups(container, TABLE)
    _, findings = backup.download_backup(container, info)
    assert [f.code for f in findings] == ["RST-W02"]
