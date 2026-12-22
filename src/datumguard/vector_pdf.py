"""Single-page CAD sheets using only PDF vector operators and standard fonts."""

from __future__ import annotations

import io
from typing import Literal

import pydyf

mm = 72 / 25.4
A3_LANDSCAPE = (420 * mm, 297 * mm)
A4_LANDSCAPE = (297 * mm, 210 * mm)


class Sheet:
    """Lengths are in points, with the origin at the lower left."""

    def __init__(self, size: tuple[float, float], title: str) -> None:
        self.size = size
        self.title = title
        self.stream = pydyf.Stream(compress=True)
        self.font("Helvetica", 12)

    def font(self, name: Literal["Helvetica", "Helvetica-Bold"], size: float) -> None:
        self._font = name
        self._size = size

    def text(self, x: float, y: float, value: str) -> None:
        # WinAnsi standard fonts. Keep the full Unicode project title in /Info.
        self.stream.begin_text()
        self.stream.set_font_size(self._font, self._size)
        self.stream.move_text_to(x, y)
        self.stream.show_text_string(value.encode("cp1252", errors="replace"))
        self.stream.end_text()

    def scale_warning(self, x: float, y: float, size: float, *, centered: bool = False) -> None:
        # Standard Helvetica-Bold advance for this fixed label, in em.
        self.font("Helvetica-Bold", size)
        self.text(x - 7.556 * size / (2 if centered else 1), y, "DO NOT SCALE")

    def passed_label(self, x: float, y: float, size: float) -> None:
        self.font("Helvetica", size)
        self.text(x - 8.558 * size, y, "STATUS: PASSED")

    def line(self, x1: float, y1: float, x2: float, y2: float) -> None:
        self.stream.move_to(x1, y1)
        self.stream.line_to(x2, y2)
        self.stream.stroke()

    def disk(self, x: float, y: float, radius: float) -> None:
        # Four quarter-circle cubic Beziers.
        k = 0.5522847498307936 * radius
        self.stream.move_to(x + radius, y)
        self.stream.curve_to(x + radius, y + k, x + k, y + radius, x, y + radius)
        self.stream.curve_to(x - k, y + radius, x - radius, y + k, x - radius, y)
        self.stream.curve_to(x - radius, y - k, x - k, y - radius, x, y - radius)
        self.stream.curve_to(x + k, y - radius, x + radius, y - k, x + radius, y)
        self.stream.close()
        self.stream.fill()

    def render(self) -> bytes:
        doc = pydyf.PDF()
        doc.info["Title"] = pydyf.String(self.title)
        doc.info["Author"] = pydyf.String("DatumGuard")
        fonts = pydyf.Dictionary()
        for name in ("Helvetica", "Helvetica-Bold"):
            font = pydyf.Dictionary(
                {
                    "Type": "/Font",
                    "Subtype": "/Type1",
                    "BaseFont": "/" + name,
                    "Encoding": "/WinAnsiEncoding",
                }
            )
            doc.add_object(font)
            fonts[name] = font.reference
        doc.add_object(self.stream)
        doc.add_page(
            pydyf.Dictionary(
                {
                    "Type": "/Page",
                    "Parent": doc.pages.reference,
                    "MediaBox": pydyf.Array([0, 0, *self.size]),
                    "Resources": pydyf.Dictionary({"Font": fonts}),
                    "Contents": self.stream.reference,
                }
            )
        )
        output = io.BytesIO()
        doc.write(output)
        return output.getvalue()
