---
name: skill-authoring
description: >-
  새 에이전트 스킬(SKILL.md 폴더)을 쓰거나 기존 스킬을 고칠 때 사용한다. 플랫폼 검증 규칙(이름 = 폴더, 설명 1024바이트 이하, 표준 키,
  metadata 문자열, 500줄 이하)을 지키고, 잘 불리는 설명 · 트리거 문장과 시험 질문을 함께 만든다. 트리거 - 스킬 만들기, SKILL.md, 스킬 설명, 트리거, 스킬 고치기
metadata:
  agentstudio.requires_tools: ""
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "에이전트 개발"
  agentstudio.version: "0.1.0"
---

# 스킬 작성 (SKILL.md)

## 플랫폼 검증 규칙
| 항목 | 규칙 |
|---|---|
| `name` | 소문자 · 숫자 · 하이픈 1~64자, 폴더 이름과 같게, 하이픈 연속 · 앞뒤 금지 |
| `description` | 1~1024바이트 (한글 약 340자), **무엇 + 언제 + 트리거 키워드** |
| 머리말 키 | `name` · `description` · `license` · `compatibility` · `allowed-tools` · `metadata` 만 |
| `metadata` | 문자열 → 문자열 (따옴표로 감싸기). 플랫폼 키는 `agentstudio.` 로 시작 |
| 본문 | 500줄 이하. 길면 `references/` 파일로 나누고 본문에서 실제 경로로 링크 |
| 보안 | 비밀 값 · 지시 무시 유도 문구 금지, 외부 주소가 있으면 위험도 external |

## 플랫폼 metadata 키
- `agentstudio.requires_tools` — 필요한 도구 이름 (쉼표 구분, 예: `web_search,run_code`)
- `agentstudio.risk` — `read` · `write` · `external` (write · external 은 오너 인증 필요)
- `agentstudio.category` — 분류

## 순서
1. 한 스킬 = 한 가지 일. 두 가지 이상이면 나눈다.
2. 설명을 먼저 쓴다: "{무엇을} 해야 할 때 사용한다. {어떻게} 한다. 트리거 - {사용자가 실제로 쓰는 말 5~8개}"
3. 본문: `# 제목` → `## 언제 쓰나` → `## 순서`(번호, 도구 이름 · 판단 기준 · 출력 형식) → `## 하지 않는 것`
4. 시험 질문 4~6개를 만든다: 불려야 할 질문 절반, 비슷하지만 부르면 안 될 질문 절반.
5. 스킬 스튜디오에서 검증 → 시험(호출 정확도 0.8 이상) → 인증 → 게시.

## 하지 않는 것
- 설명에 "모든 질문에 사용"처럼 넓은 문장을 쓰지 않는다 (다른 스킬을 가린다).
- 본문에 지시문(역할 · 말투) 전체를 복사하지 않는다.
