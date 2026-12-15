# Agent Studio (powered by Databricks)

> An enterprise agent standard platform on Databricks: build agents with no code, skills, or code, and run them per project with governed access, cost, and quality on Databricks-native services.

Agent Studio 는 회사 안에서 AI 에이전트를 **만들고 · 게시하고 · 운영하는 표준 작업 공간**입니다.
Databricks 워크스페이스 안에서 Databricks App 으로 동작합니다.

## 무엇이고 왜 있나

| 질문 | 답 |
|---|---|
| 무엇인가 | 엔터프라이즈 에이전트 표준 플랫폼. 웹 화면 하나(셸 앱)와 공용 실행 서버, 배포 Job 묶음으로 이루어진 오픈소스 프로젝트 |
| 왜 있나 | 부서마다 에이전트를 따로 만들면 권한 · 비용 · 품질 기준이 제각각이 됩니다. 만드는 방법은 여러 가지로 열어 두고, 운영 기준은 하나로 맞춥니다 |
| 누가 쓰나 | 에이전트를 쓰는 현업 사용자, 업무 과제를 맡은 과제 오너, 플랫폼 관리자 |
| 무엇을 하나 | 노코드 · 스킬 · 코드로 에이전트 만들기, 미리보기 · 게시, 허브에서 찾아 대화하기, 품질 평가 · 비용 · 사용량 운영 |
| 다루지 않는 것 | 모델 학습, 데이터 적재 파이프라인 자체 설계. 이런 일은 Databricks 기본 기능을 그대로 씁니다 |

### 핵심 생각 — 화면은 하나, 일은 Databricks 가

Agent Studio 는 자체 저장소나 자체 권한 체계를 새로 만들지 않습니다.
화면(셸)만 직접 만들고, 권한 · 실행 · 기록 · 평가는 Databricks 기본 기능에 맡깁니다.

| 하는 일 | 맡는 Databricks 기능 |
|---|---|
| 권한 · 스킬 · 함수 · 데이터 | Unity Catalog (과제마다 스키마 하나, 계정 그룹으로 역할 구분) |
| 모델 호출 · 한도 · 가드레일 | Unity AI Gateway (과제별 모델 서비스, 예산 · 서비스 정책) |
| 에이전트 실행 | Agent Bricks (Agent Bricks CLI 로 만든 실행 서버), Databricks Apps |
| 데이터 질문 | Genie (Genie Agents) |
| 문서 검색 | AI Search, Lakebase Search |
| 추적 · 평가 · 모니터링 | MLflow (트레이스 · 평가 데이터셋 · 채점기) |
| 앱 상태 · 이력 | Lakebase (PostgreSQL) |
| 무거운 작업 (게시 · 색인 · 평가) | Lakeflow Jobs |

## 역할 3개

화면과 메뉴는 세 역할이 같고, 역할에 따라 누를 수 있는 단추와 대시보드 범위만 달라집니다.

| 역할 | 하는 일 |
|---|---|
| 사용자 | 허브에서 공식 에이전트를 찾아 대화합니다. 나만 쓰는 초안 에이전트도 만들 수 있습니다 |
| 과제 오너 | 업무 과제 하나를 책임집니다. 구성원 · 예산 · 모델 · 도구를 정하고, 게시 요청을 승인합니다 |
| 관리자 | 플랫폼 기본값 · 정책 등급 · 가드레일 · 연결 · 메뉴를 관리하고 전체 사용량 · 비용을 봅니다 |

과제(project)는 "어느 부서의 어떤 업무를 위한 에이전트 묶음인가"를 나타내는 단위입니다.
권한 · 예산 · 품질 기준이 모두 과제 단위로 걸립니다.

## 주요 흐름

1. **과제 등록** — 과제 오너가 과제를 신청하면 프로비저너 Job 이 UC 스키마 · 계정 그룹 · 모델 서비스 · 예산을 만듭니다
2. **만들기** — 다섯 가지 방법 중 하나로 시작합니다
   - 노코드: 말이나 폼으로 지침 · 스킬 · 데이터를 채움
   - 스킬: 짧은 지시문 + 스킬 묶음 (스킬 = 에이전트에 붙이는 업무 요령 문서)
   - 프레임워크: LangGraph · OpenAI Agents SDK 코드 (Agent Bricks CLI)
   - 멀티 에이전트: 여러 에이전트를 대화형 · 예약 · 배치로 묶음
   - 데이터 질문: 표를 골라 말로 묻는 Genie 에이전트
3. **미리보기** — 초안을 공용 실행 서버에서 바로 돌려 보고, 트레이스로 단계별 동작을 확인합니다
4. **게시** — 게시 요청 → 과제 오너 승인 → 게시 Job 이 실행 설정 · 권한 · 실험을 만듭니다
5. **허브 대화** — 사용자는 허브에서 공식 에이전트를 찾아 자기 권한으로 대화합니다
6. **품질 · 운영** — 평가 세트 · 채점기로 품질을 재고, 현황 대시보드에서 사용량 · 비용 · 문제를 봅니다

## 구조

```mermaid
flowchart LR
  U["사용자 · 과제 오너 · 관리자"] --> S["셸 앱<br/>React + FastAPI<br/>Databricks Apps"]
  S --> LB["Lakebase<br/>앱 상태 · 이력"]
  S --> J["Lakeflow Jobs<br/>프로비저닝 · 게시 · 색인 · 평가"]
  S --> RT["공용 실행 서버<br/>Agent Bricks"]
  J --> UC["Unity Catalog<br/>과제 스키마 · 스킬 · 함수"]
  RT --> GW["Unity AI Gateway<br/>모델 · 한도 · 가드레일"]
  RT --> G["Genie · AI Search<br/>데이터 질문 · 문서 검색"]
  RT --> ML["MLflow<br/>트레이스 · 평가"]
  RT --> UC
```

- 셸 앱은 요청 받기 · 상태 보여 주기만 하고, 오래 걸리는 일은 Job 으로 넘깁니다
- 공용 실행 서버 하나가 여러 에이전트 설정(Agent Spec)을 받아 실행합니다
- 모든 데이터 · 도구 호출은 요청한 사용자의 권한으로 나갑니다

## 폴더 구조

| 폴더 | 내용 |
|---|---|
| `apps/shell` | 셸 앱. `backend`(FastAPI) · `frontend`(React + Vite) · `tests` |
| `apps/harness-runtime` | 공용 실행 서버 (Agent Bricks CLI LangGraph 템플릿 기반). `vendor` 는 `packages` 에서 복사해 넣는 사본 |
| `apps/mockup-site` | 목업을 정적 사이트로 띄우는 작은 서버 |
| `packages/agent-spec` | 에이전트 설정 형식(Agent Spec)과 템플릿 · 실행 엔진 목록 |
| `packages/harness` | 실행 루프 · 도구 · 지식 검색 · 기억 |
| `packages/platform-core` | 설정 · Lakebase 스키마 · 마이그레이션 |
| `packages/provisioner` | 과제 리소스(스키마 · 그룹 · 모델 서비스 · 예산 · 가드레일) 만들기 |
| `packages/agent-app-template` | 에이전트 전용 앱 만들기 도우미 |
| `jobs` | Lakeflow Jobs 진입점 (게시 · 스킬 · 색인 · 평가 · 모니터링 등) |
| `bundles` | Declarative Automation Bundle 정의 (셸 앱 + 플랫폼 Job) |
| `templates` | 에이전트 템플릿 (YAML) |
| `skills_std` | 플랫폼 표준 스킬 |
| `skills_project` | 업무 과제 예시 스킬 |
| `scripts` | 부트스트랩 · 빌드 · 배포 · 점검 스크립트 |
| `tests` | 저장소 전체 테스트 실행기와 통합 테스트 |
| `docs/ui-v2-mockups` | 화면 목업 (정적 HTML, 가상 회사 데이터) |
| `docs/ui-v2-mockups-design` | 디자인 토큰 · 아이콘 · 도움말을 입힌 목업 |
| `docs/design-system.md` | 화면 디자인 규칙 |

## 빠른 시작

### 사전 요구

- Unity Catalog 가 켜진 Databricks 워크스페이스, 그리고 카탈로그 하나에 대한 관리 권한
- Databricks CLI (`databricks` 가 PATH 에 있어야 함), Agent Bricks CLI (`agentbricks`)
- Python 3.11 + [uv](https://docs.astral.sh/uv/), Node.js 18 이상
- 서버리스 SQL 웨어하우스, Lakebase 프로젝트 (`agent-studio`, 앱 상태용)

### 설정 값

| 항목 | 넣는 곳 | 예시 |
|---|---|---|
| CLI 프로필 | 환경 변수 `DATABRICKS_CONFIG_PROFILE` | `<your-profile>` |
| 카탈로그 | `AS_CATALOG` (두 `app.yaml`), 번들 변수 `catalog` | `<your-catalog>` (기본값 `agent_studio`) |
| SQL 웨어하우스 | 번들 변수 `warehouse_id` | `<warehouse-id>` |
| 셸 앱 서비스 주체 | 번들 변수 `shell_sp` (첫 배포 뒤 앱의 application id) | `<shell-sp-application-id>` |
| 실행 서버 주소 | `apps/shell/app.yaml` 의 `AS_RUNTIME_URL` | `https://agent-bricks-agent-studio-rt-<workspace-id>.aws.databricksapps.com` |
| 실행 서버 설정 | `apps/harness-runtime/app.yaml` 의 `<admin-email>` · `<experiment-id>` 등 자리표시 | 배포한 워크스페이스 값 |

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

플랫폼 스키마 · 볼륨 · 표준 스킬을 만듭니다. 여러 번 돌려도 같은 결과입니다.

```bash
AS_CATALOG=<your-catalog> .venv311/bin/python scripts/bootstrap_platform.py
```

### 3. 공용 실행 서버 배포

```bash
scripts/build_runtime.sh            # packages → apps/harness-runtime/vendor 복사
(cd apps/harness-runtime && agentbricks deploy)
```

### 4. 셸 앱 · 플랫폼 Job 배포 (번들)

```bash
scripts/build_shell.sh              # 단위 테스트 통과 뒤 apps/shell/dist_app 조립
cd bundles
databricks bundle deploy -t dev \
  --var catalog=<your-catalog> --var warehouse_id=<warehouse-id> --var shell_sp=<shell-sp-application-id>
```

> 번들 target 은 워크스페이스마다 하나만 둡니다. 같은 워크스페이스에 target 을 여럿 배포하면 Job 이 겹쳐 생깁니다.
> 배포 뒤 `scripts/check_duplicate_jobs.py` 로 같은 이름 Job 이 없는지 확인할 수 있습니다.

### 로컬 실행

실제 Databricks API 에 붙는 셸 백엔드와 Vite 개발 서버를 함께 띄웁니다.

```bash
.venv311/bin/python apps/shell/tests/e2e/local_server.py              # 백엔드 :8710 + 화면 :5710
.venv311/bin/python apps/shell/tests/e2e/local_server.py --ui none    # API 만
```

단위 테스트는 저장소 전체를 한 번에 돌립니다.

```bash
.venv311/bin/python tests/run_tests.py
```

### 목업 보기

목업은 빌드 없이 브라우저로 엽니다 (React · Babel 은 CDN 에서 받음).

```bash
python3 -m http.server 8789 -d docs
# http://127.0.0.1:8789/ui-v2-mockups-design/index.html
```

목업의 회사 · 사람 · 수치는 모두 가상 데이터입니다.

## 상태

- **개발 중**입니다. 화면 · API · 설정 형식은 예고 없이 바뀔 수 있습니다
- 다음 Databricks 기능은 아직 Beta 라서, 워크스페이스에서 켜져 있어야 해당 화면이 동작합니다

| 기능 | 쓰는 곳 | 상태 |
|---|---|---|
| UC Skills | 스킬 게시 · 검색 | Beta |
| Unity AI Gateway 서비스 정책 (민감 정보 탐지 · 사용자 지정 Python 정책) | 가드레일 | Beta |
| UC agent services | 에이전트 등록 · 호출 | Beta |
| Agent Memory · Agent Sessions | 대화 기억 | Beta |
| MLflow Issue Detection · Review Queues | 품질 › 문제 찾기 · 사람 검토 | Beta |

## 라이선스

라이선스: 정해지는 대로 추가합니다.
