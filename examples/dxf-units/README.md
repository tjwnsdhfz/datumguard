# Five DXF unit checks · DXF 단위 실험

Start with **01_mm.dxf**. Import one horizontal LINE on REFERENCE. Measure its length, not the page or its stroke width. Repeat with **02_inch.dxf**. Both should measure 254 mm before fit-to-page or bed scaling. These are synthetic test files, not machine jobs.

**01_mm.dxf**와 **02_inch.dxf**를 각각 열어 REFERENCE 레이어의 선 1개를 재세요. 페이지 맞춤을 끄고 파일에 맞는 단위를 적용하면 두 선 모두 254 mm입니다. 선의 Y값은 도면 좌표 1입니다. 가공용 파일이 아닙니다.

| File | $INSUNITS | $MEASUREMENT | X length | Nominal mm |
| --- | ---: | ---: | ---: | ---: |
| 01_mm | 4 | 1 | 254 | 254 |
| 02_inch | 1 | 0 | 10 | 254 |
| 03_unitless | 0 | 1 | 10 | unknown |
| 04_order_a | 1 | 1 | 10 | 254 |
| 05_order_b | 1 | 1 | 10 | 254 |

## Reading the results

- All five have a single modelspace LINE, an explicit layer, an R2013 header and modelspace extents matching the endpoints. The old sample used default reversed limits (+1e20 and −1e20). In the Inkscape DXF extension's automatic fit, those limits produced a path whose endpoints coincided. A file can open successfully yet show no visible line.
- Inkscape extension test with inkex 1.4.1. Automatic A4 fit yields about 210 mm for all five corrected fixtures. “Read from file” yields 254 mm for 01 and 02. For 03–05 this extension used the measurement convention and produced 10 mm. This does not resolve a missing unit. Manual scale 1 uses the numbers as mm. Tested the Python importer, not the desktop UI. [Source](https://gitlab.com/inkscape/extensions/-/blob/master/dxf_input.py) SHA-256 839aa9ce77ad02e5deac83e7b45e46b475afff57d1bb812c58cf983d57c4a904.
- 04 and 05 are a header-order test, not general import references. Their only difference is the order of two complete header records. For a bCNC-style importer, collect both variables first and resolve units once at ENDSEC. Prefer a single supported nonzero $INSUNITS. If it is absent, zero, conflicting or unsupported, ask for the unit before physical conversion. Keep $MEASUREMENT separate. Do not infer scale from it. Require 254 mm for both orderings and an unresolved physical length for 03. No automatic fit during this test.
- Inkscape의 A4 자동 맞춤은 길이를 약 210 mm로 바꿉니다. 수정 전 파일은 헤더의 도면 범위가 역전되어 자동 맞춤에서 두 점이 같은 좌표가 됐습니다. 파일 단위 읽기에서 01과 02는 254 mm였습니다. 03은 단위 미지정이므로 실측 단위를 추정하지 마세요. 04와 05는 헤더 순서만 다르며 선언 단위를 따른 길이는 모두 254 mm입니다.

## Reproduce

With Python 3.12+ and ezdxf 1.4.5, run `python fixtures.py` in the extracted folder. It checks the five existing files without rewriting them. It runs the audit and remeasures the line against the extents. These checks apply only to the examples. The standalone web reader checks header and section markers, not geometry.

Maintainers can run `python fixtures.py --rebuild --embed` in a checkout to replace only these fixtures and refresh the HTML's embedded ZIP. Regenerated identifiers and timestamps may vary.

## Optional importer checks

With inkex 1.4.1 available to Python and a local copy of the Inkscape extension matching the hash above, run `python check_inkscape.py /path/to/dxf_input.py`. This compares 15 imports of these five files with observed SVG path lengths. It checks scale behavior, not the desktop UI.

The bCNC parser at commit 49577977244e71ba503f11d5ca58ccad975f19c2 yielded 254 mm for 04 and 10 mm for 05. The browser tool consistently reads 10 inches as 254 mm for these two fixtures. MeerK40t 0.9.9100 yielded 254 mm for 01 and 02 on a 400 mm virtual bed. Auto-fit cut this to 200 mm on a 200 mm bed. Disabling fit restored 254 mm. Always verify the imported scale against a known dimension.
