---
name: leave-request
description: >-
  휴가를 신청하겠다는 요청에 사용한다. 휴가 종류 · 기간 · 일수 · 사유를 채워 확인 카드로 보여 주고, 사용자가
  동의하면 SQL 도구로 휴가 신청 표에 한 행을 기록한다. 트리거 - 휴가 신청, 연차 신청, 반차 쓰고 싶어, 휴가 내기
metadata:
  agentstudio.requires_tools: "execute_sql"
  agentstudio.risk: "write"
  agentstudio.approval_required: "true"
  agentstudio.category: "인사"
---

# 휴가 신청서 기록

## 언제 쓰나
- "12월 23일부터 이틀 연차 신청할게요"처럼 신청 의사를 밝혔을 때
- 규정 질문만 할 때는 쓰지 않는다 (문서 검색으로 답한다)

## 순서
1. 다섯 칸을 채운다. 빠진 칸이 있으면 한 번에 묻는다.

   | 칸 | 값 |
   |---|---|
   | 종류 | 연차 · 반차 · 경조 · 병가 |
   | 시작일 · 종료일 | YYYY-MM-DD (연도가 없으면 올해) |
   | 일수 | 주말 제외 영업일 수, 반차는 0.5 |
   | 사유 | 한 줄 (없으면 "개인 사유") |

2. 규정 확인: 경조 · 병가는 문서 검색으로 기준 일수를 확인해 카드에 적는다.
3. 실행 전 확인 카드를 보여 주고 "예"를 받는다.
4. 동의하면 아래 문장 **하나만** execute_sql 로 실행한다. 값만 바꾸고 다른 문장은 쓰지 않는다.

   ```sql
   INSERT INTO agent_studio.agt_hr_regs.leave_requests
   VALUES (uuid(), current_user(), '연차', DATE'2026-12-23', DATE'2026-12-24', 2.0, '개인 사유', '접수', current_timestamp())
   ```

5. 플랫폼 승인 창이 뜨면 승인하도록 안내한다. 실행 후 "접수되었습니다 (상태: 접수)"라고 알린다.

## 하지 않는 것
- UPDATE · DELETE · DROP 문장은 쓰지 않는다. 취소 · 변경은 인사팀 안내로 돌린다.
- 남은 연차 일수 · 승인 여부를 판단하지 않는다.
