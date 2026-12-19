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

## 3. Check what is still unknown

The offline tool reads a bounded part of the header. It cannot prove full geometry or block scaling. In the web comparison, changing a file or switching modes clears old evidence and download links. Cancelling the browser request does not establish that the server has stopped work.

To share a result, use the [practice discussion](https://github.com/tjwnsdhfz/datumguard/discussions/70). Include the sample number, application and version, import settings, expected measurement and actual measurement. State which DatumGuard check you ran. A synthetic example is enough.
