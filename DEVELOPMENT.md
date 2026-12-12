# dtxWiki 개발 가이드 (DEVELOPMENT)

이 문서는 **기여자/개발자용**입니다. 개발 checkout 셋업, 로컬 인프라(PostgreSQL)
compose, 테스트, 그리고 코드를 수정한 뒤 설치된 dtxWiki 실행 코드가
어떻게 갱신되는지 설명합니다. 현재 개발·release artifact 절차는 Linux/WSL2 기준입니다.

> 설치·운영(solo / production self-host)만 필요하면 [README.md](README.md)를 보세요.
> 운영(production)은 **SQLite 전용**이며, 아래 PostgreSQL 은 **개발 편의용
> 로컬 인프라**일 뿐 프로덕션 경로가 아닙니다.

## 개발 환경 빠른 시작 (development checkout)

필요한 도구: Linux/WSL2, Git, GNU Make, **Python 3.12**(`.python-version`), **Node.js 22.18.x**과
npm(`.nvmrc`, `package.json`의 `engines`). CI와 같은 환경은 다음으로 맞춥니다.

```bash
uv sync --locked --extra dev --python 3.12   # lockfile 그대로 .venv 구성(CI와 동일)
npm ci --no-audit --no-fund                    # frontend/e2e 의존성
```

`make install`은 같은 일을 pip와 `npm install`로 하는 편의 target입니다. 어느 쪽이든 아래 `make`
target은 `.venv`를 사용합니다(uv로 만들었다면 `make ... VENV=.venv`).

```bash
make install            # .venv 생성 + editable install + npm install
make bundle-frontend    # SPA를 backend/static 에 번들 (packaged UI를 직접 serve할 때)
.venv/bin/dtxwiki bootstrap
.venv/bin/dtxwiki --no-open
```

`make install`은 `.venv`를 만들고 `pip install -e ".[dev]"` + `npm install`을
수행합니다. 로컬 단일 사용자 실행은 SQLite DB를 `~/.dtxwiki/data/dtxwiki.sqlite`에
자동 생성합니다. 브라우저에서 `http://127.0.0.1:21080/`로 접속하면 backend가 번들된
frontend를 함께 serve합니다.

`dtxwiki`와 `dtxwiki serve`는 worker도 자동으로 시작하고 종료합니다.
`--db`를 지정하면 worker도 같은 DB를 사용합니다. 별도 worker를 띄우지 마세요.
Desktop 로컬 엔진도 같은 실행 관리 코드를 사용합니다.

개발 중에는 보통 dev 서버 두 개를 띄웁니다(번들 없이 HMR):

```bash
make backend-dev        # uvicorn --reload (API only, 21080)
make frontend-dev       # Vite dev server (21173, HMR)
```

Settings > Labs의 Ask, Agent, Workspace Knowledge Map은 workspace마다 기본적으로
꺼져 있습니다. Workspace Owner가 Labs 설정을 저장합니다. Ask를 켜면 멤버는
자신의 읽기 권한으로 질문할 수 있으며, 읽기 범위만 가진 Workspace API 키도
질문에 사용할 수 있습니다. 답변을 Context에 저장하려면 editor 이상, Ask 트리를
변경하려면 owner 권한이 필요합니다. Agent와 Workspace Knowledge Map은 owner가
사용합니다.
Labs의 실험 기능 카드에서 Ask 검색 모드를 관리하고, 별도의 Knowledge graph
카드에서 지식 지도와 관계 신호를 관리합니다.
변경 사항은 Save changes를 누르면 서버에 저장되며 해당 workspace에 적용됩니다.
재빌드나 서버 재시작은 필요 없습니다. 운영자는
`DTXWIKI_GRAPH_SERVICE_AVAILABLE=false`로 모든 workspace의 지도를 일시적으로
끌 수 있습니다. 문서별 Local Graph는 이 설정과 독립적으로 사용할 수 있습니다.

`make backend-dev`는 API server만 실행합니다. source extraction/feedback/bundle job
처리가 필요하면 worker를 별도 터미널에서 실행하세요:

```bash
.venv/bin/python -m backend.worker.entry run            # 장기 실행
.venv/bin/python -m backend.worker.entry run --max-jobs 1   # 1개 job / smoke
.venv/bin/python -m backend.worker.entry run-once           # 명시적 one-shot
```

## 로컬 인프라 compose (PostgreSQL — 개발 전용)

> ⚠️ 이건 **개발 편의용**입니다. production 배포는 SQLite 전용이며 PostgreSQL 을
> 쓰지 않습니다(README 의 설치 경로 참고). 앱 기본 DB 도 SQLite 이고
> PostgreSQL 은 `DTXWIKI_DATABASE_URL` 로 명시 opt-in 해야만 쓰입니다.

`infra/local/docker-compose.yml` 이 Postgres 16 을 띄웁니다.
PostgreSQL 로 개발하려면:

```bash
make dev-db-up          # postgres 기동
set -a; source infra/local/.env.example; set +a
make migrate
make seed
make backend-dev
```

> compose 서비스(Postgres)는 호스트의 `127.0.0.1:${DTXWIKI_POSTGRES_HOST_PORT:-21432}` 에만
> 바인드됩니다. `DTXWIKI_POSTGRES_HOST_PORT` 는 **포트 번호**(기본 21432)이며 주소가 아닙니다.
> 포트가 겹치면 이 값을 바꾸고, 다른 머신에서 접근해야 하면 SSH
> 터널(`ssh -L 21432:127.0.0.1:21432 ...`)을 사용하세요. `make migrate` 는 `dtxwiki bootstrap`
> 을 실행하므로 `DTXWIKI_DATABASE_URL` 을 따릅니다(위 `source infra/local/.env.example` 가 이를 설정). compose 기본 자격증명
> (`dtxwiki/dtxwiki`)은 dev 전용입니다. job queue 는 database-backed queue 를 씁니다.

## SQLite ↔ PostgreSQL 데이터 이전 (개발/실험)

> production PostgreSQL 지원은 아직 정식 범위가 아닙니다(개발/실험 한정). 기본·권장
> 경로는 SQLite 입니다.

backend/worker 를 모두 중지한 뒤 같은 Alembic revision 의 빈 PostgreSQL
DB 로 복사합니다.

```bash
make dev-db-up
set -a; source infra/local/.env.example; set +a
make migrate

.venv/bin/dtxwiki migrate-data \
  --from "sqlite+pysqlite:///$HOME/.dtxwiki/data/dtxwiki.sqlite" \
  --to "$DTXWIKI_DATABASE_URL" --dry-run

.venv/bin/dtxwiki migrate-data \
  --from "sqlite+pysqlite:///$HOME/.dtxwiki/data/dtxwiki.sqlite" \
  --to "$DTXWIKI_DATABASE_URL" --yes
```

`migrate-data`는 source/target Alembic revision 일치, target 비어 있음, SQLite source
lock 상태를 먼저 검사합니다. 중간 실패 후 같은 target 에 재시도하려면 `--force` 로
이미 들어간 primary key row 는 건너뛰고 idempotent 하게 복사합니다. 현재 범위는 전체
DB 복사이며 workspace 분할 이전, PG→SQLite, live read/write 중 이전은 미지원입니다.

## Docker 없이 데모 실행 (SQLite)

별도 데이터 경로를 지정하고 `dtxwiki` 하나로 서버와 작업 처리를 실행합니다.

```bash
make install
export DTXWIKI_DEMO_DIR="$(mktemp -d -t dtxwiki-demo-XXXXXX)"
export DTXWIKI_DATA_DIR="$DTXWIKI_DEMO_DIR"
export DTXWIKI_DATABASE_URL="sqlite+pysqlite:///${DTXWIKI_DEMO_DIR}/dtxwiki-demo.sqlite"
.venv/bin/dtxwiki bootstrap
.venv/bin/dtxwiki users add admin@example.com --password 'change-me-please'
.venv/bin/dtxwiki --no-open
```

## 로그인 및 서버 플러그인 SPI

외부 배포 패키지는 `dtxwiki.plugins` entry point로 `DtxwikiPlugin` 인스턴스 또는
이를 반환하는 인자 없는 factory를 내보냅니다. 이름은 소문자로 시작하는
`[a-z][a-z0-9_]*` 형식의 최대 47자이며, 배포자가 `DTXWIKI_PLUGINS`에서 명시적으로 선택해야
로드됩니다. core SPI는 `backend.spi.SPI_VERSION = "1.2"`, 로그인 method SPI는
`backend.spi.auth.AUTH_METHOD_SPI_VERSION = "1.0"`, LLM adapter SPI는
`backend.spi.llm.LLM_ADAPTER_SPI_VERSION = "1.0"`입니다. `requires_core`와
`requires_spi`는 각각 PEP 440 version specifier입니다.

예를 들어 private 패키지의 `pyproject.toml`에 다음 entry point를 등록합니다.

```toml
[project.entry-points."dtxwiki.plugins"]
company_login = "company_login.plugin:plugin"
```

해당 모듈은 공개 OIDC helper를 재사용할 수 있습니다. 이 예시는 별도 패키지의 최소
adapter이며, 공개 core가 `company_oidc` provider를 기본 등록하지는 않습니다.

```python
from backend.spi import Branding, DtxwikiPlugin
from backend.spi.auth_oidc import OidcMethodBase


class CompanyOidc(OidcMethodBase):
    descriptor = OidcMethodBase.describe(
        method_id="company_oidc",
        branding=Branding(label={"ko": "회사 계정으로 로그인", "en": "Company SSO"}),
    )


method = CompanyOidc()
plugin = DtxwikiPlugin(
    name="company_login",
    version="1.0.0",
    requires_core=">=0.2.1,<0.3",
    requires_spi=">=1.1,<2",
    auth_methods=lambda: (method,),
)
```

리디렉션 로그인 방법은 `Branding`으로 번역 문구, PNG 로고, 배경색과 글자색을
제공할 수 있습니다. 로그인 화면의 테두리를 꾸미려면 `backend.spi`의
`SignInButtonAppearance`를 `Branding.sign_in_button`에 전달합니다. `border_color`는
`#RRGGBB`, `border_radius`는 0–128 사이의 정수 CSS 픽셀 값입니다. 버튼의 크기와
배치는 Core가 관리합니다. 이전 Core도 지원하는 플러그인은 해당 표시 타입을
공개하는 Core에서만 `sign_in_button`을 전달합니다.

provider의 issuer·client ID·secret 참조와 계정 생성·연결 정책은
[운영 설정](DEPLOYMENT.md#별도-로그인-플러그인과-oidc-provider)에 둡니다. adapter는
`AuthMethodPlugin`의 `descriptor`, `validate_config`, `begin`, `complete`를 구현하고
검증된 `ExternalAssertion`을 반환합니다. core가 로그인 거래, 계정 연결과 native
session을 관리합니다. IdP access/refresh token을 core DB나 로그에 남기지 않습니다.
`backend.testing.spi_conformance.auth.assert_auth_method_contract`로 adapter의
기본 계약을 확인하고, 실제 IdP의 issuer·서명·nonce·PKCE 실패 경로는 패키지 자체
테스트로 검증합니다.

SAML adapter는 `protocol="saml2"`, `interaction="redirect"`, PKCE·nonce
`"unsupported"`, `id_token="none"`을 선언합니다. 현재 시작 요청은 HTTP Redirect만
지원하며 `begin()`은 출력 가능한 ASCII 1–512자의 `protocol_request_id`를 반환해야
합니다. core는 이 값을 callback에 전달하지만 SAML 서명·audience·recipient·시간·
`InResponseTo`·replay 검증은 adapter가 수행합니다. POST 응답은 core의 같은 사이트
후속 요청에서 처리합니다. `reauthentication=True`는 실제 강제 재인증과 검증된
`authenticated_at`을 제공할 때만 선언하세요. SAML conformance에는 서명·audience·
correlation 실패 fixture도 필요합니다.

`on_login(context: LoginContext) -> ProvisioningResult`는 불변 사용자 UUID·identity UUID·
provider·검증된 assertion을 받고 `WorkspaceRoleRequest` 목록만 반환합니다. Session이나
ORM 모델을 전달하지 않습니다. 운영자의 `provisioning_workspace_roles`는 workspace UUID별
`viewer`/`editor` 허용 목록입니다. core가 같은 계정 transaction에서 이를 검사해 없는
멤버십만 추가합니다. 기존 다른 역할은 유지하고 감사 기록을 남기며 역할 축소·삭제·owner·
server-admin 부여는 지원하지 않습니다. 잘못된 요청이나 hook 예외는 로그인 전체를
되돌립니다. 이는 신뢰된 in-process 플러그인 계약이며 코드 실행 sandbox가 아닙니다.
`on_identity_linked`와 `on_identity_unlinked` 알림은 commit 후 실행되며 실패가
계정 변경을 되돌리지 않습니다. credential 로그인과 사용자/provider 삭제 hook은
현재 공개 SPI 계약에 포함되지 않습니다. 웹 lifespan은 worker에서 실행되지 않습니다.

SSO 가입은 이메일 없이 완료합니다. 가입 전 대기 테이블·API·화면은 제공하지 않습니다.
`GET /auth/verification`은 확인 상태와 사용 가능한 방법을 조회하며 기간을 연장하지
않습니다. 본인 확인은 기본 60분이고 서버 설정으로 조정합니다. 확인 토큰은 링크
fragment에서 즉시 제거한 뒤 명시적인 JSON POST로 제출합니다. 미출시 proof v2를
account/admin 이메일 확인과 primary(비밀번호·동일 SSO identity) 확인으로 구분하고
안정적인 세션 ID에 묶습니다. remembered 갱신은 ID와 최초 auth_time을 보존합니다.
출시된 native session v1에는 서명 검증 후 결정적인 ID를 부여하며, 만료된 과거 proof나
이 브랜치의 이전 v2를 위한 별도 호환 reader는 두지 않습니다. native 세션 형식은
기존 v1을 유지합니다.

플러그인 worker handler는 `JobInput`, `WorkerContext`를 받고 `JobResult`를 반환합니다.
입력은 불변 JSON payload·job/workspace UUID·trigger·idempotency key이고 context는 현재
시각만 제공합니다. ORM·Session·내부 worker runtime은 전달하지 않습니다. 재시도 가능한
실패는 `RetryableJobError`, 영구 실패는 `PermanentJobError`로 구분하며 core가 lease·
ack·재시도 한도와 지연을 관리합니다. 작업은 중복 전달에 안전하게 구현해야 합니다.

선택 hook은 다음과 같습니다.

- `settings_model`: Pydantic 모델. 필드별 환경변수는
  `DTXWIKI_PLUGIN_<NAME>_<FIELD>`이며 알 수 없는 키는 거부합니다.
  `configure(model)`은 모든 플러그인의 설정 검증이 끝난 뒤 `Settings` 인스턴스당
  한 번 실행됩니다. CLI는 실행 단위로 Settings와 registry를 공유하고, update·rollback의
  환경 파일은 플러그인 탐색 전에 해석합니다.
- `mount() -> PluginMount`: `api_router`는 `/api/v1/ext/<name>` 아래,
  `ui_app`은 `/ext/<name>/` 아래에 core가 mount합니다. 임의 root route를
  등록하는 hook이 아니며, 기존 overlay의 `extra_mount`는 계속 지원합니다.
- `lifespan(app)`: async context manager. 기존 overlay lifespan 안에서 플러그인
  lifespan이 시작되고 core MCP lifespan이 이어집니다. 종료 순서는 반대입니다.
- `worker_handlers()`: 공개 `backend.spi.JobHandler`의 이름별 mapping.
  core 또는 다른 플러그인과 이름이 충돌하면 시작을 거부합니다. handler는 core의
  queue claim·완료·실패 transaction 규칙에 맞춥니다.
- `cli`: `typer.Typer` 인스턴스. `dtxwiki <name> ...` 아래에 등록합니다.
- `migrations`: `PluginMigrations(script_location, base, plane)`.
  `script_location/versions/`의 Alembic revision을 사용하며 `plane`은
  `control`만 지원합니다. 자체 `DeclarativeBase`만 사용하고 core 또는
  다른 플러그인 metadata로 향하는 FK를 만들지 않습니다. workspace plane이나
  `workspace_id`가 있는 테이블은 시작 시 거부합니다. 비활성화된 플러그인의
  데이터까지 blocker 집계와 workspace 삭제에 연결하는 수명주기가 필요하기
  때문입니다.
- `llm_adapters()`: `backend.spi.llm.LLMAdapterFactory` 목록. 아래 LLM adapter
  계약을 따릅니다.

LLM adapter 하나는 API 규격 하나를 구현합니다. `adapter_id`는 `<플러그인 이름>.<규격>`
형식이고 `builtin.` namespace는 core 전용입니다. `descriptor`는 구현 version, 표시
이름, 비밀이 아닌 연결 설정과 입력 전용 credential의 JSON Schema, 인코딩할 수 있는
공통 옵션(`COMMON_OPTIONS`)과 기본 HTTPS endpoint, 그리고 구현한 기능
`features`(`GenerationFeatures(streaming, steering)`, 기본값 없음)를 선언합니다.
steering은 streaming을 전제로 합니다. schema는 Draft 2020-12
형식이며 `$ref`·`$id`·anchor 없이 자기 완결적이어야 합니다. credential schema의
최상위는 `type: object`, `properties`, 선택적 `required`, `additionalProperties: false`만
사용합니다. 비밀 필드는 모두 최상위 properties에 선언합니다. `create(connection,
transport, model)`은 한 모델의 실행용 port를 만들고, port는 그 모델과 endpoint에서
실제로 제공하는 `features`를 노출합니다. 이 값은 descriptor의 선언을 넘을 수 없으며,
켠 기능마다 `stream(request, context, on_delta=)`(streaming)과
`stream_with_steering(request, context, on_delta=, next_steer=, on_steer=)`(steering)을
구현해야 합니다. registry는 등록과 port 생성 때 이 선언과 구현을 검사하고, core는 port가
노출한 기능만 호출합니다. streaming은 transport의 `open_sse`로 SSE 응답을 읽습니다.
`generate()`·`stream()`·`stream_with_steering()`은 각각 응답 생성을 최대 한 번 요청하고
(숨은 재시도나 이어 쓰기 없음, 지시는 그 응답이 진행되는 동안 보냅니다)
응답을 `CanonicalTextResult`(종료 유형·usage)로, 실패를 `LLMAdapterError`(code·delivery)로
정규화합니다. 요청이 설정하지 않은 옵션은 보내지 않고, provider 오류 문구는 예외에
담지 않습니다. 재시도·endpoint 정책·proxy·TLS와 모델 capability 검사는 core가 맡습니다.
adapter는 주입된 transport로만 통신하며 연결의 base URL 밖으로 요청하거나 URL에
credential을 넣을 수 없습니다(query parameter는 허용). 내장 OpenAI Responses의 steering만
OpenAI 공식 WebSocket endpoint에 직접 연결합니다. 웹 앱은 시작할 때 registry를
검증하고, worker와 CLI는 LLM adapter를 만들지 않습니다.
`backend.testing.spi_conformance.llm.assert_llm_adapter_contract`에 플러그인 이름과
provider 응답 fixture를 넣어 등록 검사와 `generate()` 계약을 확인합니다. Ask는 `DTXWIKI_LLM_PROVIDER` 기본 모델과
등록된 LLM 연결을 같은 `ModelBinding` 경로로 실행합니다.

플러그인 migration은 core head 적용 뒤 단일 DB에 실행되며 core가 제공하는
Alembic 환경과 별도 `alembic_version_<name>`을 사용합니다. 플러그인의 `env.py`는
실행하지 않습니다. 자동 migration이 꺼져 있으면 chain의 head 일치만 검증합니다.
현재 workspace별 물리 DB와 shard fleet migration은 지원하지 않습니다. 플러그인은
서버 프로세스에서 실행되는 신뢰된 코드이며 route namespace가 sandbox는 아닙니다.

## 테스트와 검증

```bash
make test                  # 전체 테스트
make lint                  # ruff(backend, tests, scripts) + frontend ESLint
make test-backend          # backend pytest (PYTEST_WORKERS 개 프로세스, 기본 4)
make test-backend-serial   # 같은 backend 스위트를 워커 없이 (parity canary)
make test-graph-view       # Graph View 확장 검증 (PR CI 밖, 요청 시 실행)
VENV=.venv make check-frontend # UI 변경 검증: frontend CI와 동일한 통합 검사
npm --workspace frontend run test -- --run   # frontend unit (vitest)
make test-packaged         # frontend bundle + wheel 빌드 후 packaged UI/API smoke
npm --workspace frontend run build           # frontend production build (tsc + vite)
make export-schemas && make gen-client       # OpenAPI/MCP schema + generated client 재생성
#   주의: export-schemas 는 shared/schemas/mcp/v1/ 의 top-level *.json 중
#   등록된 tool 이 아닌 stem 을 삭제합니다. 그 디렉터리는 tool 집합 그 자체이지
#   상위집합이 아니며, git diff 는 내용이 그대로인 stale 파일을 볼 수 없기 때문입니다.
make check-i18n            # i18n namespace 커버리지 + en/ko parity (= npm run check:i18n)
npm run lint:md            # markdown lint (markdownlint-cli2)
```

UI·공통 컴포넌트·CSS 변경의 검증에는 `VENV=.venv make check-frontend`를 사용합니다.
이 명령은 생성 schema/client, `tests/static` 전체, TypeScript, ESLint, 번역,
frontend unit, desktop, E2E helper self-runner를 순서대로 검사하고 실패하면 중단합니다.
frontend CI도 같은 명령을 실행합니다. UI 구조 검사 일부가 backend CI의
`tests/static`에 있으므로 Vitest만 통과한 결과를 UI 변경 전체 검증으로 취급하지 않습니다.
Node는 `.nvmrc`의 `22.18.0`을 사용합니다. Backend 기능 테스트와 실제 브라우저 E2E,
leak scan은 이 명령에 포함되지 않으며 별도 CI 작업과 검증 결과로 구분합니다.

일반 `CI` 워크플로(`.github/workflows/ci.yml`)는 pull request와 `main` push에서
leak scan, backend·static, frontend·desktop, 기본 E2E 검증을 실행합니다.
기본 E2E는 Chromium과 Firefox/WebKit 두 job으로 나누고, 브라우저·OS 의존성이
포함된 Playwright 공식 컨테이너에서 실행합니다. 컨테이너 버전은 `package-lock.json`의
Playwright 버전과 맞춰 함께 갱신합니다. Node는 기존 `22.18.0`을 사용합니다.
Graph (2K)는 일반 CI에서 제외하고 `Release checks`의 `graph-2k` job에서 실행합니다.
이 job은 `@pc10k`를 제외한 WebGL gate(`npm run test:graph-webgl -- --project=chromium`)와
`DTXWIKI_E2E_GRAPH_2K=1` 실제 API 2K spec을 돌립니다. WebGL gate의 `@pc10k`
케이스(`--project=chromium-pc10k`)는 같은 워크플로의 `graph-10k`가 담당합니다.
대규모 입력으로 처리량·상한을 확인하는 backend 용량 검사는 `release_scale` marker를 붙입니다. PR의 `make test-backend`는 이를
제외하고, `Release checks`의 `postgres-migration` job이 실행합니다(로컬:
`make test-backend-scale`).
실제 schema upgrade·downgrade·호환성 회귀 검사는 `release_migration` marker로 분리합니다.
일반 backend CI와 serial lane에서는 제외하고, `Release checks`에서
`VENV=.venv make test-migrations`로 SQLite·PostgreSQL을 함께 실행합니다. 일반 startup,
inventory 단위 테스트와 제품 테스트의 DB 준비 fixture는 PR 검증에 유지합니다.
`graph-2k`, `graph-10k`, `docker-frontend`, `packaging`, `postgres-migration`은 별도의
`Release checks` 워크플로(`.github/workflows/release-checks.yml`)에서 실행합니다.
`packaging` job에는 acceptance·release-gate 검증과 정제된 로그 업로드도 포함됩니다.

기본 branch에 워크플로가 반영되면 GitHub Actions의 `Release checks` → `Run workflow`에서
대상 branch를 선택해 [수동 실행](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)합니다.
`v*` tag push로 시작하는 `release`
워크플로는 같은 commit의 `Release checks`를 호출하고, 다섯 job이 모두 성공한 뒤
패키지 빌드와 PyPI·npm 게시, GitHub Release 생성을 진행합니다. 수동 `Release checks`
실행은 검증과 증거 업로드만 수행합니다.

### 테스트 추가 예산과 실행 범위

예산은 PR 단위로 적용하며, 독립된 실패 경로를 검증하는 케이스만 추가합니다.

| 변경 범위 | 신규 케이스 기본 예산 |
| --- | --- |
| 문서·타입·동작 보존 리팩터링 | 0건 |
| 일반 버그 수정·작은 기능 | backend 0–2건, 그중 DB·transport 합계 1건 이하 |
| 브라우저 고유 동작 | E2E 기본 0건. 하위 계층으로 검증할 수 없을 때 대표 여정 1건 이하 |

함수 수가 아니라 `parametrize`와 함수 내부 반복 입력도 셉니다. viewport·locale·writer
조합을 포함한 논리 케이스 수와 수집 건수를 함께 보고하고, E2E는 엔진별 실행 건수도
구분합니다. 이동·통합 시 추가·삭제·순증감을 각각 보고하며, 큰 반복문으로 예산을
우회하지 않습니다. Migration에는 아래의
[기존 예산](#migration-테스트-수-제한)을 적용합니다.

예산은 상한입니다. 테스트가 더 필요해 보이면 테스트를 줄이고, 주석·보고·답글로 예외를
주장하지 않습니다. 예외는 테스트를 쓰기 전에 오너가 승인한 경우에만 둡니다. 다음
테스트는 만들지 않습니다.

- 같은 결함에서 이미 실패하는 기존 테스트가 있는 검사. 먼저 찾고, 있으면 추가하지
  않거나 그 테스트에 assertion 하나만 더합니다. 기존 테스트 끝에 붙인 시나리오도
  신규 케이스로 셉니다.
- 여러 동작을 한 함수에 이어 붙인 긴 시나리오 테스트. 기능을 바꿀 때마다 함께 고쳐야
  하는 코드가 되어 이후 모든 변경을 느리게 합니다.
- 지원하는 설치에서 일어나지 않는 상황을 가정한 테스트. 미릴리스 개발 빌드만 남길 수
  있는 데이터, 일어날 수 없는 순서, 가상의 클라이언트·업그레이드가 여기에 해당합니다.
- 제거하거나 대체한 동작의 옛 시나리오. 해당 테스트는 삭제하거나 새 동작에 맞춥니다.

Graph View 확장 검증(`tests/graph_view/`, `frontend/src/features/graph/tests/extended/`)은
PR CI가 실행하지 않습니다. 펼친 묶음 재생과 지도 화면 상태처럼 경계 상황이 많은 기능의
핵심 회귀를 모으는 곳이며, graph 변경과 함께 `make test-graph-view`로 실행합니다. 이곳도
독립된 실패 경로만 두고, 중요한 이슈의 경계 상황을 한 테스트에 묶습니다.

backend 테스트만 바꾼 경우 변경 파일 실행과 `--collect-only` 전후 비교로 검증합니다.
공유 fixture·저장소·인증 파이프라인을 바꿨다면 전체 backend를 한 번 실행합니다.
변경한 `@cross-browser` E2E spec은 commit 전에 로컬에서 Chromium·Firefox·WebKit으로
한 번씩 실행합니다. 아직 push하지 않은 변경의 검증을 향후 CI에 맡겼다고 보고하지 않습니다.

중복 제거와 fixture 정리는 측정 전에는 실행 시간 개선으로 보고하지 않습니다.
추가 E2E 축소는 spec별 개수보다 CI의 테스트별 실행 시간을 확보해 우선순위를 정합니다.

UI 컴포넌트는 Storybook 으로 격리 확인할 수 있습니다(포트 6006):

```bash
npm --workspace frontend run storybook        # Storybook dev server
npm --workspace frontend run build-storybook  # 정적 Storybook 빌드
```

Playwright browser E2E:

```bash
npm run playwright:install
npm run test:e2e
# PR CI와 같은 project 분할. 아래 두 명령은 순서대로 실행합니다.
npm run test:e2e -- --project=chromium
npm run test:e2e -- --project=firefox --project=webkit
# Release checks의 graph-2k job과 같은 범위
npm run test:graph-webgl -- --project=chromium
DTXWIKI_E2E_GRAPH_2K=1 npm run test:e2e -- tests/e2e/workspace_graph_2k_real.spec.ts \
  tests/e2e/workspace_graph_reading_real.spec.ts tests/e2e/workspace_graph_first_view.spec.ts \
  --project=chromium
# 단일 spec / 패턴 / headed
npm run test:e2e -- tests/e2e/oauth_integrations.spec.ts
npm run test:e2e -- --grep "OAuth consent revoke"
npm run test:e2e -- --headed --grep "C5"
npm run test:e2e -- kosweep.spec.ts   # ko 화면 영어 누출 회귀 게이트(전 화면 sweep)

# 기본(standard) 프로파일은 Chromium 에서 전 spec, Firefox/WebKit 에서는
# 제목에 @cross-browser 가 붙은 spec 만 돌립니다. 그 태그는 엔진 동작 자체가
# 계약인 것들 -- CSS cascade/layout, 스크롤 동기화, CodeMirror 키 입력과 파일
# 선택, OAuth 리다이렉트 -- 을 뜻합니다. 전 spec × 3 엔진은 주간
# e2e-browsers 워크플로가 담당하고, 로컬에서는 아래로 돌립니다.
DTXWIKI_E2E_PROFILE=exhaustive npm run test:e2e

# 성공 경로 스크린샷과 합성 이미지는 기본적으로 만들지 않습니다. 실패한 테스트는
# screenshot/trace 를 남기며 CI 는 HTML report 와 함께 업로드합니다. 리뷰용 성공
# evidence 가 필요할 때만 아래 스위치를 켭니다.
DTXWIKI_E2E_EVIDENCE=1 npm run test:e2e -- kosweep.spec.ts
```

같은 checkout 에서 두 project 구성을 병렬 실행할 때는 `DTXWIKI_BACKEND_PORT` 와
`--output` 경로를 실행마다 다르게 지정합니다. 기본 `test-results` 는 각 실행이 시작할 때
정리하므로 공유하면 다른 실행의 산출물이 삭제될 수 있습니다. HTML reporter 를 사용하는
경우(`CI=true` 또는 `--reporter=html`)에는 `PLAYWRIGHT_HTML_OUTPUT_DIR` 도 각각 지정합니다.

`npm run test:e2e` harness 가 `tests/e2e/prepare_backend_db.py` 로 전용 DB 환경을
준비하므로 `npx playwright test` 직접 호출은 권장하지 않습니다. 임시/스크래치 spec 은
`tests/e2e/_*.spec.ts`(언더스코어 프리픽스)로 두면 git 추적·러너에서 모두 제외됩니다.

E2E 는 **단일 origin** 입니다. harness 가 실행마다 `VITE_API_BASE_URL=""` 로 SPA
production 번들을 그 run 의 임시 디렉터리(`DTXWIKI_E2E_STATIC_ROOT`)에 빌드하고,
backend 가 `DTXWIKI_STATIC_ROOT` 로 그것을 `http://127.0.0.1:${DTXWIKI_BACKEND_PORT}`
에서 API 와 함께 서빙합니다 — 패키징된 wheel 과 같은 모양입니다. E2E 에는 Vite dev
server 가 없고, `frontend/vite.config.ts` 의 `server.proxy` 는 `npm run dev` 전용
편의 설정입니다. 브라우저가 두 번째 origin 에 닿는 순간을 `tests/e2e/single_origin.spec.ts`
가 잡습니다. 번들 빌드에 매 실행 약 10 초가 추가되지만, dev server 기동 대기와
요청 시점 transform 이 사라집니다.

다른 로컬 backend 와 포트가 겹치면 전용 포트를 지정합니다.

```bash
DTXWIKI_BACKEND_PORT=21931 npm run test:e2e
```

> **ERR_NETWORK_CHANGED retry 레이어.** 일부 환경에서는 호스트 네트워크 변화로 브라우저 console 에
> `net::ERR_NETWORK_CHANGED` 가 한 번씩 나타납니다. `tests/e2e/network_retry.ts` 와
> `tests/e2e/fixtures.ts` 의 recovery 레이어가 이를 흡수하며, `tests/e2e/network_retry.test.mjs` 와
> `tests/static/test_e2e_evidence_integrity_contract.py` 가 그 범위를 고정합니다. 여러 번 연속·여러
> 머신에서 실행해 흡수 사례가 없음을 JSON reporter 로 확인하기 전에는 레이어를 넓히거나 지우지 마세요.

## 국제화(i18n) 워크플로

전 UI 는 i18next 기반 영어/한국어(en·ko)를 지원합니다. namespace 별 locale 파일은
`frontend/src/shared/i18n/locales/{en,ko}/<namespace>.json`(현재 14개), 기본 namespace 는
`shell`, 사용자 전환은 `dtxwiki.uiLanguage` localStorage 키입니다.

- 문자열을 추가할 때는 **en 과 ko 양쪽 JSON 에 같은 키**를 추가합니다(parity 필수).
  `make check-i18n` 이 누락/불일치를 잡습니다.
- `t("key", { defaultValue: "English" })` 트랩 주의: 키가 양쪽에 없으면 parity 는 통과하나
  ko 화면에 영어 defaultValue 가 그대로 노출됩니다. 라이브 `kosweep.spec.ts` 가 이를 잡습니다.
- enum/status 라벨은 `domainLabel(namespace, group, value)` 또는 `StatusPill`(공유
  `shell:status` map 으로 자체 번역)로 렌더합니다 — 원시 snake_case 를 직접 출력하지 마세요.

## 핵심 원칙

개발 중에는 repo checkout의 editable install을 기본으로 사용합니다.

```bash
make install
```

`make install`은 `.venv`를 만들고 다음 설치를 수행합니다.

```bash
.venv/bin/python -m pip install -e ".[dev]"
npm install
```

Python backend, CLI, MCP, worker 코드는 editable install이므로 일반적인
`.py` 파일 변경은 다시 install하지 않아도 반영됩니다. 다만 이미 실행 중인
process는 새 코드를 읽지 않으므로 backend와 worker는 재시작해야 합니다. MCP client가
tool catalog를 cache했다면 backend 재시작 후 연결을 다시 초기화하세요.

### Graph projection writer 계약

`services/indexing/edge_projection.py`는 typed row, Workspace·edge-kind 소유
범위와 reconcile 결과를 공통으로 정의합니다. 모든 입력을 변경 전에 검사하며
기존 row ID, no-op 상태와 usage의 지원 횟수·최초 관찰 시각을 보존합니다.
관계 추출, 인용 발행, 읽기 pair 집계와 observation은 각 producer가 소유합니다.

관리자 rebuild producer는 `graph_cache.lock_edge_projection_workspace()`로
Workspace 행을 먼저 잠근 뒤 maintenance barrier를 잡고 edge를 조회·수정합니다. 읽기 usage
hook은 새 per-call 행의 `viewed + succeeded + focused-read tool`만 처리하며,
인용 등록·재시도를 열람 집계에서 제외합니다. 대화 행 잠금으로 같은 대화의 집계를
직렬화합니다. PostgreSQL에서는 maintenance
barrier를 공유 모드로 대기 없이 확인하고, 보이는 관계의 identity·지원 횟수·가중치·
provenance가 바뀔 때만 Workspace revision 잠금을 잡아 같은 트랜잭션에서 올립니다.
최초·마지막 관찰 시각만 바뀌면 revision을 유지하며, 잠금과 revision 갱신은
Workspace의 일반 `updated_at`을 바꾸지 않습니다.

읽기 집계는 원본 trace를 flush한 뒤 savepoint에서 새 열람 한 건만 처리합니다.
Cursor 이전 시각의 지연 열람이나 미처리 backlog는 요청 안에서 재생하지 않고,
원본 기록을 보존한 채 repair job으로 넘겨 worker가 재생·복구합니다. maintenance
충돌이나 집계 오류도 같은 방식으로 파생 집계를 복구합니다. Reindex는 처음 잠근
대화 집합에 속한 동일한 원본 스트림으로 pair counter와 cursor·ordinal을 재구축한
뒤 전체 edge projection을 한 번 반영합니다. 잠금 집합 확정 후 생긴 대화는 이
집계에서 제외하며, 보존된 원본을 일반 열람·repair 경로에서 처리합니다. 대화별
재처리도 한 번 가져온 원본으로 변경 전후를 계산합니다. 누적 지원 횟수는 저장 시
감쇠하지 않으며, 표시 순위와 중요도 계산에서 각각 정한 포화 함수를 적용합니다.

현재 schema head는 release manifest에서 읽습니다. 이미 배포된 revision은 수정하지
않습니다. 여러 브랜치의 후속 migration은 merge revision으로 연결하고 schema·model
일치를 검사합니다. 0.2.1·0.2.3·0.3.1의 미배포 migration 통합과 0.2.1·0.2.3의 개발 DB
전환은 아래 릴리스 migration 안내를 따릅니다.

## 설치 방식별 업데이트 방법

| 설치 방식 | 코드 변경 반영 방법 | 재설치 필요 조건 |
| --- | --- | --- |
| 개발 checkout `.venv` editable install | process 재시작 | Python dependency, console entry point, package metadata 변경 시 |
| `make backend-dev` | `uvicorn --reload`가 backend Python 변경을 reload | dependency/schema/static bundle 변경 시 |
| `make frontend-dev` | Vite HMR이 frontend source 변경을 반영 | `package.json` 변경 시 `npm install` |
| local wheel install | wheel rebuild 후 재설치 | 항상 필요 |
| `pipx` 또는 `uv tool` install | wheel 또는 project를 다시 install | 항상 필요 |
| npm 실행기 `npx @dtxsuite/dtxwiki` | PyPI 게시본만 실행하므로 checkout 변경은 반영되지 않음([npm 실행기 패키지](#npm-실행기-패키지-dtxsuitedtxwiki) 참고) | 새 버전 게시 |
| MCP HTTP client 등록 | endpoint URL과 server name이 그대로면 보통 재등록 불필요 | endpoint URL, 인증 방식 또는 client 설정 위치가 바뀐 경우 |

## 개발 checkout에서 코드 변경 후 반영

Backend Python 코드만 바꾼 경우:

```bash
# backend dev server 사용 중이면 reload가 자동으로 동작합니다.
make backend-dev
```

`dtxwiki --no-open`을 실행 중이었다면 `Ctrl+C`로 종료한 뒤 다시 실행합니다.
함께 실행된 worker도 이 과정에서 교체됩니다.

```bash
.venv/bin/dtxwiki --no-open
```

외부 process manager로 worker를 따로 관리할 때만 웹 서버에
`DTXWIKI_WORKER_MODE=external`을 지정하고 `dtxwiki-worker run`을 실행합니다.
systemd/production Compose 설정은 이 구성을 자동으로 적용합니다.
`make backend-dev`나 ASGI 직접 실행은 기존처럼 worker를 따로 실행합니다.

Python dependency나 `pyproject.toml`의 entry point를 바꾼 경우:

```bash
.venv/bin/python -m pip install -e ".[dev]"
```

Node dependency를 바꾼 경우:

```bash
npm install
```

Database migration이 추가된 경우:

```bash
# SQLite packaged/dev default path
.venv/bin/dtxwiki bootstrap

# PostgreSQL local compose path
make dev-db-up
set -a
source infra/local/.env.example
set +a
make migrate
make seed
```

Never edit a published Alembic revision. The 0.2.1 release consolidates the
unpublished revisions after 0.1.4 while retaining the head `5b7e5c149279`.
If a development database is at a removed intermediate revision, use its original
checkout to upgrade to that head before switching code, then back up and verify
the database. A disposable test database may instead be recreated at a separate
explicit path. Do not delete the normal data directory or use `alembic stamp`
to bypass compatibility checks. Alembic tracks revision identity and does not
rerun a changed implementation for a database already at its head.

For 0.2.3, the unpublished Labs and Inbox changes are consolidated into
`00ba02774c4a_release_0_2_3.py`, directly after the published `5b7e5c149279`
boundary. A development database already at `00ba02774c4a` has the same final
schema and does not rerun the migration. The removed intermediate revision
`fec23ff328e6` is unsupported: use the original checkout to upgrade it to
`00ba02774c4a`, then back up and verify the database before switching code.
Do not use `alembic stamp` to bypass this requirement.

For read-only revision evidence, use explicit targets instead of `bootstrap` or
`alembic upgrade`:

```bash
export DEV_DATABASE_URL="$DTXWIKI_DATABASE_URL"
dtxwiki db revision-inventory \
  --target-env postgres=DEV_DATABASE_URL \
  --sqlite-file local="$HOME/.dtxwiki/data/dtxwiki.sqlite" \
  --json
```

SQLite is opened with URI `mode=ro`, verified `query_only`, and one explicitly pinned read
transaction; PostgreSQL is inspected in one verified repeatable-read, read-only transaction.
The PostgreSQL integration test is skipped unless
`DTXWIKI_POSTGRES_MIGRATION_TEST_DATABASE_URL` is
configured. Inventory output is evidence
of current stamps and schema markers, not proof of historical absence and not migration
approval. A supplied backup manifest is fully integrity-checked; a revision recorded by a
manifest without a matching included database checkpoint remains a manifest-only claim.
Manifest integrity and content are rechecked after the database probe. For an included
SQLite checkpoint, the inward request also carries the manifest-recorded main-file size and
SHA-256. The adapter opens a stable no-follow read handle, pins a real SQLite SHARED read,
queries exact `journal_mode=delete`, and streams one stable-handle digest while SHARED is
pinned, in addition to whole-manifest integrity verification before and after the probe. It
rechecks handle identity, header, and sidecar absence before and after inspection while the
transaction remains pinned. Digest mismatch or unverifiable binding is unsafe exit `4`,
never an observed stamp. The stable-handle digest is not capped by the database query timeout
because valid backup checkpoints can be large. Keep the backup tree quiescent and
access-controlled during the command; same-privilege raw writes that bypass SQLite locks
require an OS/storage read-only snapshot or a new backup export.

The dependency direction is `backend/cli/commands/db.py` (composition) → the inward-owned
ports/use case in `backend/services/ops/db_revision_inventory.py`. Alembic graph, filesystem
backup, and SQLAlchemy database adapters depend on those ports, never the reverse;
`tests/static/test_db_revision_inventory_boundaries.py` enforces that boundary.

SQLite WAL readers may update transient lock state or metadata in an existing `-shm` file,
but must not change durable database/WAL bytes or create missing sidecars. A WAL-mode main
file whose `-wal`/`-shm` pair is absent is inconclusive even when its manifest hash matches:
the missing WAL could contain a newer stamp. Current `create_backup` output is normalized to
a standalone DELETE-journal checkpoint; re-export older WAL-header-only backups before using
them as revision evidence. Manifest-backed database evidence also rejects adjacent `-wal`,
`-shm`, or `-journal` files, even if a schema-v1 manifest lists and hashes them: schema v1
does not define a restorable multi-file SQLite snapshot contract. Inventory live WAL
databases only with their existing sidecars.

REST OpenAPI, MCP schema, 또는 generated frontend client가 바뀐 경우:

```bash
make export-schemas
make gen-client
```

Workspace 브라우저 경로와 등록된 landing alias는
`backend/domain/browser_routes.py`에서 정의합니다.
경로를 변경한 뒤 `.venv/bin/python scripts/export_browser_routes.py`로 프런트엔드
계약을 재생성합니다. 라우터와 본문 링크 판정은 이 계약을 사용하며,
`make check-frontend`가 생성물의 일치를 검사합니다. 경로 판정과 접근 권한 검사는
분리되어 있고, 기존 화면의 인증·권한 gate가 접근 여부를 결정합니다.
등록 경로는 permalink를 포함해 대소문자·trailing slash·UUID decoding 규칙을
같이 적용합니다. 브라우저 이동과 저장 시 확장하는 짧은 참조는 같은 매처를 쓰되,
workspace가 없는 짧은 참조는 브라우저 진입 경로로 허용하지 않습니다.
MCP/OKF의 page 입력은 기존의 정확한 identity 형식을 유지합니다.
생성 링크 label의 문자 보존은 `shared/fixtures/context_link_rewrite_vectors.json`을
backend 정규화 테스트와 실제 MarkdownView 렌더링 테스트가 함께 검증합니다.

## Frontend 변경 반영

개발 서버로 보는 화면은 Vite dev server가 source 변경을 바로 반영합니다.

```bash
make frontend-dev
```

반면 `.venv/bin/dtxwiki --no-open`으로 여는 packaged server는
`backend/static`의 bundled frontend를 serve합니다. Frontend source를 바꾼 뒤
packaged server 화면에서도 확인하려면 bundle을 다시 생성해야 합니다.
`backend/static/`은 Git에서 추적하지 않는 로컬 생성 산출물입니다.

```bash
make bundle-frontend
.venv/bin/dtxwiki --no-open
```

`backend/static`은 Vite 생성 산출물이므로 `git pull` 만으로는 갱신되지 않습니다. frontend source가
바뀐 커밋을 다른 checkout 에서 확인하려면 그 checkout 에서 `make bundle-frontend` 를 다시 실행한 뒤
backend 를 재시작하세요. 반영 여부는 `curl -fsS http://127.0.0.1:21080/` 가 가리키는
`index-*.js`/`index-*.css` hash 가 새로 빌드한 파일과 같은지로 확인합니다.

wheel까지 검증하려면 다음을 사용합니다.

```bash
make test-packaged
```

## Docker image build와 private registry

공개 `Makefile`은 로컬 이미지 빌드까지만 제공합니다.

```bash
make docker-image
make docker-build
```

기본 이미지 태그는 `dtxwiki:<git-describe>` 형식입니다. 내부 registry 주소,
push target, 운영자별 tag policy는 Git에 커밋하지 않는 `Makefile.local`에만
둡니다. `Makefile.local`은 `.gitignore`에 포함되어 있으며, 공개 `Makefile`은
마지막에 이 파일을 optional include합니다.

예시:

<!-- markdownlint-disable MD010 -->

```make
.PHONY: docker-push docker-build-push

DOCKER_REGISTRY ?= registry.example.internal
DOCKER_IMAGE_NAME ?= dtxwiki
DOCKER_IMAGE := $(DOCKER_REGISTRY)/$(DOCKER_IMAGE_NAME):$(DOCKER_TAG)

docker-push:
	$(DOCKER) push $(DOCKER_IMAGE)

docker-build-push: docker-build docker-push
```

<!-- markdownlint-enable MD010 -->

## 릴리스 버전 관리

현재 앱 버전의 원본은 `pyproject.toml`의 `[project].version` 하나입니다.
버전 변경은 다음 명령으로 수행합니다. `X.Y.Z`는 실제 배포할 숫자 버전으로 바꾸세요.

```bash
make version
make set-version VERSION=X.Y.Z
make check-version
```

`set-version`은 Desktop·npm·agent plugin manifest, 두 lock 파일의 자체 패키지 버전,
OpenAPI와 README의 현재 앱 버전 표기를 함께 갱신하고 editable 설치 metadata를 동기화합니다. 의존성 버전은
갱신하지 않습니다. 버전을 직접 고친 뒤에는 `make sync-version`으로 같은 생성물을 갱신합니다.
OpenAPI export는 설치된 패키지의 오래된 버전이나 `DTXWIKI_APP_VERSION` 대신 소스 버전을
사용합니다. CLI와 실행 중인 서버는 계속 설치 metadata와 runtime 설정을 사용합니다.

`make set-version VERSION=0.3.1-rc.1`로 사전 릴리스를 준비하고 `v0.3.1-rc.1` 태그로
기존 release workflow를 실행합니다. `-alpha.N`, `-beta.N`, `-rc.N`을 사용할 수 있습니다.
Git 태그와 npm에는 `0.3.1-rc.1`, PyPI 패키지와 `uv.lock`에는 `0.3.1rc1`을 사용합니다.
사전 릴리스는 npm의 `next`와 GitHub의 prerelease로 게시됩니다. `npm`의 기본 설치는
계속 `latest`를 사용합니다. 지정한 사전 릴리스는 다음과 같이 설치할 수 있습니다.

```bash
pipx install dtxwiki==0.3.1rc1
npx @dtxsuite/dtxwiki@0.3.1-rc.1
```

`README.md`, `README.ko.md`, `npm/dtxwiki/README.md`는 직접 편집합니다. 템플릿은 없으며
동기화 도구는 설치 명령·wheel 이름·릴리스 태그 링크·현재 버전 안내의 앱 버전 패턴만 제자리에서
바꿉니다. 다른 본문과 과거 기록·앵커는 보존합니다. Docs의 지원 시리즈 경로는 앱 버전과 별도로
확인하세요. CI의 `check-version`은 파일을 수정하지 않고 현재 버전 참조의 불일치를 거부합니다.

README 이미지는 `dev/.github/assets/readme/`의 URL을 유지합니다. 이미 배포된 PyPI 설명과
릴리스 태그를 수정하지 않으며, 앞으로도 같은 URL을 사용하는 과거 릴리스 페이지를 위해 해당
asset 파일 이름과 경로를 유지하세요.

CHANGELOG의 과거 릴리스, 운영 증거, DB schema 경계와 백업의 당시 버전은 자동 치환하지
않습니다. DB 변경은 아래의 `unreleased` 절차를 따릅니다. 이 명령은 Git 태그 생성, push,
registry 게시를 수행하지 않습니다.

### Changelog와 GitHub Release 본문

릴리스 브랜치에서 이전 릴리스 태그 또는 커밋 이후의 변경을 간결한 PR 목록으로 생성합니다.
첫 명령은 미리보기이며, `make changelog`는 `CHANGELOG.md`의 `Unreleased`만 교체합니다.
과거 릴리스 항목은 보존합니다. 태그가 로컬에 없으면 이전 릴리스 커밋을 지정할 수 있습니다.

```bash
.venv/bin/python scripts/changelog.py generate --since v0.2.4
make changelog SINCE=v0.2.4
```

생성기는 Conventional Commit의 종류별로 변경을 묶고, 제목의 `(#123)` 또는 `#123`을
PR 링크로 변환합니다. 일반 PR merge는 본문의 제목과 merge의 PR 번호로 한 번만 기록합니다.
Release 병합과 릴리스 준비 커밋은 생략하되, 병합 안의 실제 변경은 읽습니다.
PR 번호가 없는 변경은 커밋 링크로 남깁니다. Git 이력만 읽으며 GitHub API는 필요하지 않습니다.
Conventional Commit의 `!` 또는 본문의 `BREAKING CHANGE:`는 `Breaking` 표시로 보존합니다.

PR 제목만으로 부족한 내용은 두 곳에 직접 적습니다. 릴리스 전체의 호환성·업그레이드 안내와
MCP tool contract revision별 클라이언트 조치는 `### Important changes`에 적습니다.
특정 PR의 보충 설명은 해당 항목 아래 두 칸 들여쓴 하위 목록으로 적습니다.
재생성해도 `Important changes`와,
같은 PR·커밋 링크가 다시 생성된 항목 아래의 들여쓴 줄은 유지합니다. 그 밖의 `Unreleased`
수동 편집은 덮어쓰므로, 재생성은 버전 확정 전에 실행합니다.

검토를 마치면 기존처럼 `## Unreleased`를 `## X.Y.Z — YYYY-MM-DD`로 바꿉니다.
사전 릴리스용 항목은 `## 0.3.1-rc.1 — YYYY-MM-DD`처럼 태그의 버전을 사용합니다.
GitHub Release 본문은 다음 명령으로 미리 볼 수 있습니다.

```bash
.venv/bin/python scripts/changelog.py notes --version X.Y.Z
```

Release workflow는 PyPI·npm 게시 전 build job에서 태그 버전과 일치하는 항목 하나를 찾아
설치 안내, 태그 시점의 CHANGELOG 링크와 함께 GitHub Release 본문을 만들고 artifact로
전달합니다. 항목이 없거나 비어 있거나 둘 이상이면
경고를 남기고 설치 안내와 CHANGELOG 링크만으로 본문을 만들며, 릴리스는 중단하지 않습니다.
게시 단계에서 파일을 수정하거나 PR 목록을 다시 생성하지 않습니다.

#### Changelog 작성 규칙

독자는 업그레이드하는 운영자와 REST·MCP 클라이언트입니다. 관찰할 수 있는 동작과 필요한
조치만 적고, 구현 방식은 적지 않습니다.

- PR에서 `Unreleased`를 고칠 때는 생성기와 같은 형식으로 적습니다. 해당 종류의
  `### Features`·`### Fixes` 등에 `- **scope**: PR 제목 ([#N](https://github.com/dtxSuite/dtxWiki/pull/N))`
  항목을 두고, 보충 설명은 그 아래 두 칸 들여쓴 하위 목록으로 적습니다. 링크 없는 목록이나
  새 소제목은 재생성할 때 사라집니다.
- `### Important changes`에는 릴리스 전체에 해당하는 안내만 적습니다.
  - DB schema: 새 migration의 revision ID와 앞선 head를 적고, 없으면 직전 릴리스의
    schema를 그대로 쓴다고 적습니다.
  - 업그레이드 경로·되돌리기 제약·필요한 백업을 적습니다.
  - MCP tool contract: 바뀐 revision 번호, 직전 배포본의 revision, 클라이언트가 할 일을
    적습니다.
- 한 사실은 한 곳에만 적습니다. 업그레이드 조치는 `Important changes`에, 기능 설명은
  해당 PR 항목 아래에 둡니다. 같은 revision의 MCP 변경은 한 항목으로 합칩니다.
- 화면과 같은 용어(병합, 리뷰, 거절, 변경 요청, 게시)를 씁니다. 코드 식별자, API 필드,
  명령, revision ID는 백틱으로 감쌉니다.
- 버전을 확정한 뒤 PR이 더 들어오거나 릴리스 브랜치를 rebase하면 해당 버전 항목 전체를
  다시 검토합니다. 특히 schema·MCP revision·업그레이드 경로 서술이 새 변경과 맞는지,
  README·DEPLOYMENT.md의 같은 서술과 맞는지 확인합니다.
- 배포된 버전의 항목은 고치지 않습니다.

### MCP tool contract revision

서버는 현재 도구 카탈로그에서 digest를 계산합니다. `make set-version`은 직전 배포
태그의 digest와 비교해, 같으면 해당 태그의 revision을 사용하고 다르면 1을 올립니다.
같은 버전으로 다시 실행할 때도 직전 배포 태그를 기준으로 계산합니다. 개발 PR에서는
revision을 수정하지 않습니다.

버전을 확정하기 전에 직전 배포 태그가 로컬에 있어야 합니다. 도구는 현재 릴리스
계보에서 대상 버전보다 앞선 태그를 찾습니다. 배포 job은 전체 Git 이력과 태그를
가져오고, wheel과 sdist 각각에서 실제 카탈로그의 digest와 기록된 revision을 검증합니다.

revision이 바뀌면 릴리스 준비 때 CHANGELOG의 `Important changes`에 클라이언트
안내를 한 항목으로 기록합니다. `make sync-version`은 앱 버전 참조를 갱신합니다.

### 릴리스 migration 확정

릴리스 브랜치에서는 다음 순서로 배포할 migration을 확정합니다.

1. `make set-version VERSION=X.Y.Z`로 배포할 앱 버전을 정합니다.
2. `versions/unreleased/`의 revision을 `versions/v<major>_<minor>/`로 옮기거나 통합합니다.
   보조 모듈도 `revision_modules/unreleased/`에서 해당 릴리스 그룹으로 옮기고 import 경로를
   고칩니다. 배포된 revision과 helper는 보존하고, 두 `unreleased/` 디렉터리의 잔여 파일과
   빈 `__init__.py`도 제거합니다.
3. DB 변경이 있으면 `release_manifest.json`에 해당 앱 버전과 최종 head를 기록합니다.
   사전 릴리스는 해당 버전의 별도 경계가 없으면 대상 정식 릴리스의 경계를 사용합니다.
4. 배포할 파일을 확정한 뒤 `frozen_revisions.json`의 고정 해시를 갱신합니다.
5. `make build-wheel`로 새 산출물을 만들고 `make verify-release-artifacts`로 검증합니다.

DB 변경이 없는 patch에는 새 schema 경계가 필요하지 않습니다. 릴리스 검증기는 wheel과
sdist에 `unreleased/` 파일이 남아 있으면 거부합니다. 개발 산출물에는 이를 허용합니다.

## 외부 서버용 wheel artifact 만들기

릴리스 wheel은 PyPI 에서 받을 수 있으므로 일반 운영자는 이 절차가 필요 없습니다. 소스에서 직접 만든 wheel
(예: 미게시 변경 검증, 사설 mirror 배포)은 Linux/WSL2/CI에서 다음 순서로 만듭니다. Node.js 22.18+가
필요합니다.

```bash
git status --short                         # 의도하지 않은 변경이 없는지 확인
git describe --always --dirty
make install
npm run playwright:install                 # release build machine에서 최초 1회
make test-packaged                        # frontend + wheel build, packaged UI/API smoke

# 검증은 wheel 파일이 아니라 dist 디렉터리를 받으며, 이전 빌드 잔여물이 섞이지 않도록 깨끗한 dist 에서 합니다.
rm -rf dist && make build-wheel
.venv/bin/python scripts/verify_wheel_artifact.py dist
WHEEL="$(find dist -maxdepth 1 -name 'dtxwiki-*.whl' -print -quit)"
sha256sum "$WHEEL" infra/prod/install.sh
```

`verify_wheel_artifact.py`의 기본 검사는 wheel과 sdist의 SPA 번들, index HTML이 참조하는
asset, alembic.ini, 배포된 migration·직접 초기화·helper의 고정 해시를 확인합니다.
추출본 안에서 Alembic graph를 실제로 걸어 단일 head와 기존 release manifest의 정합성을
검증하며, 개발 산출물의 `unreleased/` migration은 허용합니다.

릴리스 브랜치에서 버전과 migration을 확정한 뒤에는 `make verify-release-artifacts`를
실행합니다. 이 명령은 태그 시점의 릴리스 워크플로와 같이 `--release-version`을 전달해
패키지 버전, 확정된 schema 경계와 head의 일치, `unreleased/` 파일이 남지 않았는지도
검사합니다.

인자는 dist 디렉터리이며 wheel 경로를 넘기면 사용법 오류(exit 2)입니다.
이미 만든 `dist/` 에 이전 빌드가 있으면(`make build-wheel` 은 그것을
`dist/prev/` 로 옮깁니다) 검사 대상이 모호해지므로 위처럼 `rm -rf dist` 로 시작하세요.

개발 중인 migration은 `backend/migrations/versions/unreleased/<id>_<description>.py`
형식으로 관리합니다. 이름은 CHANGELOG의 `Unreleased`와 같은 배포 전 상태를 뜻합니다.
앱 버전과 다음 배포 버전을 추측해 연결하지 않습니다. ID는 Alembic이 생성하고, 실행 순서는
`down_revision`으로 결정합니다. DB 변경이 없는 릴리스에는 새 migration이 필요하지 않습니다.
새 파일은 버전 인자 없이 다음 명령으로 생성합니다.

```bash
.venv/bin/python scripts/new_migration.py -m "add workspace settings"
```

보조 모듈이 필요하면 `revision_modules/unreleased/<id>_add_workspace_settings/`에
두고, migration 파일에서 import합니다. Python import 경로로 쓸 패키지 이름이
숫자로 시작하는 경우에는 앞에 `_`를 붙입니다. `versions/` 아래에는 실행 가능한
revision 파일만 둡니다. 개발 중인 파일은 수정·통합할 수 있으며 `frozen_revisions.json`에
추가하지 않습니다. 릴리스 때 위 절차로 그룹·최종 head·배포 해시를 확정합니다. 이미 배포된
migration은 수정하거나 다시 합치지 않습니다. Alembic은 하위 디렉터리를 재귀 탐색하므로
`unreleased/`를 위해 별도 설정을 추가할 필요는 없습니다.

여러 브랜치에서 같은 head 뒤에 migration을 추가한 경우에는 기존 revision을
유지하고, 두 revision을 부모로 지정한 병합 revision을 추가합니다. 최종 그래프는
head가 하나여야 합니다. 기존 DB 업그레이드는 고정된 core revision
`efcbcf724889`의 이력을 보존하고, 새 설치는 아래의 직접 초기화 경로를 사용합니다.
패키지 검증기는 각 그래프와 고정 파일의 해시를 함께 확인합니다.

새 DB의 `upgrade head`는 `initialization/versions/v0_3/c3d2e4f601ab_initial_schema.py`로
v0.3.1 schema를 직접 생성한 뒤 후속 revision `002398e0fcdc`를 적용합니다.
SQLite·PostgreSQL의 기준 DDL은 `initialization/schema/`에 고정되어 있습니다.
비어 있음이 증명된 DB에서만 이 경로를 선택하며, 직접 초기화에서는 과거 table
rebuild·backfill이나 현재 ORM metadata를 실행하지 않습니다. 후속 schema 변경은
현재 head 뒤에 추가해 초기화 경로에서도 이어서 적용합니다.

기존 DB의 upgrade graph는 배포된 릴리스 경계 하나로만 이어집니다.

```text
bd62193d5cf6 (0.0.1) → efcbcf724889 (0.1.1·0.1.2) → 19db79d3e622 (0.1.3)
  → eb86fdacb1bb (0.1.4) → 5b7e5c149279 (0.2.1·0.2.2)
  → 00ba02774c4a (0.2.3·0.2.4)
  → c3d2e4f601ab (0.3.1) → 002398e0fcdc (0.3.2)
```

`versions/v0_1/eb86fdacb1bb_release_0_1_4.py`는 v0.1.4 태그의 파일과 같습니다.
`versions/v0_2/5b7e5c149279_release_0_2.py`는 0.1.4가 이미 적용한 로그인·계정
보존·Review 변경을 반복하지 않고 나머지 v0.2 변경만 적용합니다. downgrade는 0.1.4
schema로 정확히 돌아가며 0.1.4의 외부 로그인·계정 보존 데이터를 유지합니다. 상대
대상(`upgrade +1`, `downgrade -1`)도 이 graph를 따릅니다.

0.2.1 패키지는 같은 `5b7e5c149279`를 개발 전용 index revision `ef53a0a7061c` 뒤에
두었습니다. `ef53a0a7061c`는 어떤 릴리스의 head도 아니며 배포에서 제거했습니다.
`RETIRED_REVISION_IDS`에 있으므로 이 stamp는 지원하지 않는 revision으로 거부됩니다.
0.2.1은 이 revision을 한 upgrade transaction 안에서만 거쳤으므로, Alembic 명령으로
직접 지정하지 않았다면 이 stamp는 남지 않습니다. 그 경로로 `5b7e5c149279`에 도달한
DB는 schema가 같아 그대로 인식합니다.

0.2.3은 미배포 Labs·Inbox 변경을 `00ba02774c4a_release_0_2_3.py` 하나로 통합해
Workspace의 Labs 정책 컬럼과 Archived Inbox 조회용 partial index를 추가합니다.
DB가 이미 `5b7e5c149279`이면 0.2.1 migration을 다시 실행하지 않고 이 단일 후속
migration만 적용합니다. 배포된 0.2.2 경계와 그 이전 고정 파일은 바꾸지 않습니다.
0.2.2는 DB 변경이 없어 0.2.1의 schema 경계를 사용합니다.
최종 schema와 ID를 유지하므로 개발 DB가 이미 `00ba02774c4a`이면 그대로 인식합니다.
제거된 `fec23ff328e6`은 `RETIRED_REVISION_IDS`에 등록하여 거부하며, 해당 DB는
원래 checkout으로 `00ba02774c4a`에 도달하고 백업·검증한 뒤 전환합니다.
제거된 미배포·개발 revision의 DB는 원래 checkout으로 먼저 최종 head에 도달하고,
백업과 schema 검증을 마친 뒤 전환합니다. 임의로 stamp를 바꾸지 않습니다.

0.3.1은 미배포 변경을 `v0_3/c3d2e4f601ab_release_0_3_1.py` 하나로 통합합니다.
0.2.3·0.2.4 DB는 `00ba02774c4a`에서 직접 이 revision을 적용합니다.
공유 초안 변환 후 롤백은 업그레이드 전 백업을 복원합니다. 새 설치용 초기화는
v0.2.1 기준 snapshot을 삭제하고 v0.3.1 schema snapshot으로 교체했습니다.

지원되는 업그레이드 시작점은 최소 v0.1.2부터 유지합니다. v0.1.2의
`efcbcf724889`, v0.1.3의 `19db79d3e622`, v0.1.4의 `eb86fdacb1bb`에서 현재 head로
직접 업그레이드할 수 있어야 합니다. 현재 head까지 연결된다는 검사에 더해,
이전 버전의 데이터가 있는 DB를 시작 경로로 업그레이드하는 회귀 검증을 유지합니다.

초기 schema snapshot의 재현은 `scripts/generate_initial_schema.py`를 사용합니다.
SQLite·PostgreSQL의 별도 빈 테스트 DB를 대상으로 `--database-url-env`와 `--output`을
지정합니다. 이 도구는 `INITIALIZATION_REVISION`까지 release chain을 실제로 실행해
reference DB를 만든 뒤 최종 DDL을 추출합니다. 각 단계 뒤에 대상 DB의 stamp를
확인하며, migration이 그 DB에 적용되지 않았으면 파일을 쓰지 않고 실패합니다.
연결마다 새 DB가 되는 SQLite `:memory:`가 이 경우입니다. snapshot을 바꾸면
초기화 revision과 `frozen_revisions.json`의 해시를 함께 갱신합니다.

### Migration 테스트 수 제한

새 migration의 기본 예산은 DB별 upgrade → downgrade → re-upgrade 시나리오
1건, SQLite·PostgreSQL 합계 **2건 이하**입니다. `parametrize`로 생성되는
실행 건수도 포함합니다. 데이터 보존, 기본값, 제약조건은 같은 시나리오에서
검증하고 각 중간 단계의 assertion을 유지합니다. 컬럼·입력값·단계·부모 revision마다
별도의 전체 migration 테스트를 만들지 않습니다. 여러 부모를 지원하면 가능할 때
DB 하나를 순서대로 업그레이드하면서 각 부모 상태를 확인합니다.

SQL 생성·입력 경계·변환 규칙처럼 Alembic 실행 없이 검증할 수 있는 것은
작은 스키마나 메모리 DB를 사용하는 단위 테스트로 통합합니다. 같은 조건을 필드마다
별도 테스트와 DB로 반복하지 않습니다. 체인 연결과 패키징 검증은 기존 공통 테스트를
확장합니다. 기존 동작 검증과 중복되거나, 구현을 그대로 반복하거나, 실제 결함으로
실패할 수 없는 무의미한 테스트는 추가하지 않습니다.

예산을 넘는 시나리오는 테스트를 쓰기 전에 오너가 승인한 경우에만 둡니다. 승인을 받은
시나리오는 해당 테스트 주석에 **별도 실패 경로**와 **기존 시나리오 또는 단위 테스트로
통합할 수 없는 이유**를 적습니다. 테스트 수를
줄이려고 assertion을 삭제하거나 실행을 생략해서는 안 됩니다. 검증 결과를 보고할 때는
이번에 추가한 테스트 수와 기존 회귀 테스트 실행 수를 구분합니다.

`backend/static/`은 생성물이라 gitignored입니다. 따라서 fresh checkout에서 raw
`python -m build`, `pip install git+...`, Git archive만 사용하면 UI 없는 wheel이 생길 수 있습니다.
반드시 `make install` 후 `make build-wheel` 또는 이를 호출하는 `make test-packaged`를 사용하고
`backend/static/index.html` 포함 여부를 확인하세요(Node 의존성이 없으면 `tsc: not found`로 실패합니다).
생성한 wheel과 같은 checkout의 `infra/prod/install.sh`를 서버에 함께 전달합니다. 전체 운영 절차는
[DEPLOYMENT.md](DEPLOYMENT.md)를 따릅니다.

## Wheel, pipx, uv tool 설치 업데이트

editable install이 아닌 wheel/pipx/uv tool 설치는 checkout source를 직접
참조하지 않습니다. 코드를 바꾼 뒤 설치된 command에 반영하려면 wheel을 다시
빌드하고 재설치합니다.

```bash
make build-wheel
WHEEL="$(find dist -maxdepth 1 -name 'dtxwiki-*.whl' -print -quit)"
```

일반 virtualenv나 system install에 다시 설치:

```bash
python -m pip install --force-reinstall "$WHEEL"
```

`pipx`로 설치한 경우:

```bash
pipx install --force "$WHEEL"
```

`uv tool`로 설치한 경우:

```bash
uv tool install --force --reinstall "$WHEEL"
```

일반 사용자는 PyPI 에서 `pipx install dtxwiki` 또는 `uv tool install dtxwiki`로 설치합니다.
production systemd 설치는 wheel + `install.sh`, container 설치는 repository Dockerfile 경로를
사용하세요.

`pip install git+...`처럼 source repository를 직접 설치하는 방식은 npm/Vite
build를 실행하지 않습니다. bundled frontend가 필요한 사용자 설치는
`make build-wheel`로 생성한 wheel을 설치하는 경로를 사용하세요.

## npm 실행기 패키지 (`@dtxsuite/dtxwiki`)

`npm/dtxwiki/`는 npm 패키지 `@dtxsuite/dtxwiki`입니다. dtxWiki 사본을 담지 않고,
`bin/dtxwiki.js`가 자기와 같은 버전의 PyPI `dtxwiki`를
`uvx --python 3.12 --from dtxwiki==<version> dtxwiki`(uv가 없으면 `pipx run --spec`)로 실행하며
인자, 종료 코드, 종료 signal을 그대로 전달합니다. 그래서 `npm/dtxwiki/package.json`의 version은
`pyproject.toml`과 같아야 하고 `tests/static/test_release_version_contract.py`가 이를 확인합니다.
실행기는 `DTXWIKI_LAUNCHER=npm`을 넘기며, 이 값이 있으면 `dtxwiki update`/`rollback`은 패키지를
바꾸지 않고 npm 절차만 안내합니다(exit 2).

```bash
# tarball 생성과 내용 검사(릴리스 build job과 같은 단계). 출력 디렉터리는 비어 있어야 합니다.
rm -rf dist-npm && .venv/bin/python scripts/build_npm_package.py dist-npm
# 게시 전 wheel로 실행기 확인: uv가 dtxwiki를 PyPI 대신 dist/ 의 wheel에서 찾습니다.
UV_FIND_LINKS="$PWD/dist" node npm/dtxwiki/bin/dtxwiki.js --version
```

`v*` 태그의 `release.yml`은 build job에서 이 tarball을 만들고 검사한 뒤, `publish-pypi`가 성공하면
`publish-npm` job(environment `npm`)이 그 tarball을 provenance와 함께 게시합니다. GitHub Release는
두 registry 게시가 모두 끝난 뒤 만들어집니다.

### 첫 게시와 trusted publishing (maintainer)

npm은 이미 있는 패키지에만 trusted publisher를 등록할 수 있으므로 첫 버전만 토큰으로 게시합니다.

1. npmjs.com에서 granular access token을 만듭니다: `@dtxsuite` scope에 Read and write, 2FA 우회
   허용, 만료 7일.
2. GitHub 저장소 Settings → Environments에서 `npm` environment(필수 reviewer, 배포 태그 규칙 `v*`)를
   만들고 environment secret `NPM_TOKEN`에 토큰을 넣습니다.
3. 릴리스 태그를 push합니다. `publish-npm`이 토큰으로 첫 버전을 게시합니다.
4. 게시 직후 secret `NPM_TOKEN`을 지우고 npmjs.com에서 토큰을 폐기한 뒤, 패키지 Settings →
   Publishing access를 "Require two-factor authentication and disallow tokens"로 바꿉니다.
5. 다음 릴리스 태그를 push하는 날, 패키지 Settings → Trusted publishing에 GitHub Actions로
   Organization `dtxSuite`, Repository `dtxWiki`, Workflow `release.yml`, Environment `npm`을
   등록합니다. 새 설정은 2일 안에 첫 게시에 성공하지 않으면 만료되므로 미리 등록하지 않습니다.

## MCP client 업데이트

MCP client는 실행 중인 backend의 `/mcp` Streamable HTTP endpoint에 직접 연결하고 PAT 또는
OAuth bearer로 인증합니다. 로컬 개발 endpoint는 `http://127.0.0.1:21080/mcp`이며 평문
loopback을 명시적으로 허용하고 PAT를 전달해야 합니다.

```bash
export DTXWIKI_MCP_PAT='<YOUR_DTXWIKI_PAT>'
.venv/bin/dtxwiki mcp register-http \
  --url http://127.0.0.1:21080/mcp \
  --client codex \
  --token-env DTXWIKI_MCP_PAT \
  --allow-insecure-local
```

Antigravity 연결은 AGY 1.1.17의 native
`agy mcp add --type http <name> <url>` 또는
`dtxwiki mcp register-http --client antigravity`로 등록합니다. Native
`agy mcp add|list|enable|disable|remove`는 Antigravity 설정을 관리하고, dtxWiki helper는 AGY를
실행하지 않고 `mcp_config.json`을 백업·원자 갱신합니다. 등록 목록, `/mcp` runtime 상태,
인증된 MCP 읽기 호출은 각각 별도로 확인해야 합니다.
PAT 입력은 process argv에 값을 넣지 않는 `--token-env DTXWIKI_MCP_PAT`를 우선합니다. Python
source 변경 후 backend가 reload 또는 재시작되면 같은 endpoint 등록을 계속 사용할 수 있습니다.
OAuth를 선택할 때는 token 옵션을 생략하고 client의 login 절차를 완료합니다. OAuth issuer가
HTTPS를 요구하므로 평문 loopback 개발 주소에서는 PAT를 사용합니다.

다음 경우에는 MCP client 등록을 다시 수행합니다.

- `/mcp` endpoint URL 또는 등록 name이 바뀐 경우
- PAT 환경변수 이름이나 OAuth/PAT 인증 방식을 바꾼 경우
- Claude Code/Codex/Gemini CLI/Antigravity 설정 파일 위치나 scope를 바꾼 경우

이전 command 기반 dtxWiki MCP 항목은 지원하지 않습니다. 지원되는 client에서는 같은 name으로
`register-http`를 실행해 기존 항목을 백업하고 HTTP 설정으로 교체합니다. client가 Streamable
HTTP와 PAT/OAuth bearer를 지원하지 않으면 dtxWiki MCP에 연결할 수 없습니다.

## 기여하기

[CONTRIBUTING.md](CONTRIBUTING.md)의 CLA 절차를 따르고, PR 전에 아래 "권장 개발 루프"의 최소 확인을
통과시키세요. 보안 취약점은 공개 issue가 아니라 [.github/SECURITY.md](.github/SECURITY.md)의 비공개 경로로
제보합니다.

## 권장 개발 루프

Backend/frontend를 함께 개발할 때:

```bash
make install
set -a
source infra/local/.env.example
set +a
make dev-db-up
make migrate
make seed
make backend-dev
```

다른 터미널:

```bash
make frontend-dev
```

변경 후 최소 확인:

```bash
make lint
make test-backend
npm --workspace frontend run test -- --run
```

packaged path까지 확인할 때:

```bash
make test-packaged
```

E2E browser path까지 확인할 때:

```bash
npm run playwright:install
npm run test:e2e
```

## 흔한 증상

수정한 frontend가 `http://127.0.0.1:21080/`에서 보이지 않으면
`make bundle-frontend`를 실행하지 않은 상태일 가능성이 큽니다.

수정한 backend 코드가 worker나 MCP 응답에서 보이지 않으면 backend 또는 worker가 변경 전
코드로 계속 떠 있는 상태일 가능성이 큽니다. 해당 process를 재시작하고 MCP client 연결을
다시 초기화하세요.

새 CLI command가 보이지 않으면 `pyproject.toml` entry point 변경 후 editable
install을 다시 하지 않은 상태일 수 있습니다.

```bash
.venv/bin/python -m pip install -e ".[dev]"
```

## API and MCP reference

Developers can use the [REST API schema](https://github.com/dtxSuite/dtxWiki/blob/main/shared/schemas/rest/v1/openapi.json)
and [MCP schemas](https://github.com/dtxSuite/dtxWiki/tree/main/shared/schemas/mcp/v1).
MCP clients first call `list_my_workspaces`, then `guide` with the chosen
`workspace_id`. Subsequent calls specify that workspace explicitly.

REST `PATCH`, MCP `update_context_edit` and `patch_context_edit` only save to
a draft. To publish, explicitly request review, or preview the merge and then
publish. For REST, use `submit-for-review` or `merge-preview` followed by
`versions/{version_id}/publish`. PATCH requires `expected_editing_revision`
when the base is an open draft.

For a follow-up Context call, use the page UUID (`page_id` in write results).
Context page inputs also accept relative `/p/<workspace_id>/<page_id>` links.
Short `/p/<page_id>` locators resolve only inside the supplied workspace.

Copy `link_markdown` from a tool result into an authored document body. Context
write results return an absolute `stable_url` for browser links and `null` if
the server has no public origin. Use absolute URLs as returned. For a relative
`stable_url` from a read result, prepend `workspace_summary.public_base_url`
from `guide` when available. Otherwise use the relative path. `get_index`
keeps its discovery references and omits the public base URL.

Context saves expand short `/p/<page_id>` Markdown destinations using the source
workspace ID, independently of optional lint fixes. Legacy `/context/<name>.md`
and `/pages/<slug>` body destinations remain authored text and are reported as
unavailable links; unresolved links do not block saving.
Library inputs use canonical `/workspaces/<workspace_id>/library/items/<item_id>`
URLs. Documents are identified by kind and ID throughout REST and MCP.
`read_concept.path` also accepts the exact Context or Library discovery ref
returned by `get_index`.

Reference metadata named `link_targets`, when provided by a read surface,
means server-confirmed links, not permission to activate arbitrary authored
references. An omitted or empty value confirms no additional references. This
MCP revision does not add that metadata to read responses.

- **MCP Streamable HTTP**: 33 tools are registered; the tools available to a
  particular client are determined by its permissions and returned by `tools/list`.

<!-- mcp-tool-catalog:start -->

| Purpose | Tools |
| --- | --- |
| Discover and read | `list_my_workspaces`, `guide`, `search`, `fetch`, `grep_wiki`, `what_changed`, `read`, `get_index`, `read_concept`, `read_context_outline`, `read_structure_map`, `list_context_drafts`, `list_changes` |
| Edit Context | `create_context_page`, `begin_context_edit`, `update_context_edit`, `submit_context_edit_for_review`, `discard_context_edit`, `patch_context_edit`, `list_my_context_edits`, `preview_context_merge`, `bring_in_context_version`, `publish_context_edit`, `upload_image`, `cite`, `submit_feedback` |
| Recover writes | `get_operation_status` |
| Agent workflows | `list_agent_categories`, `read_agent_page`, `write_agent_page_draft`, `build_agent_input_bundle` |
| Review and maintenance | `list_requested_changes`, `wiki_maintenance` |

<!-- mcp-tool-catalog:end -->

For partial edits, call `begin_context_edit` for the editing basis, read that
version with `read_structure_map`, and apply `patch_context_edit`. Use
`update_context_edit` for a full body replacement or page metadata changes.
Keep one draft version for the task and submit it once. `begin_context_edit`
reads a named open draft, the shared slot of a selected commit, or the current
published slot when `from` is omitted. A slot without a draft returns its
commit. The first actual write creates a draft if needed. Forward
`start_from_version_id` when supplied, then use the saved `version_id` and
`editing_revision` returned by the write. If `from` lists multiple commits,
the first selects the slot and `bring_in_version_ids` lists the remaining
commits. Begin accepts the deprecated `on_conflict` field for legacy receipt
replay. Send merge choices when previewing and writing a merge. A submitted
draft remains editable at the same `version_id`.
MCP editing commands use `page_id`, `version_id`, `expected_editing_revision`,
and `idempotency_key` to detect conflicting updates. Partial reads require a
top-level `page_id` (UUID or relative `/p/` path). Optional
`version_id` selects an exact version of that same page. The former `target`
object is no longer accepted. MCP update requires `version_id`, removes the
`base_version_id`/`base_content_hash` inputs, and uses `placement_parent_node_id`.
MCP image upload also uses `version_id`; edit responses use `page_id`, and
structure maps expose the document's hash as `content_hash`.

MCP keyed writes require `idempotency_key` before their first send, including page
creation, review requests, and AgentPage drafts. After a lost response, call
`get_operation_status` with that key and follow its `next_action`; the former
MCP `retry_only` input is removed. REST editing requests retain `retry_only`:
they replay an existing unexpired receipt or return `operation_outcome_unknown`
without executing a missing or expired operation. A successful edit's receipt
provides its saved changes and next revision, so confirmation alone does not
require another read.
Read only any omitted content needed for further work.

Keyed calls insert an `mcp_tool_call` row once `dispatch` has authorized them
and update that same row when the worker finishes, including after the caller
disconnects. Each retry keeps its own call row. Status starts from the latest
row for the actor and idempotency key within a 24-hour window, then reads the
receipt in `mcp_write_idempotency` committed with the document change; expiry
does not delete the call history. Only keyed rows carry the actor and key, and
account deletion clears that actor. Resends and status lookups re-check only
the call's authentication, workspace, scope, role and connection; permissions
on the target are checked when the request actually runs. Chats aggregates a
call once, when final capture also records its artifact visibility links.

Use `cite` with the owning page
and editing version, `expected_editing_revision`, `idempotency_key`, and explicit
`add`/`remove` document references. Targets use `target_kind` and document UUID,
not a target version. Search and read the selected sources before registration.
The REST editor uses the same reference command service. Inline
`@cite{<internal document address>}` markers are registered at final publication
alongside reference metadata. Ordinary Markdown links remain ordinary links.
Saving checks citation syntax and the combined 500-document budget without
registering Graph edges. Historical `@cite{source-key}` display tokens remain
unchanged and receive an unresolved-link warning; replace them with permanent
document addresses to register citations.

Context drafts are shared mutable rows. Browser and MCP saves address the exact
`version_id` and its `expected_editing_revision`. Browser autosave also sends
`base_snapshot`; a clean three-way merge returns the saved server result and
`autosave_merged`. MCP stale revisions return a conflict and require rereading
that same draft. PATCH and the MCP update and patch commands only save.
Explicitly request review, or preview the merge and then publish.

Review requests remain attached to an editable draft. Publication and approval
bind the preview's draft revision, published version and result hash, then
recheck them under the page lock. The editor asks for confirmation of an
automatically merged result before publishing it. Conflict choice controls are
provided separately from this minimum editor integration.

MCP `preview_context_merge` shows, without saving, what `publish_context_edit`
would publish for a draft: the draft merged with the current published version.
Its `result` follows `on_conflict` and any `body_md`/`page_metadata` edits.
A body conflict without a choice returns the `keep_both` and `latest`
candidates. `result_references` lists the references in the selected result.
Use `purpose: "publish"` or `purpose: "bring_in"` to select the corresponding
reference list. With no purpose, a named commit implies bring-in and the
default current publication implies publish. The result hash is the same
for either purpose when the merge target and candidate are the same.
The merge keeps one entry per document. A change to an entry takes precedence
over an unchanged entry, and the later save decides when both versions change
it. The limit of 500 unique documents covers registered references, inline
citations, and legacy evidence together. A preview over the limit reports
`reference_limit` with `count` and `limit`. Remove excess references before
confirming the merge. When only one conflict choice exceeds the limit, its
candidate carries `reference_limit` and the other choice can still be applied.
`publish_context_edit` sends the preview's
`editing_revision`, `published_version_id` (omitted when null) and
`result.result_hash` with the same choice and edits as `result_body_md` and
`result_page_metadata`. Anything that moved since the preview fails with
`stale_base_version`; workspace review policy decides publication, and an AI
caller that needs a person gets `human_approval_required`. A merge publication
returns a new `version_id`. Review approval can be undone only while no
other version descends from its published version.

To bring in a commit, call `preview_context_merge` with `for_bring_in=true`
and the commit's `commit_version_id`. Omit the commit to bring in the current
publication. Forward `start_from_version_id` to both requests when begin
returns it. Send the preview's `editing_revision` as
`expected_editing_revision` along with `bring_in.confirmation_hash` and
`result.result_hash` to `bring_in_context_version`. Confirm a combination with
the destination shown in the preview. Continue with the saved `version_id`
and revision. A changed preview requires new confirmation. Both writes are
keyed and recoverable through `get_operation_status`. Chats records a preview
as a reference and attributes each write to the version it produced. Publication
and submission offer the chat's cumulative diff. Capture keeps a digest of the
submitted body.

An MCP call that names a Context page, in any accepted form, is refused as
`not_found` unless the page belongs to the authorized workspace, the same
check the REST routes make before they build a page service.

Drafts remain in the database. Publication, rejection, withdrawal and restore
close a draft into a Git commit with its existing ID and commit parents. The
current published version retains its database body copy; closed and superseded
versions read their bodies from Git. Old draft-pointer and reconciliation
columns remain until their cleanup migration.

Ordinary Context reads prefer the published version. Without one, they select
the most recently saved open draft. Editors and Owners receive `open_drafts`
and unpublished bodies carry `draft` metadata, including commit parents and
review state. `list_context_drafts` and the REST `/drafts` endpoint paginate
summaries without loading bodies. Index collection includes every open draft;
search retains matching versions, grouped by page and ordered by published,
review-requested draft, then other drafts. Read a hit's exact `version_id` to
retrieve its matching content. Drafts remain excluded from Ask evidence and
citation grounding. Discarded historical editing rows remain hidden.

REST detail and write responses carry `can_submit_for_review` for the calling
actor; the editor enables **Request review** only when it is true. MCP tool
schemas do not expose this field.
References are returned separately from the authored body; do not append a
second generated copy to the Markdown. Old claim-based cite inputs are rejected,
and reindex does not discover historical citations or reinterpret Chats records.

Structure results are paginated. Follow `next_cursor` for `read_structure_map`;
for `read_context_outline`, send `outline_next_cursor` back as `outline_cursor`.
Its separate `cursor` field pages the selected section body.
The first response includes `open_drafts`; cursor continuations omit that
optional summary instead of reporting a false zero. Refresh it with
`list_context_drafts`. REST and MCP write results do not carry discovery facts.

`ContextPageVersion.last_saved_at` is stamped by authored content, metadata and
reference saves. Review decisions, reindexing and storage maintenance leave it
unchanged. This ORM rule requires no database migration.

<!-- legacy-tool-migration:start -->

**Migrating an older MCP client:** `list_pages`, `read_page`, `write_page`,
`write_draft`, `update_draft`, and `patch_draft` have been removed without
compatibility aliases. Use the Context tools above and reconnect through `/mcp`.
The old `/api/v1/pages*` REST routes have also been replaced by workspace-scoped
Context routes. `submit_revision_for_review` is also removed: save requested
changes to the same shared draft with the Context editing tools. Some inactive
internal helpers remain until the legacy-code cleanup.

<!-- legacy-tool-migration:end -->

### Bundled third-party license notices

Bundled third-party web components have their own licenses. The running server
provides their notices at `/THIRD_PARTY_NOTICES.txt`, so a browser receiving the
web bundle can also read the notices. See [LICENSE](LICENSE) and [NOTICE](NOTICE)
for the project license and attribution terms.
