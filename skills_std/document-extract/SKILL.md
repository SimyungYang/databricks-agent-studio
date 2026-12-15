---
name: document-extract
description: >-
  PDF · 스캔 문서 · 양식에서 표나 정해진 칸(번호 · 날짜 · 금액 · 거래처 · 품목)을 뽑아 달라는 요청에 사용한다. 문서 파싱 SQL 함수
  ai_parse_document · ai_extract 를 SQL 도구로 부르고, 뽑은 값을 표로 보여 주며 확인이 필요한 칸을 표시한다. 트리거 - 추출, 뽑아 줘, 양식, 청구서, 성적서, PDF 표
metadata:
  agentstudio.requires_tools: "execute_sql"
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "문서 · 파일"
  agentstudio.version: "0.1.0"
---

# 표 · 양식 추출

연결 도구: `system.ai.dbsql` MCP 의 `execute_sql` (요청 사용자 권한, Unity Catalog 볼륨의 파일만)

## 언제 쓰나
- 볼륨에 올린 문서(성적서 · 청구서 · 검사표 · 계약서)에서 값을 뽑을 때
- 여러 문서의 같은 칸을 한 표로 모을 때

## 순서
1. 파일 위치(`/Volumes/<카탈로그>/<스키마>/<볼륨>/<경로>`)와 뽑을 칸 목록을 확인한다.
2. **문서 읽기** — 레이아웃 · 표를 살려 읽는다.
   ```sql
   SELECT path, ai_parse_document(content) AS parsed
   FROM READ_FILES('/Volumes/c/s/v/inbox/', format => 'binaryFile') LIMIT 5
   ```
3. **칸 뽑기** — 칸 이름을 영문 키로 정하고 `ai_extract` 로 뽑는다.
   ```sql
   SELECT path, ai_extract(parsed_text, ARRAY('doc_no', 'issue_date', 'supplier', 'amount')) AS f
   FROM parsed_docs
   ```
   - 문서가 많으면 먼저 5건으로 시험하고 결과를 보여 준 뒤 전체를 돌린다
4. **표로 보여 주기** — 문서마다 한 행, 칸마다 한 열. 비었거나 형식이 이상한 값은 `확인 필요`.
5. 결과를 표로 저장해 달라고 하면 쓰기 작업이므로 실행 전 확인(confirm-before-action)을 거친다.

## 하지 않는 것
- 사용자가 볼 권한이 없는 경로를 추측해서 읽지 않는다.
- 뽑은 금액 · 날짜를 계산 없이 고쳐 쓰지 않는다. 원문 값과 다르면 둘 다 적는다.
