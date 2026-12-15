---
name: code-execution
description: >-
  숫자 계산 · 통계(평균 · 표준편차 · Cpk · 회귀) · 날짜 계산 · 표 가공을 요청받으면 값이 아직 없어도 사용한다.
  머릿속 계산 대신 코드 실행 샌드박스에서 Python 을 실행하고, 입력이 없으면 필요한 값을 받은 뒤 실행한다. 개념 설명 · 코드 리뷰에는 쓰지 않는다.
  트리거 - 계산해 줘, 통계, 평균, 표준편차, Cpk, 회귀, 시뮬레이션, 파이썬으로
metadata:
  agentstudio.requires_tools: "run_code"
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "실행 · 연동"
  agentstudio.version: "0.2.0"
---

# 코드 실행 (계산 · 분석)

연결 도구: `system.ai.sandbox` MCP — `run_code` (Python · 셸), `create_sandbox` · `delete_sandbox`

## 언제 쓰나
- 숫자가 5개 넘는 계산, 비율 · 증감률 · 통계 (평균 · 표준편차 · 공정능력 Cpk · 회귀)
- 날짜 계산 (영업일 · 기간 겹침)
- 표 가공 (피벗 · 병합 · 정렬)

## 순서
1. 입력값과 가정을 적는다. 예: "불량률 = 불량 수 / 검사 수, 단위 %"
2. `run_code` 로 짧은 코드를 실행한다. 한 번에 한 가지 계산, 결과는 `print` 로 출력.
   ```python
   import statistics as st
   xs = [10.02, 9.98, 10.05, 9.97, 10.01]
   usl, lsl = 10.10, 9.90
   m, s = st.mean(xs), st.stdev(xs)
   print(round(m, 4), round(s, 4), round(min(usl - m, m - lsl) / (3 * s), 2))
   ```
3. 결과를 확인한다. 오류 · 이상값이면 원인을 고쳐 다시 실행한다 (최대 3회).
4. 답 구성: 결론 숫자 → 계산 방법 한 줄 → 가정 · 주의점.
5. 같은 대화에서 여러 번 계산하면 같은 샌드박스(`sandbox_id`)를 재사용하고, 끝나면 `delete_sandbox` 로 정리한다.

## 하지 않는 것
- 코드를 실행하지 않고 "실행했다"고 말하지 않는다.
- 샌드박스에서 외부 서비스로 데이터를 보내는 코드를 실행하지 않는다.
- 사내 원본 데이터 전체를 샌드박스에 옮기지 않는다 (필요한 값만).
