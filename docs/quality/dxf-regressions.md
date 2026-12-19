# Reproduce the DXF checks

Start with a synthetic drawing. Keep client drawings, project paths and production machine settings private. These examples need no model API key. They test file import and geometry checks, not machining suitability.

## 1. Inspect a known length without uploading a file

Download [the offline checker](../../web/public/dxf-units.html) with GitHub's **Download raw file** action and open the saved HTML locally. Download the sample kit inside the page. In a CAD reader, turn off automatic fitting and measure the line on the REFERENCE layer.

| File | What to check |
| --- | --- |
| [01_mm.dxf](../../examples/dxf-units/01_mm.dxf) | One horizontal line with a nominal length of 254 mm |
| [02_inch.dxf](../../examples/dxf-units/02_inch.dxf) | 10 inches, equivalent to 254 mm |
| [03_unitless.dxf](../../examples/dxf-units/03_unitless.dxf) | The source unit is unknown. Confirm a reference dimension before conversion. |
| [04_order_a.dxf](../../examples/dxf-units/04_order_a.dxf) and [05_order_b.dxf](../../examples/dxf-units/05_order_b.dxf) | Same line, same declared unit, two header orders. The nominal length stays 254 mm. |

An [Inkscape import report](https://github.com/meerk40t/meerk40t/discussions/3289#discussioncomment-20542329) motivated the visible-line check. The earlier sample had reversed drawing extents. In an importer test, automatic fitting made its endpoints coincide. The reporter's exact settings are unknown. The corrected files record the line endpoints as their extents. Automatic fitting can still resize the line.

The [bCNC discussion](https://github.com/vlachoudis/bCNC/discussions/2042#discussioncomment-20540830) explains why the two order variants are useful. Keep the drawing unit ($INSUNITS) separate from the measurement convention ($MEASUREMENT). This change does not patch any external importer. See the [test setup](../../examples/dxf-units/README.md).

## 2. Compare two revisions

Using the [development environment](../../CONTRIBUTING.md), run these from the repository root.

```sh
uv run --frozen python examples/dxf-units/fixtures.py
uv run --frozen pytest -q tests/test_dxf_revision_regression.py tests/test_dxf_line_endings.py tests/test_plan_closure_regression.py
```

- **DXF units.** Identical coordinate numbers can represent different physical lengths. With incompatible or unresolved source units, the comparator withholds the length difference and geometry equality. A file hash comparison still reports whether the bytes match.
- **SPLINE.** A quadratic curve with control points (0, 0), (50, 60) and (100, 0) reaches Y = 30 mm at X = 50 mm with weights [1, 1, 1]. Raising the middle weight to 3 moves it to Y = 45 mm. The comparison now includes weights and knots. Different definitions can still represent the same mathematical curve.
- **Classic 2D POLYLINE.** Changing the bulge can turn a straight segment into an arc without moving either endpoint. Check the outgoing segment and its widths, including the default widths.
- **Line endings.** On a generated machine drawing, replacing LF with CRLF changes the file hash while preserving the measurements.
- **Floor plans.** Add a divider to a 12 × 8 m plan. One half can remain closed even when the outer boundary has a 300 mm gap. That half must not yield a passing 48 m² result. The test with a required 1 mm closure tolerance accepts an unambiguous 1 mm gap and reports 96 m². A 1.0001 mm gap blocks export. Original vertices are preserved. The tolerance belongs to this test, not a building code.

### Precision and eligibility

Run `uv run --frozen pytest -q tests/test_dxf_revision_precision.py` for these edge cases. The test writes each revision to DXF and reads it back.

| Case | What changes | Expected comparison |
| --- | --- | --- |
| Object coordinate system | The X component of a unit extrusion vector crosses 1/64. | A 1,000 mm segment switches world direction. Keep the original vector components. |
| Lightweight polyline | A 10,000,000 mm chord gains a bulge of 0.0000004. | The 2 mm sagitta, start width and end width can each affect the fingerprint. |
| Classic polyface | The same four vertices form two triangles across the other diagonal. | The center height changes from 15 to 0 mm. Signed indices also encode hidden edges. |
| Spline | A control or fit point moves 2 mm near X = 1,000,000,000 mm. | Compare numeric coordinates even when an array's display text looks identical. |
| Same line in ASCII and binary DXF | Only the encoding changes. | File bytes differ and the measured entity definitions match. |
| Empty model space or automatic repair | The two measured subsets could match. | Withhold the overall equality verdict. See each file's audit for the reason. |

The DXF comparison checks saved entity definitions at their parsed precision. Different definitions can describe the same shape. A reported change can also be smaller than a particular project's working tolerance. The rounded extents displayed in a report do not determine the verdict.

See Autodesk's [arbitrary axis algorithm](https://help.autodesk.com/cloudhelp/2025/ENU/AutoCAD-DXF/files/GUID-E19E5B42-0CC7-4EBA-B29F-5E1D595149EE.htm) and [VERTEX group codes](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-0741E831-599E-4CBF-91E1-8ADBCFD6556D.htm), plus the ezdxf notes on [bulges](https://ezdxf.readthedocs.io/en/stable/dxfentities/lwpolyline.html) and [recovery](https://ezdxf.readthedocs.io/en/stable/drawing/recover.html).

## 3. Check what is still unknown

The offline tool reads a bounded part of the header. It cannot prove full geometry or block scaling. In the web comparison, changing a file or switching modes clears old evidence and download links. Cancelling the browser request does not establish that the server has stopped work.

To share a result, use the [practice discussion](https://github.com/tjwnsdhfz/datumguard/discussions/70). Include the sample number, application and version, import settings, expected measurement and actual measurement. State which DatumGuard check you ran. A synthetic example is enough.
