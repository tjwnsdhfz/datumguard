from io import BytesIO

import pytest
from pypdf import PdfReader

from datumguard.vector_pdf import A3_LANDSCAPE, A4_LANDSCAPE, Sheet, mm


@pytest.mark.parametrize("size", [A3_LANDSCAPE, A4_LANDSCAPE])
def test_vector_sheet(size: tuple[float, float]) -> None:
    title = "테스트 (sheet) \\ 1"
    label = r"Detail (a) \ ) Tj ET"
    sheet = Sheet(size, title)
    sheet.text(10, 10, label)
    sheet.scale_warning(size[0] / 2, 200, 22, centered=True)
    sheet.passed_label(size[0] - 16 * mm, 250, 9)
    sheet.line(0, 0, 1, 1)
    sheet.disk(50, 50, 5)
    pdf = sheet.render()
    assert sheet.render() == pdf
    reader = PdfReader(BytesIO(pdf), strict=True)
    assert reader.metadata is not None
    assert reader.metadata.title == title
    assert reader.metadata.author == "DatumGuard"
    assert len(reader.pages) == 1
    page = reader.pages[0]
    assert (float(page.mediabox.width), float(page.mediabox.height)) == pytest.approx(size)
    text = page.extract_text()
    assert label in text and "DO NOT SCALE" in text and "STATUS: PASSED" in text
    content = page.get_contents()
    assert content is not None
    ops = [op for _, op in content.operations]
    assert ops.count(b"Tj") == 3
    assert ops.count(b"c") == 4 and b"S" in ops and b"f" in ops
    assert not page.images
