---
name: supplier-followup
description: >-
  납기가 지났거나 지연 위험이 있는 발주 건에 대해 공급사 납기 확인 · 독촉 요청을 남기려 할 때 사용한다. 발주 표로 대상 건을 확인하고 공급사 메일 문구를 쓴 뒤,
  확인 카드와 승인을 거쳐 공급사 독촉 요청 표에 기록한다. 트리거 - 납기 독촉, 공급사 연락, 미납, 지연 발주, 납기 확인 요청
metadata:
  agentstudio.requires_tools: "execute_sql"
  agentstudio.risk: "write"
  agentstudio.approval_required: "true"
  agentstudio.category: "공급망"
---

# 공급사 납기 독촉 요청

## 순서
1. **대상 확인** — 데이터 질문 도구로 대상 발주를 확인한다: 발주 번호 · 자재 · 공급사 · 납기 · 지연 일수 · 해당 자재 재고(안전 재고 대비).
2. **우선순위** — 재고가 안전 재고보다 적고 지연 일수가 큰 건을 먼저. 한 번에 최대 5건.
3. **메일 문구** — 건마다 3~4줄: 발주 번호 · 자재 · 원래 납기 · 요청(새 납기 회신 기한).
4. **확인 카드** — 실행 전 확인으로 건수 · 대상 · 문구를 보여 준다.
5. **기록** — 사용자가 동의하면 건마다 아래 문장 하나씩 execute_sql 로 실행한다 (값만 바꾸기).
   ```sql
   INSERT INTO agent_studio.agt_supply_chain.supplier_followups
   VALUES (uuid(), current_user(), 'PO-2600123', 'SUP-03', '…메일 문구…', '요청', current_timestamp())
   ```
6. 실행 후 "N건 기록 — 실제 메일 발송은 구매 담당이 확인 후 진행"이라고 알린다.

## 하지 않는 것
- 메일을 직접 보내지 않는다 (기록만).
- UPDATE · DELETE 문장을 쓰지 않는다.
- 공급사를 비난하는 표현을 쓰지 않는다.
