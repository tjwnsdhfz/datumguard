"""Bounded modelspace preview built from numeric ezdxf paths only."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from typing import Any

from ezdxf import disassemble
from ezdxf.addons import text2path
from ezdxf.addons.mtxpl import MTextExplode
from ezdxf.colors import aci2rgb
from ezdxf.entities.mtext import MText
from ezdxf.entities.text import Text
from ezdxf.layouts.base import VirtualLayout
from ezdxf.lldxf.const import DXFError
from ezdxf.path import Command
from ezdxf.path.commands import Curve3To, Curve4To


def render_dxf_svg(document: Any) -> str | None:
    try:
        return _render(document)
    except (DXFError, ValueError, TypeError, AttributeError, ArithmeticError, IndexError):
        return None


def _render(document: Any) -> str | None:
    from ezdxf.math import BoundingBox2d

    bounds = BoundingBox2d()
    parts: list[str] = []
    size = 0

    vertices = 0

    def point(v: Any) -> str:
        nonlocal vertices
        vertices += 1
        if vertices > 250_000:
            raise ValueError("Preview vertex budget exceeded")
        if not math.isfinite(v.x) or not math.isfinite(v.y):
            raise ValueError("Non-finite preview vertex")
        bounds.extend([(v.x, -v.y)])
        return f"{v.x:.15g} {-v.y:.15g}"

    def visible(entity: Any) -> bool:
        if entity.dxf.get("invisible", 0):
            return False
        layer = (
            document.layers.get(entity.dxf.layer) if entity.dxf.layer in document.layers else None
        )
        return layer is None or not (layer.is_off() or layer.is_frozen())

    new_layout: Callable[[], VirtualLayout] = VirtualLayout

    def geometry() -> Iterator[Any]:
        entities = (x for x in document.modelspace() if visible(x))
        for entity in disassemble.recursive_decompose(entities):
            if not visible(entity):
                continue
            if isinstance(entity, MText):
                temporary = new_layout()
                MTextExplode(temporary, doc=document).explode(entity, destroy=False)
                yield from temporary
            else:
                yield entity

    def color(entity: Any) -> str:
        rgb = entity.rgb
        if rgb is None:
            aci = entity.dxf.color
            if aci == 256 and entity.dxf.layer in document.layers:
                layer = document.layers.get(entity.dxf.layer)
                aci = layer.color
                rgb = layer.rgb
            if rgb is None and 0 < aci < 256 and aci != 7:
                rgb = aci2rgb(aci)
        if rgb is None or min(rgb) > 220:
            return "#263b53"
        return f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"

    for e in geometry():
        kind = e.dxftype()
        if kind in {"IMAGE", "WIPEOUT", "VIEWPORT"} or not visible(e):
            continue
        commands: list[str] = []
        filled = kind in {"TEXT", "ATTRIB", "SOLID", "TRACE"}
        if isinstance(e, Text):
            paths = text2path.make_paths_from_entity(e)
        else:
            primitive = disassemble.make_primitive(e)
            paths = [primitive.path] if primitive.path else []
            if primitive.mesh:
                for face in primitive.mesh.faces:
                    commands.append(
                        "M" + " ".join(point(primitive.mesh.vertices[i]) for i in face) + "Z"
                    )
            if kind == "POINT":
                commands.append("M" + point(e.dxf.location) + "l0 0")
            if kind == "HATCH":
                filled = bool(e.dxf.solid_fill)
        for path in paths:
            commands.append("M" + point(path.start))
            for op in path:
                if isinstance(op, Curve4To):
                    commands.append(f"C{point(op.ctrl1)} {point(op.ctrl2)} {point(op.end)}")
                elif isinstance(op, Curve3To):
                    commands.append(f"Q{point(op.ctrl)} {point(op.end)}")
                else:
                    commands.append(("M" if op.type == Command.MOVE_TO else "L") + point(op.end))
        if commands:
            ink = color(e)
            paint = f'fill="{ink}" stroke="none"' if filled else f'stroke="{ink}"'
            item = f'<path {paint} d="{"".join(commands)}"/>'
            size += len(item)
            if size > 1_999_500:
                return None
            parts.append(item)
    if not parts:
        return None
    span = max(bounds.size.x, bounds.size.y, 1e-6)
    pad = span * 0.025
    view = (
        bounds.extmin.x - pad,
        bounds.extmin.y - pad,
        bounds.size.x + 2 * pad,
        bounds.size.y + 2 * pad,
    )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="'
        + " ".join(f"{n:.16g}" for n in view)
        + f'" stroke="#263b53" stroke-width="{span / 900:.9g}" stroke-linecap="round" '
        + 'fill="none" fill-rule="evenodd">'
        + "".join(parts)
        + "</svg>"
    )
