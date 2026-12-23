# Databricks Agent Studio

Databricks 기능만으로 회사 자체 AI 에이전트 플랫폼을 운영하는 방법을 보여 주는 참조 구현 · 샘플입니다.

> **English summary** — Databricks Agent Studio is a reference implementation for enterprises that want to run
> their own internal AI agent platform on Databricks. One web app (a Databricks App) gives business users, project
> owners and admins a single place to build agents (no-code, skills, framework code, multi-agent, data Q&A),
> preview, evaluate, get approval, publish and chat with them. Everything behind the screen is Databricks-native:
> Unity Catalog for permissions and assets, Unity Gateway for models, limits and guardrails, Agent Bricks for
> agent runtime, Genie Agents and AI Search for data and documents, MLflow for tracing and evaluation, Lakebase
> for app state and Lakeflow Jobs for heavy work. This is a sample, not an official Databricks product: it comes
> with no support or warranty and is meant as a starting point you adapt to your own environment.

<p align="center"><img src="docs/images/architecture.png" width="900" alt="Databricks Agent Studio 구조 — 사용자 · 과제 오너 · 관리자가 셸 앱(Databricks Apps)을 쓰고, 에이전트 실행은 Agent Bricks 공용 실행 서버와 에이전트별 앱이, 모델 · 데이터 · 문서 · 평가는 Unity Gateway · Genie Agents · AI Search · MLflow 가, 앱 상태와 배치 작업은 Lakebase · Lakeflow Jobs 가 맡고, 모든 자원과 권한은 Unity Catalog 에 모입니다"></p>

## 한눈에 보기

| 질문 | 답 |
|---|---|
| 무엇인가 | 회사 안에서 에이전트를 만들고 · 게시하고 · 운영하는 플랫폼의 **참조 구현(샘플 코드)** |
| 왜 필요한가 | 부서마다 에이전트를 따로 만들면 권한 · 비용 · 품질 기준이 제각각이 됩니다 |
| 어떻게 푸나 | 만드는 방법은 여러 가지로 열어 두고, 권한 · 게시 · 운영 기준은 하나로 맞춥니다 |
| 누구에게 | 사내 에이전트 플랫폼을 준비하는 플랫폼 팀, 에이전트를 쓰는 현업, 업무 과제를 맡은 과제 오너 |
| 어디서 도나 | 고객의 Databricks 워크스페이스 안. 별도 서버 · 별도 저장소 · 별도 권한 체계가 없습니다 |
| 지금 상태 | 개발 중인 샘플 (2026년 12월 기준). 일부 화면은 Beta 기능을 씁니다 |

> **Databricks 공식 제품이 아닙니다.**
> 지원 · 보증 · SLA 가 없는 샘플이며, 고객 환경과 정책에 맞게 고쳐 쓰는 출발점으로 제공됩니다.
> 운영 환경에 올리기 전에 보안 · 권한 · 비용 설정을 각 회사 기준으로 검토해 주십시오.

### 다루지 않는 것

- 모델 학습 · 파인튜닝 — Databricks 기본 기능을 그대로 씁니다
- 데이터 적재 파이프라인 설계 — 이미 Unity Catalog 에 있는 표 · 문서를 연결해 씁니다
- 회사 계정 · 로그인 체계 — 워크스페이스의 계정 · 그룹을 그대로 씁니다

## 핵심 생각 — 화면은 앱이, 일은 Databricks 가

Agent Studio 가 직접 만드는 것은 **화면(셸 앱)** 하나입니다.
권한 · 실행 · 기록 · 평가 · 비용은 새로 만들지 않고 Databricks 기능에 맡깁니다.
그래서 플랫폼 팀이 유지할 코드가 적고, 감사 · 권한 · 비용이 Databricks 가 이미 제공하는 방식 그대로 남습니다.

| Databricks 기능 | 플랫폼에서 하는 일 |
|---|---|
| **Unity Catalog** | 과제마다 스키마 하나, 계정 그룹으로 역할 구분. 스킬 · 함수 · 볼륨 · 평가 데이터셋을 한곳에서 권한 관리 |
| **Unity Gateway** | 과제별 모델 서비스, 사용 한도 · 예산, 가드레일(민감 정보 탐지 등) |
| **Agent Bricks** | 공용 실행 서버(Agent Bricks CLI 로 배포)에서 에이전트 실행, 코드형 에이전트 프로젝트 만들기 |
| **Databricks Apps** | 셸 앱과 에이전트별 앱을 워크스페이스 안에서 호스팅 |
| **Genie Agents** | 표 데이터에 말로 묻는 데이터 질문 에이전트 |
| **AI Search · Lakebase Search** | 문서 검색 (대용량 문서 색인 · 자주 바뀌는 기록 검색) |
| **MLflow** | 트레이스, 평가 데이터셋 · 채점기, 운영 모니터링, 사람 검토 |
| **Lakebase** | 앱 상태 · 요청 · 승인 이력 (PostgreSQL) |
| **Lakeflow Jobs** | 과제 준비 · 게시 · 색인 · 평가처럼 오래 걸리는 일 |
| **Declarative Automation Bundles** | 셸 앱과 플랫폼 Job 을 코드로 배포 |

- 셸 앱은 요청 받기 · 상태 보여 주기만 하고, 오래 걸리는 일은 Job 으로 넘깁니다
- 모든 데이터 · 도구 호출은 **요청한 사용자 본인의 권한**으로 나갑니다

## 역할 3개

세 역할이 같은 화면 · 같은 메뉴를 씁니다.
역할에 따라 누를 수 있는 단추와 대시보드 범위만 달라집니다.

| 역할 | 하는 일 |
|---|---|
| 사용자 | 허브에서 공식 에이전트를 찾아 대화합니다. 나만 쓰는 초안 에이전트도 만들 수 있습니다 |
| 과제 오너 | 업무 과제 하나를 책임집니다. 구성원 · 예산 · 모델 · 도구를 정하고 게시 요청을 승인합니다 |
| 관리자 | 플랫폼 기본값 · 정책 등급 · 가드레일 · 연결 · 메뉴를 관리하고 전체 사용량 · 비용을 봅니다 |

**과제**는 "어느 부서의 어떤 업무를 위한 에이전트 묶음인가"를 나타내는 단위입니다.
권한 · 예산 · 품질 기준이 모두 과제 단위로 걸립니다.

## 만들기에서 운영까지

<p align="center"><img src="docs/images/lifecycle.png" width="900" alt="만들기에서 운영까지 7단계 — 과제 등록, 만들기, 미리보기, 평가, 게시 승인, 허브 대화, 품질 · 비용 운영. 운영에서 찾은 문제는 다시 만들기로 돌아가 고쳐서 다시 게시합니다"></p>

| 단계 | 누가 | 하는 일 |
|---|---|---|
| 1. 과제 등록 | 과제 오너 · 관리자 | 과제 신청 → 관리자 승인 → 과제 준비 Job 이 스키마 · 계정 그룹 · 모델 서비스 · 예산 · 가드레일 생성 |
| 2. 만들기 | 과제 구성원 | 다섯 가지 방법 중 하나로 시작. 질문 몇 개에 답하면 맞는 방법을 추천 |
| 3. 미리보기 | 과제 구성원 | 초안을 공용 실행 서버에서 바로 실행, MLflow 트레이스로 단계별 동작 확인 |
| 4. 평가 | 과제 구성원 | 평가 세트 · 채점기로 품질 측정. 게시 기준에 못 미치면 게시 요청이 막힘 |
| 5. 게시 승인 | 과제 오너 | 게시 요청 승인 → 게시 Job 이 실행 설정 · 권한 · MLflow 실험 생성 |
| 6. 허브 대화 | 사용자 | 허브에서 공식 에이전트를 찾아 자기 권한으로 대화 |
| 7. 품질 · 비용 운영 | 과제 오너 · 관리자 | 현황 대시보드에서 사용량 · 비용 · 문제 대화 확인, 사람 검토 결과로 다시 고침 |

### 만드는 방법 5가지

| 방법 | 맞는 경우 | 쓰는 Databricks 기능 |
|---|---|---|
| 노코드 | 말이나 폼으로 지침 · 스킬 · 데이터를 채우면 충분할 때 | Agent Bricks |
| 스킬 | 업무 요령을 스킬로 두고 지시문만 짧게 쓰고 싶을 때 | Agent Bricks · Unity Catalog |
| 프레임워크 | 분기 · 반복 · 상태 흐름을 LangGraph · OpenAI Agents SDK 코드로 짜고 싶을 때 | Agent Bricks CLI |
| 멀티 에이전트 | 업무를 여러 에이전트에게 나눠 맡기거나, 예약 · 배치로 돌리고 싶을 때 | Lakeflow Jobs |
| 데이터 질문 | 표 데이터에 말로 묻기만 하면 될 때 | Genie Agents |

- **스킬**은 에이전트에 붙이는 업무 요령 문서입니다. Unity Catalog 에 게시해 여러 에이전트가 함께 씁니다
- 방법을 정하기 전에 모델 · 도구부터 시험해 보고 싶으면 플레이그라운드에서 시작할 수 있습니다

### 에이전트는 설정 하나로 실행됩니다

어떤 방법으로 만들든 결과는 **Agent Spec** 하나로 모입니다.
Agent Spec 은 지침 · 모델 · 스킬 · 도구 · 지식(문서 · 표) · 기억을 적은 에이전트 설정 형식입니다.
공용 실행 서버 하나가 여러 에이전트의 Agent Spec 을 받아 실행하므로, 에이전트마다 서버를 띄우지 않아도 됩니다.
따로 떼어 돌려야 하는 에이전트는 에이전트별 앱으로 배포할 수 있습니다.

## 저장소에 들어 있는 것

| 구성 | 수 | 내용 |
|---|---|---|
| 에이전트 템플릿 | 9 | 문서 Q&A · 업무 데이터 · 문서 + 데이터 결합 · 조사 · 보고서 작성 · 문의 분류 · 승인 처리 등 |
| 플랫폼 표준 스킬 | 25 | 출처 인용 · 문서 요약 · 표 요약 · 구조화 출력 · 민감 정보 처리 · 평가 세트 만들기 등 |
| 업무 과제 예시 스킬 | 18 | 고객 서비스 · 재무 · 인사 · 법무 · 공급망 · 스마트 공장 등 10개 가상 과제 |
| 플랫폼 Job | 17 | 과제 준비 · 게시 · 스킬 게시 · 스킬 시험 · 문서 색인 · 데이터 에이전트 만들기 · 평가 · 모니터링 등 |
| 화면 목업 | — | 빌드 없이 브라우저로 여는 정적 화면 (가상 회사 데이터) |

## 폴더 구조

| 폴더 | 내용 |
|---|---|
| `apps/shell` | 셸 앱. `backend`(FastAPI) · `frontend`(React + Vite) · `tests` |
| `apps/harness-runtime` | 공용 실행 서버 (Agent Bricks CLI LangGraph 템플릿 기반) |
| `apps/mockup-site` | 목업을 정적 사이트로 띄우는 작은 서버 |
| `packages/agent-spec` | Agent Spec 형식과 템플릿 · 실행 엔진 목록 |
| `packages/harness` | 실행 루프 · 도구 · 지식 검색 · 기억 (공용 실행 서버의 핵심 코드) |
| `packages/platform-core` | 설정 · Lakebase 스키마 · 마이그레이션 |
| `packages/provisioner` | 과제 자원(스키마 · 그룹 · 모델 서비스 · 예산 · 가드레일) 만들기 |
| `packages/agent-app-template` | 에이전트별 앱 만들기 도우미 |
| `jobs` | Lakeflow Jobs 진입점 |
| `bundles` | Declarative Automation Bundles 정의 (셸 앱 + 플랫폼 Job) |
| `templates` | 에이전트 템플릿 (YAML) |
| `skills_std` | 플랫폼 표준 스킬 |
| `skills_project` | 업무 과제 예시 스킬 |
| `scripts` | 부트스트랩 · 빌드 · 점검 스크립트 |
| `tests` | 저장소 전체 테스트 실행기와 통합 테스트 |
| `docs` | 화면 목업 · 디자인 규칙 · README 그림 원본(`docs/images/src`) |

## 빠른 시작

### 사전 요구

- Unity Catalog 가 켜진 Databricks 워크스페이스, 그리고 카탈로그 하나에 대한 관리 권한
- Databricks CLI (`databricks`), Agent Bricks CLI (`agentbricks`)
- Python 3.11 + [uv](https://docs.astral.sh/uv/), Node.js 18 이상
- 서버리스 SQL 웨어하우스, 앱 상태용 Lakebase 프로젝트 (`agent-studio`)

### 설정 값

| 항목 | 넣는 곳 | 예시 |
|---|---|---|
| CLI 프로필 | 환경 변수 `DATABRICKS_CONFIG_PROFILE` | `<your-profile>` |
| 카탈로그 | `AS_CATALOG` (두 `app.yaml`), 번들 변수 `catalog` | `<your-catalog>` (기본값 `agent_studio`) |
| SQL 웨어하우스 | 번들 변수 `warehouse_id` | `<warehouse-id>` |
| 셸 앱 서비스 주체 | 번들 변수 `shell_sp` (첫 배포 뒤 셸 앱의 application id) | `<shell-sp-application-id>` |
| 실행 서버 주소 | `apps/shell/app.yaml` 의 `AS_RUNTIME_URL` | 배포한 공용 실행 서버 앱 주소 |
| 실행 서버 설정 | `apps/harness-runtime/app.yaml` 의 자리표시 값 | 배포한 워크스페이스 값 |

### 1. 개발 환경

```bash
export DATABRICKS_CONFIG_PROFILE=<your-profile>
databricks auth login --host https://<workspace-host> --profile <your-profile>

uv venv --python 3.11 .venv311
uv pip install --python .venv311/bin/python \
  -e packages/agent-spec -e packages/platform-core -e packages/provisioner -e packages/harness

(cd apps/shell/frontend && npm install)
```

### 2. 플랫폼 부트스트랩 (한 번)

플랫폼 스키마 · 볼륨 · 표준 스킬을 만듭니다. 여러 번 돌려도 결과가 같습니다.

```bash
AS_CATALOG=<your-catalog> .venv311/bin/python scripts/bootstrap_platform.py
```

### 3. 공용 실행 서버 배포

```bash
scripts/build_runtime.sh            # packages → apps/harness-runtime/vendor 복사
(cd apps/harness-runtime && agentbricks deploy)
```

### 4. 셸 앱 · 플랫폼 Job 배포

```bash
scripts/build_shell.sh              # 단위 테스트 통과 뒤 apps/shell/dist_app 조립
cd bundles
databricks bundle deploy -t dev \
  --var catalog=<your-catalog> --var warehouse_id=<warehouse-id> --var shell_sp=<shell-sp-application-id>
```

> **번들 target 은 워크스페이스마다 하나만 두십시오.**
> 같은 워크스페이스에 target 을 여럿 배포하면 같은 Job 이 겹쳐 생깁니다.
> 배포 뒤 `scripts/check_duplicate_jobs.py` 로 같은 이름 Job 이 없는지 확인할 수 있습니다.

### 로컬 실행

실제 Databricks API 에 붙는 셸 백엔드와 Vite 개발 서버를 함께 띄웁니다.

```bash
.venv311/bin/python apps/shell/tests/e2e/local_server.py              # 백엔드 :8710 + 화면 :5710
.venv311/bin/python apps/shell/tests/e2e/local_server.py --ui none    # API 만
```

저장소 전체 단위 테스트를 한 번에 돌립니다.

```bash
.venv311/bin/python tests/run_tests.py
```

### 목업 보기

목업은 빌드 없이 브라우저로 엽니다 (React · Babel 은 CDN 에서 받습니다).

```bash
python3 -m http.server 8789 -d docs
# http://127.0.0.1:8789/ui-v2-mockups-design/index.html
```

목업의 회사 · 사람 · 수치는 모두 가상 데이터입니다.

## 상태

- **개발 중인 샘플**입니다. 화면 · API · 설정 형식은 예고 없이 바뀔 수 있습니다
- Beta 인 Databricks 기능을 쓰는 화면은 워크스페이스에서 해당 기능이 켜져 있어야 동작합니다

| 기능 | 쓰는 곳 | 상태 |
|---|---|---|
| UC Skills | 스킬 게시 · 검색 | Beta |
| Unity Gateway 서비스 정책 (민감 정보 탐지 · 사용자 지정 Python 정책) | 가드레일 | Beta |
| UC agent services | 에이전트 등록 · 호출 | Beta |
| Agent Memory · Agent Sessions | 대화 기억 | Beta |
| MLflow Issue Detection · Review Queues | 품질 › 문제 찾기 · 사람 검토 | Beta |

## 그림 다시 만들기

README 그림은 `docs/images/src` 의 HTML 이 원본입니다.
HTML 을 고친 뒤 브라우저에서 2배 해상도로 캡처해 `docs/images/*.png` 를 바꿉니다 (예: Playwright 스크린샷).

## 용어

| 용어 | 뜻 |
|---|---|
| 과제 | 부서 업무 하나를 위한 에이전트 묶음. 권한 · 예산 · 품질 기준의 단위 |
| 셸 앱 | 세 역할이 함께 쓰는 웹 화면 (Databricks Apps) |
| 스킬 | 에이전트에 붙이는 업무 요령 문서. Unity Catalog 에 게시해 함께 씀 |
| Agent Spec | 지침 · 모델 · 스킬 · 도구 · 지식 · 기억을 담은 에이전트 설정 형식 |
| 공용 실행 서버 | 여러 에이전트의 Agent Spec 을 받아 실행하는 Agent Bricks 앱. 코드에서는 하네스(harness)라고 부름 |
| 허브 | 게시된 공식 에이전트를 찾아 대화하는 화면 |
| 게시 기준 | 평가 점수 등 게시 요청 전에 통과해야 하는 품질 조건 |

## 라이선스

라이선스는 정해지는 대로 추가합니다.
