---
name: office-file-generation
description: >-
  답을 엑셀 · 파워포인트 · 워드 · PDF 파일로 만들어 달라는 요청에 사용한다. 코드 실행 샌드박스에서 Python 라이브러리로 파일을 만들고,
  파일 구성(시트 · 장 · 절)과 확인할 점을 알려 준다. 트리거 - 엑셀로, xlsx, PPT 파일, 워드 문서, PDF 로 만들어, 파일로 줘, 다운로드
metadata:
  agentstudio.requires_tools: "run_code"
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "문서 · 파일"
  agentstudio.version: "0.1.0"
---

# 엑셀 · 파워포인트 · 워드 · PDF 만들기

연결 도구: `system.ai.sandbox` MCP 의 `run_code` (격리된 Python 실행)

## 형식별 라이브러리
| 형식 | 라이브러리 | 기본 구성 |
|---|---|---|
| 엑셀 `.xlsx` | openpyxl (또는 pandas `to_excel`) | 시트 1 = 요약, 시트 2 = 원자료, 머리글 굵게 · 열 너비 맞춤 |
| 파워포인트 `.pptx` | python-pptx | 표지 1장 + 내용 장마다 제목(메시지 문장) · 불릿 3개 이내 |
| 워드 `.docx` | python-docx | 제목 · 요약 · 본문 절 · 표 |
| PDF | reportlab 또는 docx 변환 | 본문 문서와 같은 구성 |

## 순서
1. 내용을 먼저 확정한다 (표 · 개요 · 본문). 내용이 없으면 파일을 만들지 않고 묻는다.
2. 라이브러리가 있는지 확인하고 없으면 설치한다: `run_code` 로 `pip install -q python-pptx` 등.
3. 파일을 `/tmp/<알기 쉬운 이름>.<확장자>` 에 저장하는 코드를 `run_code` 로 실행한다.
   - 파일 이름: `2026-12_라인별_OEE.xlsx` 처럼 기간 + 주제
   - 숫자는 숫자 형식으로 (문자로 넣지 않기), 날짜는 `YYYY-MM-DD`
4. 실행 결과에서 저장 경로 · 크기를 확인한다. 오류면 원인을 고쳐 한 번만 다시 실행한다.
5. 답에 파일 구성(시트 · 장 목록)과 내려받는 방법(채널에서 지원하는 경우)을 적는다.
   채널이 파일을 넘길 수 없으면 "샌드박스에 만들었습니다 — 같은 대화에서 내용 확인 가능"이라고 알린다.

## 하지 않는 것
- 매크로 · 외부 링크가 든 파일을 만들지 않는다.
- 개인정보가 든 원자료를 파일에 그대로 넣지 않는다 (개인정보 가리기 먼저).
