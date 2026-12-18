# AI가 만든 DXF를 어디까지 믿어도 될까?

이 버전의 기준은 **설계자가 확인한 치수와 실제 파일을 다시 대조할 수 있는가**다.
특정 모델의 정답률이나 자격 인증을 주장하지 않는다. 아래 검증에는 AI API 키가 필요 없다.

## 가장 짧은 재현

저장소 루트에서 Python 3.12와 uv를 사용한다.

```sh
uv sync --frozen --extra dev
uv run --frozen pytest tests/test_mcp_agent_workflow.py tests/test_dimension_tolerance.py
```

[실제 클라이언트 테스트](../../tests/test_mcp_agent_workflow.py)는 로컬 stdio 서버를 별도 프로세스로 시작한다.
도구 19개와 JSON Schema 5개를 읽고, 플레이트·건축·배관의 검토 결과를 확인한다.
임시 디렉터리로 내보낸 ZIP을 다시 열어 DXF 바이트의 SHA-256과 검토 해시를 비교한다.
검토 후 revision을 바꾸거나 해시를 빠뜨리는 반례도 포함한다.

## 직접 연결

MCP 클라이언트에서 작업 디렉터리를 저장소 루트로 지정하고 명령을
`uv run --frozen datumguard-mcp`로 설정한다. 기본 transport는 stdio다.
리소스를 지원하면 `datumguard://schema/plate_panel`, `architectural_plan`, `piping_plan`,
`structural_frame`, `solid_part`를 같은 URI 접두사로 읽는다. 지원하지 않으면
[완전한 입력 예제](../../fixtures/examples/)를 사용한다. plate에는 `design_kind`를 넣지 않는다.

다음은 [플레이트 샘플](../../fixtures/examples/design_contract.json)을 열 수 있는 에이전트에 보낼 작업 예시다.

> 파일을 JSON 객체로 읽어 contract에 전달하세요. 치수를 추측하거나 메모를 지우지 마세요.
> design_contract_draft가 ready가 아니면 중단하고 확인할 필드와 원문을 보여주세요.
> ready라면 drawing_generate에 원래 contract와 verify_in_memory=true를 보내세요.
> passed일 때만 목표값·실측값·공차와 두 해시를 보여주세요. 지금은 저장하지 마세요.

이후 사용자가 경로와 출력을 승인하면 아래 흐름을 따른다. `call`은 클라이언트의
`call_tool` 결과에서 오류를 검사한 후 `structuredContent`를 돌려주는 함수다.

```python
review = await call("drawing_generate", contract=contract, verify_in_memory=True)
if review["status"] != "passed":
    raise ValueError(review["violations"])
# 여기서 측정 결과를 검토한다. 승인된 값만 사용하고 다시 생성한 해시로 바꾸지 않는다.
saved = await call(
    "export_bundle", contract=contract, workspace=approved_directory,
    expected_contract_hash=review["contract_hash"],
    expected_artifact_hash=review["artifact_hash"],
)
if saved["status"] != "passed":
    raise ValueError(saved["violations"])
```

| 상황 | 동작 |
|---|---|
| 신규 도면 | 기본 생성은 `generated_unverified`. `verify_in_memory=true`는 실제 DXF를 다시 읽고 바이너리를 제외한 결과를 반환한다. |
| 외부에서 편집한 도면 | `drawing_verify(contract, dxf_base64)`로 해당 파일을 검사한다. 새 도면을 생성해 기존 파일이 통과했다고 보고하지 않는다. |
| 해시 한 개만 전달 | `needs_confirmation`. 두 개가 있어야 검토와 출력을 연결한다. |
| 검토 후 변경 | 자동수정 없이 재검증한다. 실패하면 원래 오류로 중단하며, 통과해도 해시가 다르면 `DG_REVIEW_MISMATCH`로 저장을 차단한다. |
| 해시 모두 생략 | 기존 클라이언트 호환 경로. 재검증하지만 사전 검토와의 일치는 보장하지 않는다. |

계약 해시는 메모를 제외한 정규화 설계, 파일 해시는 DXF 바이트를 가리킨다. ZIP 전체에 대한 서명,
사용자 인증, 승인 기록이 아니다. `export_bundle`은 지정한 경로의 기존 ZIP을 교체할 수 있다.
도구 주석은 클라이언트에 주는 힌트일 뿐 접근 제어가 아니다. 참고:
[MCP Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools),
[MCP Resources](https://modelcontextprotocol.io/specification/2026-07-28/server/resources).
프로토콜 전체 버전 적합성 인증이나 상용 모델별 호출 시험은 하지 않았다.

## 도면을 바꾸고 실패를 확인하기

- **문장과 도면:** `/plate`에서 메모에 “🧰 지름6mm 정도”를 입력한다. 확인할 표현을 누르면
  해당 문자열이 선택된다. 직접 검증해도 ZIP이 차단된다. 원하는 값을 폼에 확정한 후
  미결 표현을 지워야 한다. 한·영 정규식은 일부 수량·모호성만 감지하며 문장의 의미를
  모두 해석하지 않는다. 중립 메모가 통과해도 그 내용이 자동 적용되었다는 뜻은 아니다.
- **도면과 기준 치수:** `/`에서 샘플 기둥 X=4000을 8000으로 옮겨도 기준은 4000이다.
  별도 mm 작업 파일에 치수가 없다면 제안 목록을 직접 확인해 고정한다. 이는 현재 형상에
  대한 기준 설정이지 원 설계의 정답을 외부에서 입증하는 절차가 아니다. 작업 파일은
  임의의 원본 DXF나 모든 API contract를 여는 형식이 아니다.
- **직렬화 후 변경:** [기둥 검사](../../tests/test_architecture_column_geometry.py)는 600×300mm,
  42.5° 기둥을 DXF에서만 23° 더 돌린 사례를 거부한다. 동등한 꼭짓점 순서는 허용한다.
  [벽·개구부·그리드 검사](../../tests/test_architecture_host_geometry.py)는 벽에서 수직으로
  700mm 떨어진 문·창과 이동한 그리드를 거부한다. 모든 CAD 객체나 구조 안전의 검증은 아니다.
- **공차:** [경계값 검사](../../tests/test_dimension_tolerance.py)는 플레이트·건축·배관에서
  ±0.001mm 명시 시 ±0.001mm를 허용하고 ±0.0015mm를 거부한다. 양쪽 0은 v1의 명목치
  비교 분해능 ±0.001mm를 유지한다. 실제 제작 공정에 대한 보증은 아니다.

## 변경 범위와 복귀

기존 PR 헤드는 `e8e339c`, main 반영 직후 기준은 `fd50c6f`다. 검증 결과는 이 브랜치에만
적용한다. 운영 반영 전에는 PR을 병합하지 않아도 기존 서비스가 유지된다.
반영 후 되돌릴 때는 해당 변경 커밋을 별도 브랜치에서 revert하고 CI를 다시 실행한다.
의존성 업데이트를 되돌리면 이전 경고가 재발할 수 있으므로 별도로 검토한다.
프로젝트를 열기 전 원본 작업 JSON과 기존 ZIP은 별도 경로에 복사한다.
