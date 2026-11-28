###############################################################################
#
# MIT License
#
# Copyright (c) 2026 Advanced Micro Devices, Inc.
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
###############################################################################
import re
from typing import Any, Optional

from nodescraper.connection.redfish import RF_ODATA_ID
from nodescraper.connection.redfish import is_reference_only as _is_reference_only

from .fru_data import FruRecord

_ODATA_ID = RF_ODATA_ID

# Normalized (lowercase, alphanumeric only) key -> FruRecord field. Standard DMTF Redfish
# Assembly schema key names only.
_ALIASES: dict[str, str] = {
    "name": "name",
    "partnumber": "part_number",
    "boardpartnumber": "part_number",
    "productpartnumber": "part_number",
    "assemblypartnumber": "part_number",
    "serialnumber": "serial_number",
    "boardserialnumber": "serial_number",
    "productserialnumber": "serial_number",
    "assemblyserialnumber": "serial_number",
    "manufacturer": "manufacturer",
    "vendor": "manufacturer",
    "producer": "manufacturer",
    "boardmanufacturer": "manufacturer",
    "productmanufacturer": "manufacturer",
    "model": "model",
    "productname": "model",
    "boardproductname": "model",
    "version": "version",
    "productversion": "version",
    "productiondate": "production_date",
    "manufacturedate": "production_date",
    "mfgdate": "production_date",
    "boardmfgdate": "production_date",
    "builddate": "production_date",
    "sparepartnumber": "spare_part_number",
    "sku": "sku",
}


def normalize_key(key: str) -> str:
    """Lowercase a key and drop every non-alphanumeric character."""
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _scalar(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return None
    return str(value)


def _is_effectively_blank(value: Any) -> bool:
    """Whitespace/empty check used only to pick between multiple raw aliases for one normalized
    field (for example PartNumber vs ProductPartNumber). This is intentionally simpler than the
    analyzer's user-configurable blank-value/blank-pattern checks; it only needs to tell a clearly
    empty raw value apart from a populated one.
    """
    if value is None:
        return True
    if isinstance(value, (dict, list)):
        return True
    return str(value).strip() == ""


def _record_from_entry(source_uri: str, entry: dict[str, Any]) -> Optional[FruRecord]:
    """Build a record from one entry; None when the entry has no recognised FRU key."""
    flat: dict[str, Any] = {}
    for key, value in entry.items():
        if isinstance(value, dict) and normalize_key(key) == "information":
            flat.update(value)
        elif not isinstance(value, (dict, list)):
            flat[key] = value

    # Group every raw key that maps to the same normalized field, in encounter order. A record
    # can carry more than one alias for the same field (for example both "PartNumber" and
    # "ProductPartNumber"); picking whichever happens to appear first in the response would let a
    # blank board-level value silently shadow a populated product-level value (or vice versa).
    candidates: dict[str, list[tuple[str, Any]]] = {}
    for key, value in flat.items():
        field = _ALIASES.get(normalize_key(key))
        if field:
            candidates.setdefault(field, []).append((key, value))

    mapped: dict[str, Optional[str]] = {}
    field_notes: list[str] = []
    for field, pairs in candidates.items():
        chosen_key, chosen_value = pairs[0]
        for key, value in pairs[1:]:
            if _is_effectively_blank(chosen_value) and not _is_effectively_blank(value):
                field_notes.append(f"{field} read from '{key}' because '{chosen_key}' was blank")
                chosen_key, chosen_value = key, value
        # If every candidate is blank, the first one is kept (same as before), so a record with
        # no usable value for a required field still reports as blank/missing downstream.
        mapped[field] = _scalar(chosen_value)

    has_information = any(
        isinstance(v, dict) and normalize_key(k) == "information" for k, v in entry.items()
    )
    if not (set(mapped) - {"name"}) and not has_information:
        return None
    return FruRecord(
        source_uri=source_uri,
        fields={k: v for k, v in flat.items() if k != _ODATA_ID},
        field_notes=field_notes,
        **mapped,
    )


# Body-level array keys that can hold inline FRU entries directly, besides the generic
# Assemblies/Members collection shapes. "PowerSupplies" and "Fans" cover the deprecated,
# still-common Redfish Power ("/Chassis/{id}/Power") and Thermal ("/Chassis/{id}/Thermal")
# resources, whose PowerSupplies/Fans arrays embed each supply/fan's FRU fields (Manufacturer,
# Model, PartNumber, SerialNumber, SparePartNumber, ...) directly in the parent body instead of
# as separately addressable collection members -- the same key name can also appear as a bare
# "@odata.id" reference link under the newer PowerSubsystem/ThermalSubsystem schemas, which is
# why the isinstance(items, list) check below is required to tell the two shapes apart.
_INLINE_ARRAY_KEYS: tuple[str, ...] = ("Assemblies", "Members", "PowerSupplies", "Fans")


def extract_fru_records(uri: str, body: Any) -> list[FruRecord]:
    """Parse FRU records out of one Redfish response body.

    Handles an ``Assemblies`` array, a ``Members`` array with inline entries, a deprecated
    Power/Thermal resource's inline ``PowerSupplies``/``Fans`` array, and a body that is itself
    a single FRU entry. Bare ``@odata.id`` references yield no record.
    """
    if not isinstance(body, dict):
        return []
    records: list[FruRecord] = []
    for list_key in _INLINE_ARRAY_KEYS:
        items = body.get(list_key)
        if not isinstance(items, list):
            continue
        for idx, item in enumerate(items):
            if not isinstance(item, dict) or _is_reference_only(item):
                continue
            source = str(item.get(_ODATA_ID) or f"{uri}#/{list_key}/{idx}")
            record = _record_from_entry(source, item)
            if record is not None:
                records.append(record)
    if records:
        return records
    if any(key in body for key in _INLINE_ARRAY_KEYS):
        return []
    record = _record_from_entry(uri, body)
    return [record] if record is not None else []
