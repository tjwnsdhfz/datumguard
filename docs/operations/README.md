# DatumGuard Operations

이 디렉터리는 DatumGuard의 배포 검증, 장애 대응, 관측성, 데이터 수명과 비용 통제를 위한 운영 계약이다. 공개 환경은 제품 demo이며 10k DAU 용량 검증이나 운영 승인을 뜻하지 않는다.

## Evidence release, live revision, rollback snapshot

`evidence release`는 불변 검증 자료이고 `live production revision`은 현재 배포된 `main`이다.
두 SHA는 UI·문서의 continuous deployment 때문에 다를 수 있다. 아래 표는 2026-07-13에 검증한
v0.4.0 snapshot을 고정하고, 후속 배포의 현재 상태는 `/api/v1/health.release_sha`, GitHub Deployment
record와 최신 성공 `deployment-smoke`에서 다시 조회한다.

| 항목 | 고정 기준 |
|---|---|
| Validated v0.4.0 release | [`v0.4.0`](https://github.com/tjwnsdhfz/datumguard/releases/tag/v0.4.0) / [`0f9e0b08210aa6bc4fc8cc6bb1d398292b12e832`](https://github.com/tjwnsdhfz/datumguard/commit/0f9e0b08210aa6bc4fc8cc6bb1d398292b12e832) |
| Production deployments | Vercel `5420282596`; Render `5420269040` / `dep-d9a8ffe47okc73eilf7g` |
| Strict production smoke | [run `29229800855`](https://github.com/tjwnsdhfz/datumguard/actions/runs/29229800855) |
| Rollback baseline | [`v0.3.0`](https://github.com/tjwnsdhfz/datumguard/releases/tag/v0.3.0); FrameGuard 포함 직전 evidence release |

현재 revision은 다음 경로로 확인한다. liveness와 admission readiness는 목적이 다르므로 둘 다 확인한다.

```bash
curl --fail https://datumguard-api.onrender.com/api/v1/health
curl --fail https://datumguard-api.onrender.com/api/v1/live
curl --fail https://datumguard-api.onrender.com/api/v1/ready
gh api 'repos/tjwnsdhfz/datumguard/deployments?sha=<release_sha>'
gh run list --repo tjwnsdhfz/datumguard --workflow deployment-smoke.yml --limit 5
```

### 무료 서버에서 동시에 요청할 때

Render Free는 무거운 CAD 작업 1건을 실행하고 최대 4건을 순서대로 대기시킨다.
대기 제한은 기본 25초이며 환경 변수 `DATUMGUARD_HEAVY_WAIT_TIMEOUT_SECONDS`로 조정한다.
이 제한은 실행 중인 작업의 시간 제한과 별개다. 대기열과 요청 한도는 프로세스마다 독립적이다.
기본 실행 명령인 `datumguard-api`는 워커 1개를 사용한다. 별도 서버 프로세스나
복제본을 추가하면 각각의 한도가 적용된다. 여러 인스턴스의 합산 한도는 보장하지 않는다.

대기 중인 서버 요청을 취소하면 예약이 해제된다. 이미 동기 계산을 시작한 뒤
요청 태스크를 취소하면 그 계산이 끝날 때까지 실행 자리를 유지하고 응답은 버린다.
클라이언트의 연결 종료는 서버 태스크 취소와 다르다. 대기 중 업로드를 읽기 전에는
종료를 감지하지 못해 차례가 오거나 대기 시간이 끝날 때까지 자리를 차지할 수 있다.

- `/ready`는 새 작업을 받아들일 여유가 있으면 200을 반환한다. `queue.available`은
  즉시 실행 및 대기 가능한 자리의 합이고, `queue.immediate`는 즉시 실행 가능 여부다.
  실제 제출 시 자리가 보장되지는 않는다. 대기열까지 차면 503을 반환한다.
- `DG_SERVER_BUSY`는 대기열 포화(`queue_full`) 또는 대기 시간 초과(`wait_timeout`)다.
  두 경우 모두 작업을 실행하지 않는다. `Retry-After`를 확인한 뒤 사용자가 다시 제출한다.
  업로드와 생성 요청은 자동 재전송하지 않는다.
- `DG_CAPABILITY_DISABLED`는 현재 배포에서 사용할 수 없는 기능이다.
  429는 별도의 요청 한도다. 두 정책 모두 대기열에 넣기 전에 적용한다.
- `/live`와 `/health`는 CAD 대기열을 거치지 않는다. Render의 유휴 종료 후
  첫 요청은 서버가 다시 시작될 때까지 지연될 수 있다.

Web-only 장애이고 API contract가 유지되면 Vercel만 v0.3.0 deployment로 복구할 수 있다.
Wrong PASS, unverified export 또는 API contract 불일치이면 Render를 먼저 복구하고 필요하면 web을 같은
v0.3.0 tag로 맞춘다. 아래 표는 현재 v0.4.0과 독립적으로 복구 가능한 v0.3.0 기준점이다.

| 항목 | 검증된 상태 |
|---|---|
| Release source | `v0.3.0`; exact source와 deployment ID는 release notes에 고정 |
| API | `0.3.0`; Architecture, Piping, Plate, FrameGuard, Artifact Lab 활성 |
| Solid | local/CI 활성; Render Free hosted run 비활성, `503 DG_CAPABILITY_DISABLED` |
| Rhino round trip / DXF completeness | v0.3.0 rollback에는 v0.4의 단일 round-trip API와 completeness matrix가 없음 |
| CI | 376 pytest, 35 Playwright, web/container/SBOM pass |
| Production smoke | exact release SHA, Architecture/Frame/Artifact canary, Solid fail-closed, CORS pass |
| 100+50 benchmark | 계획됨, 미완료; 회귀 테스트와 별도 평가 |

## 문서 지도

- [Historical rollback record](rollback-baseline.md): 이전 고정 commit과 복구 절차; 현재 우선 rollback 대상은 위 v0.3.0 release
- [GitHub deployment and promotion](../github-deployment.md): Preview, merge gate, Production revision, evidence release와 component rollback
- [Incident runbook](incident-runbook.md): SEV 분류, kill switch, 연락·상태 공지, 복구와 postmortem
- [SLO/SLI](slo-sli.md): 안전성과 가용성 목표, 측정 방법, error budget
- [Logging and redaction](logging-redaction.md): 구조화 로그 필드, 금지 데이터, 보존·알림 기준
- [Privacy and data lifecycle](privacy-data-lifecycle.md): contract/CAD/draft/bundle의 저장 위치와 삭제 책임
- [Cost guard](cost-guard.md): 10k DAU 가정, 플랫폼 한도, 예산 경보와 승인 경계
- [Load testing](load-testing.md): local/staging 전용 probe와 악성·최대 크기 단발 검사
- [Incidents](incidents/): 실제 배포 장애의 timeline, 영향, 완화와 재활성화 조건

## Release gate

- [x] v0.4.0 `backend`, `web`, `containers`가 [CI run `29229557683`](https://github.com/tjwnsdhfz/datumguard/actions/runs/29229557683)에서 통과했다: 413 pytest, 41 Playwright, 두 container build·SBOM·fixed-critical scan.
- [x] [Security run `29229557731`](https://github.com/tjwnsdhfz/datumguard/actions/runs/29229557731)에서 pip audit와 Python·JavaScript/TypeScript CodeQL이 통과했다.
- [x] [Frame research run `29194964854`](https://github.com/tjwnsdhfz/datumguard/actions/runs/29194964854)에서 genuine OpenSeesPy parity와 PyG training/portable-inference smoke가 통과했다.
- [x] Vercel automation bypass를 GitHub Actions secret으로 등록하고 protected Preview DOM sentinel을 검증했다.
- [x] [Strict smoke `29229800855`](https://github.com/tjwnsdhfz/datumguard/actions/runs/29229800855)가 API v0.4.0, exact `release_sha`, FrameGuard/Architecture/Artifact canary, Solid fail-closed와 CORS를 통과했다.
- [x] Production Vercel `5420282596`과 Render `5420269040`이 같은 `0f9e0b08...` revision에서 성공했다.
- [x] v0.3.0을 component rollback baseline으로 유지한다. v0.4의 Rhino round trip과 DXF completeness gate가 rollback 시 제거됨을 incident 공지에 명시한다.
- [ ] Render Free가 아닌 용량 후보에서 1/2/5/10 동시성 probe와 STEP·20MB upload 단발 시험을 수행한다.
- [x] optional API key, bounded per-IP/route rate limit, CAD worker concurrency/queue와 timeout/429 계약을 구현했다.
- [x] payload를 제외한 request ID·route·status·duration·queue JSON 로그와 bounded in-process metrics를 구현했다.
- [ ] 외부 error tracker, uptime monitor, 담당자 알림과 장기 metric retention을 연결한다.
- [ ] [SEV1 rollback drill](incident-runbook.md)을 수행하고 시각·소요 시간·검증 결과를 incident log에 남긴다.
- [ ] 실제 월 예산과 50/75/90/100% 알림을 소유자가 승인한다.
- [ ] 100개 golden contract + 자연어 50개 benchmark를 실행하고 pass/fail report를 공개한다.

## 출시 후 개선

- [ ] p95/p99, worker RSS, queue depth, 429와 bundle byte 분포로 instance/worker 수를 재산정한다.
- [ ] API 결과 캐시는 contract hash 기반·private scope·짧은 TTL로만 검토한다.
- [ ] 사용자 계정이나 cloud history가 생길 때 DB PITR, object storage lifecycle, restore drill을 추가한다.
- [ ] 공개 status page, on-call escalation, 장기 log/metric retention은 실제 지원 인원에 맞춰 확장한다.

## 현재 불필요

- DB index, connection pool, DB backup: 현재 API는 DB가 없는 stateless 서비스다.
- 이메일 delivery retry/DLQ: 제품 이메일 발송 기능이 없다.
- 외부 업무 API circuit breaker: runtime에서 호출하는 업무 API가 없다. Vercel·Render 장애는 uptime/runbook으로 다룬다.

기능이 추가되면 “현재 불필요” 항목을 자동으로 유지하지 말고 같은 PR에서 운영 계약을 다시 분류한다.
