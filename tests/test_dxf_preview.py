"""Vector-only DXF previews must not embed drawing strings or image references."""

import xml.etree.ElementTree as ET

import ezdxf

from datumguard.dxf_preview import render_dxf_svg


def test_modelspace_preview_preserves_curves_and_omits_hidden_geometry() -> None:
    doc = ezdxf.new()
    msp = doc.modelspace()
    doc.layers.add("invisible").off()
    msp.add_line((0, 0), (5000, 5000), dxfattribs={"layer": "invisible"})
    block = doc.blocks.new("sample")
    block.add_circle((0, 0), 2, dxfattribs={"color": 1})
    msp.add_blockref("sample", (10, 20))
    svg = render_dxf_svg(doc)
    assert svg
    root = ET.fromstring(svg)
    assert len(root) == 1
    assert root[0].attrib["stroke"] == "#ff0000"
    assert "C" in root[0].attrib["d"]
    assert [float(v) for v in root.attrib["viewBox"].split()] == [7.9, -22.1, 4.2, 4.2]


def test_mtext_and_hatches_are_inert_vector_paths() -> None:
    doc = ezdxf.new()
    msp = doc.modelspace()
    label = msp.add_mtext("A <tag>")
    msp.add_hatch().paths.add_polyline_path([(0, 0), (1, 0), (1, 1)])
    svg = render_dxf_svg(doc)
    assert svg and "<tag>" not in svg and "href" not in svg
    root = ET.fromstring(svg)
    assert len(root) >= 2
    assert all(child.tag == "{http://www.w3.org/2000/svg}path" for child in root)
    assert label.is_alive and len(msp) == 2
