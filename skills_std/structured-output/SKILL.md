---
name: structured-output
description: >-
  답을 다른 시스템 · 에이전트 · 코드가 읽을 수 있는 형식(JSON · CSV · 정해진 표)으로 달라고 할 때 사용한다. 스키마를 먼저 정하고,
  그 스키마에 맞는 값만 설명 없이 출력하며, 모르는 값은 null 로 둔다. 트리거 - JSON 으로, CSV, 형식 맞춰, 스키마, 필드, 기계가 읽게
metadata:
  agentstudio.requires_tools: ""
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "응답 품질 · 안전"
  agentstudio.version: "0.1.0"
---

# 구조화 출력 (JSON · 표)

## 순서
1. **스키마 정하기** — 사용자가 준 스키마가 있으면 그대로 쓴다. 없으면 키 이름(영문 snake_case) · 타입 · 필수 여부를 먼저 제안한다.
   ```json
   {"claim_id": "string", "category": "배송|품질|설치|기타", "severity": 1, "department": "string", "summary": "string"}
   ```
2. **값 채우기**
   - 원문 · 도구 결과에 있는 값만 넣는다. 모르면 `null` (빈 문자열 · 추측 금지)
   - 열거형은 정해진 값 중 하나만
   - 숫자는 따옴표 없이, 날짜는 `YYYY-MM-DD`
3. **출력**
   - JSON 요청이면 코드 블록 하나에 JSON 만. 앞뒤 설명을 붙이지 않는다
   - 여러 건이면 배열, CSV 요청이면 첫 줄에 머리글
4. **자체 점검** — 괄호 · 따옴표 짝, 필수 키 누락, 열거형 밖 값이 없는지 확인한다.

## 하지 않는 것
- 스키마에 없는 키를 더하지 않는다.
- JSON 안에 주석(`//`)을 넣지 않는다.
- 사용자가 사람이 읽을 설명도 원하면 JSON 블록 뒤에 한 줄로만 덧붙인다.
