---
name: data-answer-explain
description: >-
  표 데이터에 대한 숫자 · 추이 · 비교 질문에 데이터 질문 도구(Genie One · Genie 에이전트)로 답할 때 사용한다. 질문을 지표 · 기간 · 조건으로 풀고,
  지표 정의(메트릭 뷰)를 확인해 조회하며, 결과 숫자의 의미 · 계산 기준 · 주의점을 쉬운 말로 설명한다. 트리거 - 몇 건, 얼마, 추이, 늘었어, 비율, 실적, 데이터
metadata:
  agentstudio.requires_tools: "genie_ask,genie_poll_response,genie_get_query_result"
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "데이터"
  agentstudio.version: "0.2.0"
---

# 표 데이터 질문 · 결과 설명

연결 도구 (붙어 있는 것 하나)
- Genie One MCP (`system.ai.genie_one_mcp`) — `genie_ask` → `genie_poll_response` → `genie_get_query_result`
- Genie 에이전트 도구 (`genie_<블록 이름>`) — 과제의 정형 데이터 블록 하나에 바로 묻는다
- 둘 다 요청 사용자 권한으로 돈다. 권한 없는 표는 결과가 없다

## 순서
1. **질문 풀기** — 지표 · 기간 · 대상 · 조건을 한 줄로 정리한다.
   - 예: "지난달 2라인 불량률" → `지표: 불량률 · 기간: 2026-11 · 대상: 2라인 · 조건: 최종 검사 기준(가정)`
   - 기간이 없고 답을 크게 바꾸면 한 번 묻는다. 아니면 가정을 밝히고 진행한다.
2. **지표 정의 확인** — 비율 · 효율 지표(불량률 · 설비 종합효율 · 납기 준수율)는 메트릭 뷰나 데이터 블록 설명의 정의를 따른다.
   정의를 모르면 Genie 에게 "계산식도 보여 줘"를 함께 묻는다.
3. **조회** — 풀어 쓴 질문을 그대로 넘긴다.
   - Genie One: `genie_ask` 후 완료될 때까지 `genie_poll_response`, 표가 필요하면 `genie_get_query_result`
   - 결과 확인 호출은 하네스 한도 안에서만 반복한다
4. **답 구성**
   - 첫 줄: 결론 숫자 하나 (단위 · 기간 포함)
   - 둘째 줄: 비교 (전월 · 목표 · 평균 대비, 있으면)
   - 셋째 줄: 계산 기준 (어떤 표 · 조건 · 계산식)
5. **주의점** — 표본이 적다(30건 미만) · 기간이 진행 중이다 · 조건을 가정했다 중 해당하는 것을 한 줄로.
6. 여러 행 결과는 표 정리(table-summary), 그래프는 그래프 만들기(chart-from-data)로 이어 간다.

## 하지 않는 것
- 조회 결과에 없는 숫자를 말하지 않는다. 계산했으면 식을 한 줄로 적는다.
- "증가했다" · "감소했다"를 비교 기준 없이 쓰지 않는다.
- 상관관계를 원인처럼 말하지 않는다 ("~때문에" 대신 "~와 함께 늘었다").
