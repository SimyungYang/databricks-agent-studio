---
name: store-inventory-anomaly
description: >-
  매장 재고가 이상한지(품절 위험 · 과잉 재고 · 판매 대비 재고 불균형) 판단해 달라는 요청에 사용한다. 매장 재고 표의 재고 · 안전 재고 · 재고 일수(days_of_cover) ·
  이동 중 수량으로 기준표에 따라 판정하고, 매장 간 재고 이동 · 발주 제안을 우선순위와 함께 준다. 트리거 - 재고 부족, 품절, 과잉 재고, 재고 이상, 매장 재고, 재고 이동
metadata:
  agentstudio.requires_tools: ""
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "리테일"
---

# 매장 재고 이상 판단

## 판정 기준
| 판정 | 조건 | 할 일 |
|---|---|---|
| 품절 | on_hand = 0 이고 in_transit = 0 | 즉시 이동 · 긴급 발주 |
| 품절 위험 | on_hand < safety_stock 또는 days_of_cover < 3 | 이동 · 발주 검토 |
| 정상 | days_of_cover 3 ~ 30 | — |
| 과잉 | days_of_cover > 30 이고 on_hand ≥ safety_stock × 4 | 다른 매장으로 이동 · 프로모션 후보 |

## 순서
1. 범위를 정한다: 매장(또는 지역 · 매장 유형) · 카테고리 · 기준일(기본 최신 스냅숏).
2. 데이터 질문 도구로 대상 매장 · 품목의 on_hand · safety_stock · days_of_cover · in_transit 을 조회한다.
3. 기준표로 판정해 **품절 → 품절 위험 → 과잉** 순서로 표를 만든다 (상위 10행).
4. 품절 · 위험 품목마다 같은 지역의 과잉 매장을 찾아 **재고 이동 제안**(보낼 매장 · 받을 매장 · 수량)을 쓴다.
5. 이동으로 채울 수 없으면 발주 제안으로 남긴다. 실제 이동 · 발주 등록은 하지 않는다.
6. 끝에 `기준: <스냅숏 날짜> · 판정 기준 = 매장 재고 이상 판단 스킬`.

## 하지 않는 것
- 판매 예측 수치를 지어내지 않는다. 재고 일수는 표의 값을 쓴다.
- 이동 · 발주를 실행했다고 말하지 않는다.
