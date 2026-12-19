# Three CAD checks you can reproduce

[Try the floor plan in your browser](https://datumguard-tjwnsdhfz.vercel.app/try/en) · [설치 없이 벽 끊김 검사하기](https://datumguard-tjwnsdhfz.vercel.app/try)

The three comparison examples use synthetic files from this repository. Each compares a baseline with a deliberate change, prints the differences and checks the expected results with assertions. Use the local commands below to run the full comparisons. No API key or commercial CAD software is needed.

[Open the tested notebook in Google Colab](https://colab.research.google.com/gist/tjwnsdhfz/e360ceacbdd4a4d3862c7a8faaaef071/datumguard-cad-checks.ipynb) · The notebook uses a pinned version of the samples. Run setup first, then select one case. Use synthetic inputs only.

## Check your own DXF

[Open the unit checker](https://datumguard-tjwnsdhfz.vercel.app/dxf-units.html) or open `web/public/dxf-units.html` from this checkout offline. Drop in a text DXF. It reads the first 1 MiB locally for the modelspace `$INSUNITS` declaration. Try the inch sample and enter 10 to see 254 mm. Check a known physical dimension before applying a scale. Blocks can have their own units.

For a read-only audit of a trusted ASCII DXF up to 20 MiB (or the configured limit if lower), install [uv](https://docs.astral.sh/uv/) and run these commands from the repository root. The first command downloads the dependencies once.

```sh
uv sync --frozen --no-dev --python 3.12
uv run --offline --frozen --no-dev python examples/check_file.py "path/to/plan.dxf"
```

Exit 0 means the audit ran, 1 means review is needed, and 2 indicates an input or verification failure. The audit reports coverage and issue codes. Missing, repeated or ambiguous drawing units produce limited comparison coverage. Confirm the unit in CAD before interpreting distances. It cannot establish design intent.

**내 DXF 검사**　[단위 검사기](https://datumguard-tjwnsdhfz.vercel.app/dxf-units.html)는 파일을 전송하지 않고 첫 1 MiB 안의 모형 공간 단위를 읽습니다. 인터넷 없이 쓰려면 저장소의 `web/public/dxf-units.html`을 열어 주세요. 실제 치수와 블록 배율은 따로 확인해야 합니다. 더 자세한 검사는 위 명령의 경로를 신뢰할 수 있는 ASCII DXF로 바꿔 실행하세요. 종료 코드 0은 검사 수행, 1은 추가 확인, 2는 입력 오류 또는 검증 실패입니다. 웹의 별도 `/intake` 화면은 서버에 파일을 전송하므로 기밀 도면에는 로컬 검사를 사용하세요.

### Inspect hatch boundaries, block definitions and export losses

The single-file command above includes model and nested block hatch counts. It reports invalid, skipped and approximate results separately. It reads stored geometry without following external drawings or loading image pixels.

To check whether a second **ASCII DXF** still defines the proxy handles in the first, use two trusted local exports.

```sh
uv run --offline --frozen --no-dev python examples/check_file.py --objects before.dxf after.dxf
```

This mode prints counts as JSON. Exit 0 means the tracked fields showed no discrepancy, 1 requests review and 2 means the inputs could not be checked. With `tracked: 0` there are no baseline proxy definitions to compare. A successful check cannot certify an entire drawing, a DWG file, dynamic behavior or identical image pixels.

| Result | What to check in CAD |
| --- | --- |
| `missing_definitions` and `referenced_only` | A pointer can survive even when its target disappears. Check the source before replacing an export. |
| `native_transitions` | A different record type now defines the handle. Verify the object in its authoring application. |
| `owner_changes`, `dangling_owners`, `unresolved_owners` | Inspect the ownership chain. Missing or zero owner fields are counted separately from nonzero handles without a unique definition. |
| `group97_changes`, `group99_changes`, `payload_changes` | Stored metadata or binary data differ. The comparison includes padding and group boundaries. |
| `orphan_images_after`, `image_link_changes` | Check IMAGE-to-IMAGEDEF handle links. A valid link does not establish that the bitmap exists. |

**한국어 안내**　원본과 재수출한 ASCII DXF를 순서대로 넣으면 프록시 정의 누락, 소유 관계 변경, 이미지 참조 이상을 집계합니다. `referenced_only`는 참조만 남고 객체 정의가 사라진 경우입니다. 원본을 덮어쓰기 전에 CAD에서 해당 객체를 확인하세요. 이미지 경로에 접근하거나 도면을 수정하지 않습니다.

For Python callers, `audit_artifact(...).summary["deep_review"]` separates placements, model hatches, block hatches and stored dimensions. ASCII audits include an `objects` inventory. `compare_artifacts(...).comparison` can include `object_changes` as well as `geometry.definition_changes` and `geometry.partial_changes`. Only stable, unambiguous handle pairs participate in those definition comparisons. Keep full audit responses private because they can include drawing metadata and handles.

For closed bulged polylines, the analytic test uses the parsed numbers and checks finite line and circular-arc spans. It examines at most 64 edges per loop and budgets 12,000 candidate pairs per drawing. A near-endpoint flag means within 10⁻⁸ of either chord length. This is a relative diagnostic threshold. Changing decimal precision can change the outcome. Area estimates for curved loops use sampling. A crossing or ambiguous contact withholds that loop's area. Check the reported coverage before interpreting a zero count. The budget can leave loops without an analytic test.

## Run one example

Install [uv](https://docs.astral.sh/uv/), then run these commands in a terminal. The first run downloads Python and the locked CAD dependencies if needed.

```sh
git clone --depth 1 https://github.com/tjwnsdhfz/datumguard.git
cd datumguard
uv sync --frozen --no-dev --python 3.12
uv run --frozen --no-dev python examples/dxf_check.py
```

For STEP or IFC, replace the last command with the corresponding command below. Run from the repository root with assertions enabled. The examples use local fixtures and do not upload your drawings.

### [DXF · Is it just the re-save?](dxf_check.py)

A 300 mm gap in a 12 × 8 m plan blocks export. The script explicitly revises the north wall endpoint and checks the exported DXF hash and 96 m² gross area. Then ezdxf saves the same geometry again. That control passes. Moving only the south wall’s `LINE` from Y = 0 to Y = 300 mm leaves its `LWPOLYLINE` footprint at Y = −100 to +100 mm. This triggers `DG_ARCH_WALL_CENTERLINE_MISMATCH`.

Try changing the second offset in `(0, 300)` to `10` mm. The reader still compares against the original closed plan. This check expects the layers and metadata written by DatumGuard.

### [STEP · Can volume hide a misplaced hole?](step_check.py)

```sh
uv run --frozen --no-dev python examples/step_check.py
```

The test changes only the writer input for one hole from −45 to −43 mm along X. CadQuery writes the STEP and a separate process reopens it with the same underlying geometry kernel. Both parts are valid single solids with a 120 × 80 × 8 mm bounding box and equal volume within 0.000001 mm³. Only the first passes all 15 dimension checks. The second fails `mount-a-center-x` and the service withholds the deliverables.

### [IFC · Which objects enter a maintenance zone?](ifc_check.py)

```sh
uv run --frozen --no-dev python examples/ifc_check.py
```

IfcOpenShell reads three synthetic IFC4 revisions. Each run screens 96 pairs. The expected counts are 0 → 2 → 0. The middle revision flags a pipe segment and a valve. The script compares the actual pairs of GlobalIds against the reference data. Axis-aligned bounding boxes can overestimate overlap, especially for diagonal objects. Confirm candidates with detailed geometry before making design decisions.

## Share a result

[Report a discrepancy or suggest another case](https://github.com/tjwnsdhfz/datumguard/discussions). Include the script name, software versions, changed value, expected result and actual output. Please use a small synthetic example and omit private files and project details.

합성 예제로 DXF 벽 중심선, STEP 구멍 위치, IFC 유지관리 공간을 검사합니다. IFC는 경계 상자가 겹치는 후보를 찾는 단계입니다. 실행 결과를 공유할 때는 예제 이름, 사용 버전, 바꾼 값, 예상 결과와 실제 결과만 남겨 주세요. 고객 도면이나 개인 정보는 올리지 마세요.
