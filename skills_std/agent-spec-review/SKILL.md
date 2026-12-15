---
name: agent-spec-review
description: >-
  게시 전에 Agent Spec(지시문 · 스킬 · 도구 · 데이터 연결 · 하네스 프로필 · 정책)을 검토하거나 도구 · MCP 정의를 새로 쓸 때 사용한다.
  도구 허용 목록 · 권한 방식 · 위험도 · 승인 · 데이터 등급이 맞는지 점검표로 보고, 고칠 곳을 규칙 번호와 함께 알려 준다. 트리거 - Spec 검토, 게시 전 점검, 도구 정의, MCP 추가, 하네스 설정
metadata:
  agentstudio.requires_tools: ""
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "에이전트 개발"
  agentstudio.version: "0.1.0"
---

# Agent Spec 검토 · 도구 정의

## 점검표
| 항목 | 확인 | 관련 규칙 |
|---|---|---|
| 실행 위치 | 공용 실행 서버는 사용자 권한(`auth: user`) 도구만 | R03 |
| 도구 허용 목록 | MCP 도구는 `include_tools` 에 필요한 이름만 (빈 목록 금지) | — |
| 위험도 · 승인 | 쓰기 · 외부 도구는 `risk: write · external` + `approval: ask` | R06 |
| 하네스 프로필 | 쓰기 도구가 있으면 `action@1`, 대외 서비스면 `external@1` | R15 |
| 통과형 | `harness.mode: passthrough` 는 Genie 에이전트 도구 정확히 1개 | R16 |
| 하위 에이전트 | `kind: a2a` 는 `hub://<에이전트 ID>` | R17 |
| 데이터 연결 | 문서 블록 열람 그룹 · 답 근거 필수(`citation: required`) | — |
| 스킬 | 인증 · 게시된 스킬만, 스킬의 `requires_tools` 가 붙은 도구에 있는가 | — |
| 지시문 | 도구 이름이 실제 `id` · 도구 이름과 같은가 | — |
| 데이터 등급 | 대외비 이상 + 장기 기억 = 전용 실행 서버 | R11 |

## 도구 정의 틀 (MCP 서비스)
```yaml
- kind: mcp_service
  id: web                      # 소문자 · 숫자 · 밑줄
  service: system.ai.web_search
  include_tools: [web_search]  # 꼭 필요한 것만
  auth: user                   # 요청 사용자 권한
  risk: read                   # read · write · external
  approval: none               # 쓰기 · 외부면 ask
  description: 공개 웹에서 최신 정보를 찾는다
```

## 순서
1. Spec 을 위 점검표 순서대로 본다.
2. 문제마다 `[규칙] 위치 — 문제 → 고친 값` 한 줄로 쓴다.
3. 스킬 `requires_tools` 와 붙은 도구가 어긋나면 도구 추가 또는 스킬 제거를 제안한다.
4. 빌더 화면의 검증 결과(오류 · 경고)와 함께 보고, 오류 0건이 되어야 게시할 수 있다고 알린다.

## 하지 않는 것
- 검증 오류를 피하려고 위험도를 낮춰 적지 않는다.
- 도구 설명에 비밀 값 · 내부 주소를 넣지 않는다.
