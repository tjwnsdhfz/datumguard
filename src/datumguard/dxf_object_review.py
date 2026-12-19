"""Read-only, path-free evidence about DXF object records.

Only a 5/105 definition can account for a handle. A retained pointer, matching
number of proxies, or a class transition does not establish object identity.
Reports contain counts only. Raster paths and binary contents are never exposed.
"""

from __future__ import annotations

import io
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any

_PROXY = {b"ACAD_PROXY_OBJECT", b"ACAD_PROXY_ENTITY", b"ACDB_DYNAMICBLOCKPROXYNODE"}
_IMAGE = {b"IMAGE", b"IMAGEDEF"}
_SECTIONS = {b"OBJECTS", b"ENTITIES", b"BLOCKS", b"TABLES"}
_MAX_BYTES = 32 * 1024 * 1024
_MAX_HANDLES = 200_000
_Tags = list[tuple[int, bytes]]


def _records(data: bytes) -> Iterator[tuple[bytes, _Tags]]:
    """Bound tag/record counts as well as input size. Reject incomplete framing."""
    if len(data) > _MAX_BYTES or b"\x00" in data:
        raise ValueError
    data = data.removeprefix(b"\xef\xbb\xbf")
    stream = io.BytesIO(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
    kind = b""
    tags: _Tags = []
    for _ in range(2_000_000):
        code = stream.readline(32)
        if not code:
            if kind != b"EOF" or tags:
                raise ValueError
            yield kind, tags
            return
        value = stream.readline(65_536)
        if (
            not code.strip().isdigit()
            or not code.endswith(b"\n")
            or not value
            or len(value) == 65_536
        ):
            raise ValueError
        group = int(code)
        if group == 999:
            continue
        if group == 0:
            if kind == b"EOF":
                raise ValueError
            if kind:
                yield kind, tags
            kind, tags = value.strip().upper(), []
            if not kind or len(kind) > 255:
                raise ValueError
        elif not kind or not 0 < group <= 1071 or len(tags) >= 65_536:
            raise ValueError
        else:
            tags.append((group, value.strip()))
    raise ValueError


def _one(tags: _Tags, group: int) -> bytes | None:
    values = [v for c, v in tags if c == group]
    if len(values) > 1:
        raise ValueError
    return values[0] if values else None


def _integer(tags: _Tags, group: int) -> int | None:
    raw = _one(tags, group)
    if raw is None:
        return None
    if not re.fullmatch(rb"[+-]?[0-9]{1,10}", raw):
        raise ValueError
    return int(raw)


def _handle(value: bytes | None) -> int:
    if value is None:
        return 0
    if not re.fullmatch(rb"[0-9A-Fa-f]{1,16}", value):
        raise ValueError
    return int(value, 16)


def _owner(tags: _Tags) -> int:
    # Ignore reactor pointers inside group 102 and references in subclass data.
    depth = 0
    owners: _Tags = []
    for code, value in tags:
        if code == 100:
            break
        if code == 102:
            depth += int(value.startswith(b"{")) - int(value == b"}")
            if depth < 0:
                raise ValueError
        elif not depth and code == 330:
            owners.append((code, value))
    if depth:
        raise ValueError
    return _handle(_one(owners, 330))


def _payload(tags: _Tags) -> bytes:
    """Compare stored binary runs, including padding. Ignore hex case and chunking."""
    digest = sha256()
    run = sha256()
    last = 0
    for code, value in tags:
        if last in (310, 311) and last != code:
            digest.update(run.digest())
            run = sha256()
        if code in (310, 311):
            if not re.fullmatch(rb"(?:[0-9A-Fa-f]{2}){1,127}", value):
                raise ValueError
            if code != last:
                digest.update(code.to_bytes(2))
            run.update(bytes.fromhex(value.decode("ascii")))
        elif code in (161, 162):
            if not value.isdigit() or len(value) > 20:
                raise ValueError
            digest.update(code.to_bytes(2) + int(value).to_bytes(8, signed=False))
        last = code
    if last in (310, 311):
        digest.update(run.digest())
    return digest.digest()


@dataclass(slots=True)
class _Entry:
    kind: bytes
    owner: int
    group97: int | None
    group99: int | None
    payload: bytes | None


@dataclass
class _Inventory:
    definitions: dict[int, _Entry] = field(default_factory=dict)
    duplicate: set[int] = field(default_factory=set)
    proxies: set[int] = field(default_factory=set)
    referenced: set[int] = field(default_factory=set)
    images: dict[int, int] = field(default_factory=dict)
    image_defs: set[int] = field(default_factory=set)
    invalid: int = 0

    def counts(self, matched: set[int] | None = None) -> dict[str, int]:
        # Check owners after indexing all sections, including forward references.
        tracked = self.proxies if matched is None else self.proxies | matched
        owners = [self.definitions[h].owner for h in tracked]
        return {
            "proxy_objects": sum(e.kind == b"ACAD_PROXY_OBJECT" for e in self.definitions.values()),
            "proxy_entities": sum(
                e.kind == b"ACAD_PROXY_ENTITY" for e in self.definitions.values()
            ),
            "dynamic_nodes": sum(
                e.kind == b"ACDB_DYNAMICBLOCKPROXYNODE" for e in self.definitions.values()
            ),
            "images": len(self.images),
            "image_definitions": len(self.image_defs),
            "orphan_images": sum(
                dest not in self.image_defs or dest in self.duplicate
                for dest in self.images.values()
            ),
            "duplicate_handles": len(self.duplicate),
            "invalid_records": self.invalid,
            "unresolved_owners": owners.count(0),
            "dangling_owners": sum(
                owner not in self.definitions or owner in self.duplicate
                for owner in owners
                if owner
            ),
        }


def _parse(data: bytes, watch: set[int] | None = None) -> _Inventory:
    inv = _Inventory()
    section = b""
    seen: set[bytes] = set()
    for kind, tags in _records(data):
        if kind == b"SECTION":
            if section or not tags or tags[0][0] != 2:
                raise ValueError
            section = tags[0][1].upper()
            if not section or len(section) > 255 or section in seen or len(seen) >= 64:
                raise ValueError
            seen.add(section)
        elif kind == b"ENDSEC":
            if not section or tags:
                raise ValueError
            section = b""
        elif kind == b"EOF":
            if section or not seen.intersection(_SECTIONS):
                raise ValueError
            return inv
        elif not section:
            raise ValueError
        elif section in _SECTIONS:
            if watch:
                for code, value in tags:
                    if code in (330, 340, 350, 360):
                        ref = _handle(value)
                        if ref in watch:
                            inv.referenced.add(ref)
            key = _handle(_one(tags, 105 if kind == b"DIMSTYLE" else 5))
            if not key:
                inv.invalid += int(kind in _PROXY or kind in _IMAGE)
                continue
            if key in inv.definitions:
                inv.duplicate.add(key)
                continue
            if len(inv.definitions) >= _MAX_HANDLES:
                raise ValueError
            payload = None
            group97 = group99 = None
            if kind in _PROXY:
                inv.proxies.add(key)
                payload = _payload(tags)
                group97 = _integer(tags, 97)
                group99 = _integer(tags, 99)
            elif kind == b"IMAGE":
                inv.images[key] = _handle(_one(tags, 340))
            elif kind == b"IMAGEDEF":
                inv.image_defs.add(key)
            inv.definitions[key] = _Entry(kind, _owner(tags), group97, group99, payload)
    raise ValueError


def _needs_review(counts: dict[str, int]) -> bool:
    return any(
        counts[k]
        for k in (
            "orphan_images",
            "duplicate_handles",
            "invalid_records",
            "unresolved_owners",
            "dangling_owners",
        )
    )


def review_objects(data: bytes) -> dict[str, Any]:
    """Inspect ASCII DXF structure only. Image references are never resolved on disk."""
    try:
        counts = _parse(data).counts()
    except (ValueError, OverflowError):
        return {"status": "unavailable", "reason": "unsupported_or_incomplete_dxf"}
    return {"status": "review" if _needs_review(counts) else "observed", **counts}


def compare_objects(before: bytes, after: bytes) -> dict[str, Any]:
    """Compare original proxy definitions against a second DXF, never a DWG."""
    try:
        a = _parse(before)
        b = _parse(after, a.proxies)
    except (ValueError, OverflowError):
        return {"status": "unavailable", "reason": "unsupported_or_incomplete_dxf"}
    unique = a.proxies - a.duplicate - b.duplicate
    missing = unique.difference(b.definitions)
    found = unique - missing
    comparable = found & b.proxies
    ac, bc = a.counts(), b.counts(found)
    changes = {
        "missing_definitions": len(missing),
        "referenced_only": len(missing & b.referenced),
        "ambiguous_definitions": len(a.proxies - unique),
        "added_proxies": len(b.proxies - a.proxies),
        "native_transitions": len(found - b.proxies),
        "proxy_type_changes": sum(
            a.definitions[h].kind != b.definitions[h].kind for h in comparable
        ),
        "owner_changes": sum(a.definitions[h].owner != b.definitions[h].owner for h in found),
        "group97_changes": sum(
            a.definitions[h].group97 != b.definitions[h].group97 for h in comparable
        ),
        "group99_changes": sum(
            a.definitions[h].group99 != b.definitions[h].group99 for h in comparable
        ),
        "payload_changes": sum(
            a.definitions[h].payload != b.definitions[h].payload for h in comparable
        ),
        "orphan_images_before": ac["orphan_images"],
        "orphan_images_after": bc["orphan_images"],
        "image_link_changes": sum(
            a.images.get(k) != b.images.get(k) for k in a.images.keys() | b.images.keys()
        ),
        "duplicate_handles": len(a.duplicate | b.duplicate),
        "invalid_records": a.invalid + b.invalid,
        "unresolved_owners": ac["unresolved_owners"] + bc["unresolved_owners"],
        "dangling_owners": ac["dangling_owners"] + bc["dangling_owners"],
    }
    return {
        "status": "review" if any(changes.values()) else "observed",
        "tracked": len(a.proxies),
        "matched": len(found),
        **changes,
    }
