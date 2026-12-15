---
name: agentbricks-cli
description: >-
  코드 방식으로 에이전트를 만들거나 고칠 때 Agent Bricks CLI(agentbricks) 프로젝트 작업에 사용한다. init 으로 시작하고 agent.toml 바인딩 ·
  도구 추가 · 로컬 실행(dev) · 배포(deploy) 순서를 따르며, 배포한 앱은 Agent Studio 로 가져와 허브 · 평가에 붙인다. 트리거 - agentbricks, 코드로 만들기, agent.toml, 배포, init, dev 서버
metadata:
  agentstudio.requires_tools: ""
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "에이전트 개발"
  agentstudio.version: "0.1.0"
---

# Agent Bricks CLI 프로젝트 작업

CLI 에 들어 있는 작업 안내 스킬(`agent-bricks-workflow`)이 원본이다. 명령 옵션은 항상 `agentbricks <명령> --help` 로 확인한다.

## 작업 고르기
| 하려는 일 | 명령 · 할 일 |
|---|---|
| 새 에이전트 | `agentbricks init <폴더>` — 프레임워크는 `--help` 의 목록에서 사용자가 고른 것 |
| 기존 에이전트 옮기기 | `agentbricks init --existing --framework <프레임워크> <폴더>` 후 생성된 이관 안내 스킬을 읽기 |
| 로컬 실행 | `agentbricks dev` (배포가 목적이면 꼭 필요하지 않다) |
| 배포 | `agentbricks deploy` — 프로젝트 `app.yaml` 에 실제 `command:` 가 있어야 한다 |
| 도구 · 기억 · 세션 · 트레이스 | 바인딩은 `agent.toml`, 권한은 실행 주체 기준으로 확인 |

## 순서
1. 프로젝트의 `agent.toml` · `AGENTKIT_CONTRACT.md` · `AGENTS.md` 를 먼저 읽는다.
2. 사용자가 고른 모델 · 도구 · 승인 정책을 바꾸지 않는다.
3. 프로필은 `-p <프로필>` 을 명령 앞에 둔다. 결과를 코드로 읽을 땐 `--output json`.
4. 배포 후 확인: 앱 상태 RUNNING, 요청 1건 응답, 트레이스 기록.
5. Agent Studio 연결: 만들기 → 코드로 만들기 → "배포한 앱 가져오기"로 등록하면 허브 · 권한 · 평가 · 비용이 같은 방식으로 붙는다.
   - 앱 실험에 셸 서비스 주체 편집 권한이 있어야 피드백 · 평가가 트레이스에 붙는다

## 하지 않는 것
- 사용자가 요청하지 않은 배포 · 삭제 · 실제 호출을 하지 않는다.
- 기존 앱 위에 새 프로젝트를 덮어쓰지 않는다.
- SDK 에 없는 API 를 지어내지 않는다. 설치된 CLI 의 도움말이 기준이다.
