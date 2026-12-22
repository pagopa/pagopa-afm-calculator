"""Backups of the BIN table, stored as CSV blobs with searchable metadata.

Blob name:  ``<table>/<YYYYMMDDTHHMMSSZ>_<operation>.csv``  (UTC)
The timestamp lives in the name so backups can be listed/filtered by date even if the
metadata is missing; the metadata adds the human information (label, row count, ...).
"""
import csv
import hashlib
import getpass
import io
import re
from dataclasses import dataclass
from datetime import datetime, time, timezone
from collections.abc import Sequence
from typing import Optional
from urllib.parse import quote, unquote


from . import __version__
from .model import KEY_COLUMNS, Finding, entity_key, normalize_entity
from .tableio import read_snapshot

OPERATIONS = ("add", "add-update", "migrate", "manual", "pre-restore")

_NAME_RE = re.compile(r"^(?P<table>[^/]+)/(?P<ts>\d{8}T\d{6}Z)_(?P<op>[a-z-]+)\.csv$")
_TS_FORMAT = "%Y%m%dT%H%M%SZ"


class BackupError(Exception):
    """A backup could not be created, found or read.

    ``code`` (e.g. ``RST-E03``) is set for the failures that are checks of ``restore``.
    """

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        self.code = code


class BackupIntegrityError(BackupError):
    """The downloaded backup does not match the checksum/row count stored at creation."""


@dataclass
class BackupInfo:
    blob_name: str
    created_utc: datetime
    operation: str
    label: str = ""
    row_count: Optional[int] = None
    sha256: Optional[str] = None
    created_by: Optional[str] = None
    source_table: Optional[str] = None
    source_file: str = ""


# --------------------------------------------------------------------------- CSV format
def serialize_rows(rows: Sequence[dict]) -> bytes:
    """Serialize rows to a UTF-8 CSV.

    Header: PartitionKey, RowKey, then every other property found, sorted. Rows are sorted
    by key so that the same table content always yields the same bytes (and sha256).
    Missing properties become empty cells.
    """
    extra = sorted({name for row in rows for name in row} - set(KEY_COLUMNS))
    header = list(KEY_COLUMNS) + extra
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in sorted(rows, key=entity_key):
        writer.writerow([row.get(name, "") for name in header])
    return buffer.getvalue().encode("utf-8")


def parse_rows(data: bytes) -> list[dict]:
    """Parse a backup CSV into normalised rows (every schema column present, ``""`` if empty)."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise BackupError("Backup is not valid UTF-8: %s" % error, "RST-E03")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    if not reader.fieldnames or any(key not in reader.fieldnames for key in KEY_COLUMNS):
        raise BackupError("Backup header must contain PartitionKey and RowKey", "RST-E03")
    rows, seen = [], set()
    for line in reader:
        row = normalize_entity({name: (value if value is not None else "") for name, value in line.items() if name})
        key = entity_key(row)
        if key in seen:
            # Azure never produces duplicate keys, so the file was altered: refuse it.
            raise BackupError("Duplicate (PartitionKey, RowKey) in backup: %r" % (key,), "RST-E03")
        seen.add(key)
        rows.append(row)
    return rows


# --------------------------------------------------------------------------- naming
def blob_name(table_name: str, created_utc: datetime, operation: str) -> str:
    return "%s/%s_%s.csv" % (table_name, created_utc.astimezone(timezone.utc).strftime(_TS_FORMAT), operation)


def parse_blob_name(name: str) -> tuple[str, datetime, str]:
    match = _NAME_RE.match(name)
    if not match:
        raise BackupError("Unrecognised backup blob name: %r" % name)
    created = datetime.strptime(match.group("ts"), _TS_FORMAT).replace(tzinfo=timezone.utc)
    return match.group("table"), created, match.group("op")


# --------------------------------------------------------------------------- create
def _current_user() -> str:
    """OS user name for the metadata. Minimal containers may have no passwd entry for the uid
    and ``getpass.getuser`` then raises: that must never prevent a backup (and hence a write)."""
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def create_backup(table_client, container_client, table_name: str, operation: str,
                  label: str = "", now: Optional[datetime] = None,
                  source_file: str = "") -> BackupInfo:
    """Snapshot the table and upload it. Raises ``BackupError`` on ANY failure.

    Callers must treat an exception as "do not write to the table": a write without a
    stored backup is never allowed.
    """
    if operation not in OPERATIONS:
        raise BackupError("Unknown backup operation %r" % operation)
    created = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    try:
        rows = read_snapshot(table_client)
        data = serialize_rows(rows)
        digest = hashlib.sha256(data).hexdigest()
        name = blob_name(table_name, created, operation)
        # Blob metadata must be ASCII, hence the percent-encoding of free text.
        user = _current_user()
        metadata = {
            "operation": operation,
            "row_count": str(len(rows)),
            "sha256": digest,
            "created_by": quote(user, safe=""),
            "tool_version": __version__,
            "source_table": table_name,
            "created_utc": created.isoformat(),
        }
        if label:
            # An empty metadata value is not guaranteed to be accepted by the Blob service:
            # when there is no label the key is simply omitted (listing defaults it to "").
            metadata["label"] = quote(label, safe="")
        if source_file:
            metadata["source_file"] = quote(source_file, safe="")
        container_client.upload_blob(name, data, metadata=metadata, overwrite=False)
    except BackupError:
        raise
    except Exception as error:
        raise BackupError("Backup failed: %s" % error)
    return BackupInfo(name, created, operation, label, len(rows), digest, user, table_name, source_file)


# --------------------------------------------------------------------------- list
def _info_from_blob(blob) -> Optional[BackupInfo]:
    try:
        _, created, operation = parse_blob_name(blob.name)
    except BackupError:
        return None  # foreign blob in the container: ignore
    meta = blob.metadata or {}
    row_count = meta.get("row_count")
    return BackupInfo(
        blob_name=blob.name,
        created_utc=created,
        operation=operation,
        label=unquote(meta.get("label", "")),
        row_count=int(row_count) if row_count and row_count.isdigit() else None,
        sha256=meta.get("sha256"),
        created_by=unquote(meta["created_by"]) if "created_by" in meta else None,
        source_table=meta.get("source_table"),
        source_file=unquote(meta.get("source_file", "")),
    )


def list_backups(container_client, table_name: str, start: Optional[datetime] = None,
                 end: Optional[datetime] = None) -> list[BackupInfo]:
    """Backups of ``table_name`` in ascending time order, optionally within [start, end].

    Filtering uses the timestamp in the blob name (always present). The number of
    backups is small, so listing the prefix and filtering client-side is enough.
    """
    result = []
    for blob in container_client.list_blobs(name_starts_with=table_name + "/", include=["metadata"]):
        info = _info_from_blob(blob)
        if info is None:
            continue
        if start and info.created_utc < start:
            continue
        if end and info.created_utc > end:
            continue
        result.append(info)
    return sorted(result, key=lambda b: b.created_utc)


# --------------------------------------------------------------------------- download
def download_backup(container_client, info: BackupInfo) -> tuple[list[dict], list[Finding]]:
    """Download, verify and parse a backup.

    sha256 / row count are compared with the values stored in the metadata at creation:
    a mismatch (truncated, corrupted or hand-edited file) raises ``BackupIntegrityError``.
    If the metadata is missing (e.g. blob uploaded by hand) the check is skipped with a warning.
    """
    try:
        data = container_client.download_blob(info.blob_name).readall()
    except Exception as error:
        raise BackupError("Cannot download %s: %s" % (info.blob_name, error), "RST-E03")
    findings: list[Finding] = []
    if info.sha256 is not None and hashlib.sha256(data).hexdigest() != info.sha256:
        raise BackupIntegrityError(
            "sha256 mismatch for %s: the file was modified or corrupted" % info.blob_name, "RST-E02")
    rows = parse_rows(data)
    if info.row_count is not None and len(rows) != info.row_count:
        raise BackupIntegrityError(
            "row count mismatch for %s: file has %d rows, metadata says %d" % (info.blob_name, len(rows), info.row_count),
            "RST-E02")
    if info.sha256 is None or info.row_count is None:
        findings.append(Finding("warning", None, "Backup has no integrity metadata (sha256/row_count): check skipped", "RST-W02"))
    return rows, findings


def parse_when(text: str, end_of_day: bool = False) -> datetime:
    """Parse an ISO 8601 date/time. Naive values are UTC; a date-only value with
    ``end_of_day`` means the last instant of that day (so ``--to 2026-12-10`` includes it)."""
    value = text.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            day = datetime.strptime(value, "%Y-%m-%d").date()
            return datetime.combine(day, time.max if end_of_day else time.min, tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        raise BackupError("Cannot parse date/time %r (use ISO 8601, e.g. 2026-12-10T18:30)" % text)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def get_container_client(connection_string: str, container_name: str):
    """Blob container client; the container MUST already exist.

    Infrastructure is managed elsewhere (Terraform), so this tool never creates containers:
    a missing one is reported as an error before anything is read or written.
    """
    from azure.core.exceptions import ResourceNotFoundError
    from azure.storage.blob import BlobServiceClient

    client = BlobServiceClient.from_connection_string(connection_string).get_container_client(container_name)
    try:
        client.get_container_properties()
    except ResourceNotFoundError:
        raise BackupError(
            "Backup container %r does not exist in this storage account. It is created by the infrastructure "
            "(Terraform), not by this tool: check the environment and the connection string, or ask for it "
            "to be provisioned." % container_name)
    return client
