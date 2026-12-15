"""Pure helpers that describe what a BIN-table row is and how ranges behave.

Nothing here touches Azure or the file system, so everything is trivially testable.
"""
from dataclasses import dataclass
from collections.abc import Mapping
from typing import Optional

RANGE_LENGTH = 19
# afm-calculator maps LOW_RANGE / HIGH_RANGE to a Java ``Long`` and compares NUMBERS, not strings.
# A single value above Long.MAX_VALUE makes the calculator unable to load the whole table.
LONG_MAX = 9223372036854775807

# Properties every row must carry as a string (empty string when there is no value):
# the AFM application fails on a missing/null property.
SCHEMA_COLUMNS = (
    "ABI",
    "CIRCUIT",
    "HIGH_RANGE",
    "ISSUER_ID",
    "LOW_RANGE",
    "PRODUCT_CATEGORY",
    "PRODUCT_TYPE",
    "PRODUCT_CODE",
)

KEY_COLUMNS = ("PartitionKey", "RowKey")


def pad_bin(bin_: str) -> str:
    """Pad a card BIN to 19 chars on the right with zeros.

    Same as ``StringUtils.rightPad(bin, 19, '0')`` in CalculatorService.getIssuersByBIN: AFM only
    knows the first (up to) 6 digits of a card and pads them so they land in the 19-digit range space.
    """
    return bin_.ljust(RANGE_LENGTH, "0")


def pad_low(value: str) -> str:
    """Pad a LOW_RANGE with zeros: the smallest 19-digit number starting with ``value``."""
    return value.ljust(RANGE_LENGTH, "0")


def pad_high(value: str) -> str:
    """Pad a HIGH_RANGE with nines: the largest 19-digit number starting with ``value``."""
    return value.ljust(RANGE_LENGTH, "9")


def columns_more_precise_than_bin(bin_: str, low: str, high: str) -> list[str]:
    """Names of the ranges (``LOW_RANGE`` / ``HIGH_RANGE``) that are more precise than the BIN.

    AFM only knows the first ``len(bin_)`` digits of a card and pads the rest with zeros, so
    everything after position ``len(bin_)`` of a 19-char range must be padding: only ``0`` in the
    low one, only ``9`` in the high one. Looking at that tail, instead of counting digits without
    trailing zeros/nines, keeps the BINs that themselves end with 0 or 9 valid.
    """
    wrong = []
    if low[len(bin_):].strip("0"):
        wrong.append("LOW_RANGE")
    if high[len(bin_):].strip("9"):
        wrong.append("HIGH_RANGE")
    return wrong


def is_property(name: str) -> bool:
    # Azure adds system metadata ("odata.*", "Timestamp", "etag") that is not table data.
    lowered = name.lower()
    return not (lowered.startswith("odata") or lowered in ("timestamp", "etag"))


def normalize_entity(entity: Mapping) -> dict:
    """Return a plain ``dict[str, str]`` with every schema column present.

    * values are converted to ``str``;
    * system keys are dropped;
    * missing schema columns become ``""`` (never null);
    * ``PartitionKey`` / ``RowKey`` are always kept, even when empty (the production
      table has a row with an empty RowKey).
    """
    result = {name: str(value) for name, value in entity.items() if is_property(name) and value is not None}
    for name in KEY_COLUMNS + SCHEMA_COLUMNS:
        result.setdefault(name, "")
    return result


def entity_key(entity: Mapping) -> tuple[str, str]:
    """Identity of a row. ``PartitionKey`` alone is NOT unique (a BIN can have many rows)."""
    return entity.get("PartitionKey", ""), entity.get("RowKey", "")


def to_number(value) -> Optional[int]:
    """Digits-only text -> int (leading zeros allowed, like ``Long.parseLong``), else ``None``."""
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isascii() and text.isdigit() else None


def fits_in_long(value) -> bool:
    """True if ``value`` is a number that a Java ``long`` can hold (<= 9223372036854775807)."""
    number = to_number(value)
    return number is not None and number <= LONG_MAX


def range_contains(entity: Mapping, padded_bin: str) -> bool:
    """True if ``LOW_RANGE <= padded_bin <= HIGH_RANGE`` compared as NUMBERS.

    Mirrors ``el.getLowRange() <= paddedBin && el.getHighRange() >= paddedBin`` on Java longs.
    With 19-digit values numeric and text order coincide, but legacy rows with shorter or
    zero-led values do not; an unparseable range simply never matches here.
    """
    low, high, number = to_number(entity.get("LOW_RANGE")), to_number(entity.get("HIGH_RANGE")), to_number(padded_bin)
    return None not in (low, high, number) and low <= number <= high


def ranges_overlap(a: Mapping, b: Mapping) -> bool:
    """True if the numeric intervals [LOW_RANGE, HIGH_RANGE] of the two rows intersect."""
    a_low, a_high = to_number(a.get("LOW_RANGE")), to_number(a.get("HIGH_RANGE"))
    b_low, b_high = to_number(b.get("LOW_RANGE")), to_number(b.get("HIGH_RANGE"))
    return None not in (a_low, a_high, b_low, b_high) and a_low <= b_high and b_low <= a_high


@dataclass
class Finding:
    """A validation/report message. ``level`` is one of: error, warning, info.

    ``row`` is the spreadsheet/CSV line number (header = 1) when the message refers
    to an input row, otherwise ``None``. ``code`` is set by the checks of ``add``.
    """

    level: str
    row: Optional[int]
    message: str
    code: Optional[str] = None  # identifies the check (see ``checks.py``) so the plan maps to the README
