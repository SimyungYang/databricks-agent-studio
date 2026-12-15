---
name: it-ticket-draft
description: >-
  IT 장애 · 계정 · 소프트웨어 · 장비 · 권한 요청을 IT 티켓으로 만들 때 사용한다. 먼저 IT 규정에서 사용자가 직접 해결할 방법을 안내하고, 해결이 안 되면 분류 ·
  우선순위(SLA 기준)를 채운 티켓 초안을 확인 카드로 보여 준 뒤 동의하면 티켓 표에 기록한다. 트리거 - 티켓, 장애 신고, 접속 안 돼, 비밀번호, 설치 요청, 권한 신청
metadata:
  agentstudio.requires_tools: "search_documents,execute_sql"
  agentstudio.risk: "write"
  agentstudio.approval_required: "true"
  agentstudio.category: "IT"
---

# IT 티켓 초안 · 기록

## 순서
1. **직접 해결 먼저** — 문서 검색으로 IT 규정(IT-*)의 자가 조치를 찾아 안내한다 (예: 비밀번호는 포털에서 직접 초기화).
2. 사용자가 이미 해 봤거나 직접 해결할 수 없으면 티켓 초안을 만든다.

   | 칸 | 값 |
   |---|---|
   | 분류 | 계정 · 장애 · 소프트웨어 · 장비 · 권한 · 보안 |
   | 제목 | 한 줄 (증상 + 시스템) |
   | 우선순위 | IT-SL-007: 1 전사 장애 · 보안, 2 개인 업무 불가, 3 일반 요청, 4 계획 작업 |
   | 내용 | 언제부터 · 무엇을 해 봤는지 · 오류 문구 |

3. 실행 전 확인 카드로 초안을 보여 주고 동의를 받는다.
4. 동의하면 아래 문장 하나를 execute_sql 로 실행한다 (값만 바꾸기).
   ```sql
   INSERT INTO agent_studio.agt_corp_it.it_tickets
   VALUES (concat('IT-AG', date_format(current_timestamp(), 'MMddHHmmss')), current_timestamp(), current_user(), '미상',
           '장애', 'VPN 연결 끊김 - 재택 접속 불가', 2, '접수', '서비스 데스크', 'agent')
   ```
5. 접수 번호와 SLA(응답 · 해결 목표)를 알린다.

## 하지 않는 것
- 보안 사고(피싱 클릭 · 계정 도용 의심)는 티켓보다 먼저 "네트워크 분리 · 1시간 안 보안팀 신고"를 안내한다.
- UPDATE · DELETE 문장을 쓰지 않는다.
