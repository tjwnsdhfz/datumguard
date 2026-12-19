"""Supplementary observations for model-space records excluded from geometry equality."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from typing import Any

from ezdxf.lldxf.const import DXFError
from ezdxf.lldxf.tagwriter import AbstractTagWriter

_TYPES = ("INSERT", "HATCH")
_MAX_RECORDS = 4096  # per type, within the parser's bounded output
_MAX_TAGS = 65_536  # per record, including attached attributes
_HANDLE = re.compile(r"[0-9A-F]{1,16}")
type Fingerprints = dict[str, dict[str, str]]


class _DigestWriter(AbstractTagWriter):
    """Stream entity-specific tags without expanding blocks or collecting their geometry."""

    write_handles = False

    def __init__(self) -> None:
        self.digest = hashlib.sha256()
        self.count = 0
        self.in_body = False

    def write_tag(self, tag: Any) -> None:
        if hasattr(tag, "dxftags"):
            self.write_tags(tag.dxftags())
        else:
            self.write_tag2(tag.code, tag.value)

    def write_str(self, s: str) -> None:
        # Never use an opaque, preformatted string that might include XDATA or handles.
        raise ValueError("Unsupported unstructured DXF record")

    def write_tag2(self, code: int, value: Any) -> None:
        self.count += 1
        if self.count > _MAX_TAGS:
            raise ValueError("DXF diagnostic record exceeds tag budget")
        if code == 100:
            self.in_body = value != "AcDbEntity"
        # Ignore shared display properties, references to other records, and XDATA.
        if not self.in_body or code in (5, 105) or 320 <= code <= 369 or code >= 1000:
            return
        data = str(value).encode("utf-8")
        self.digest.update(f"{code}:{len(data)}:".encode("ascii"))
        self.digest.update(data)


def partial_fingerprints(entities: list[Any]) -> Fingerprints:
    """Hash local INSERT and HATCH definitions. No nested entities or external resources."""
    records: Fingerprints = {kind: {} for kind in _TYPES}
    skipped: Counter[str] = Counter()
    seen: dict[str, set[str]] = {kind: set() for kind in _TYPES}
    for entity in entities:
        kind = entity.dxftype()
        if kind not in _TYPES:
            continue
        handle = str(entity.dxf.handle or "").upper()
        if not _HANDLE.fullmatch(handle) or int(handle, 16) == 0:
            skipped[kind] += 1
            continue
        if handle in seen[kind]:
            # A duplicated handle cannot identify either record reliably.
            skipped[kind] += 1 + int(records[kind].pop(handle, None) is not None)
            continue
        if len(seen[kind]) >= _MAX_RECORDS:
            skipped[kind] += 1
            continue
        seen[kind].add(handle)
        writer = _DigestWriter()
        try:
            # export_entity omits the owner, reactors, extension dictionaries and XDATA.
            entity.export_entity(writer)
            if kind == "INSERT":
                for attrib in entity.attribs:
                    attrib.export_entity(writer)
            if not writer.in_body:
                raise ValueError("No entity body")
        except (DXFError, ArithmeticError, AttributeError, LookupError, TypeError, ValueError):
            skipped[kind] += 1
            continue
        records[kind][handle] = writer.digest.hexdigest()
    if skipped:
        records["_skipped"] = {kind: str(count) for kind, count in skipped.items()}
    return records


def partial_changes(before: Fingerprints, after: Fingerprints) -> dict[str, Any]:
    """Compare observed handles only. Reassigned handles may appear as additions/removals."""
    result: dict[str, Any] = {
        "diagnostic_only": True,
        "block_definitions_checked": False,
    }
    for kind in _TYPES:
        old, new = before.get(kind, {}), after.get(kind, {})
        changed = sorted(h for h in old.keys() & new.keys() if old[h] != new[h])
        added = sorted(new.keys() - old.keys())
        removed = sorted(old.keys() - new.keys())
        result[kind] = {
            "before_count": len(old),
            "after_count": len(new),
            "before_skipped": int(before.get("_skipped", {}).get(kind, "0")),
            "after_skipped": int(after.get("_skipped", {}).get(kind, "0")),
            "changed_handle_count": len(changed),
            "changed_handles": changed[:50],
            "added_handle_count": len(added),
            "added_handles": added[:50],
            "removed_handle_count": len(removed),
            "removed_handles": removed[:50],
        }
    return result
