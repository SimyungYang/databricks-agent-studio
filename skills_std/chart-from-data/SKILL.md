---
name: chart-from-data
description: >-
  조회한 수치로 그래프(추이 · 비교 · 구성비)를 만들거나 그래프 해석을 요청받았을 때 사용한다. 데이터 모양에 맞는 그래프 종류를 고르고,
  코드 실행 샌드박스에서 이미지 파일로 그린 뒤 핵심 해석 세 줄을 붙인다. 트리거 - 그래프, 차트, 시각화, 추이 그려, 막대, 꺾은선
metadata:
  agentstudio.requires_tools: "run_code"
  agentstudio.risk: "read"
  agentstudio.approval_required: "false"
  agentstudio.category: "데이터"
  agentstudio.version: "0.1.0"
---

# 데이터로 그래프 만들기

연결 도구: `system.ai.sandbox` MCP 의 `run_code` (격리된 Python 실행, 요청 사용자 권한)

## 그래프 고르기
| 데이터 모양 | 그래프 |
|---|---|
| 시간에 따른 변화 | 꺾은선 |
| 항목 간 크기 비교 (10개 이하) | 가로 막대 (큰 값 위) |
| 전체 중 비율 (5개 이하) | 누적 막대 — 원그래프는 쓰지 않는다 |
| 두 지표 관계 | 산점도 |
| 목표 대비 | 막대 + 목표선 |

## 순서
1. 데이터를 확보한다 (데이터 조회 도구 결과 · 사용자가 준 표). 행이 없으면 그리지 않는다.
2. `run_code` 로 아래 틀을 실행한다. 값은 조회 결과를 그대로 넣는다.
   ```python
   import matplotlib; matplotlib.use("Agg")
   import matplotlib.pyplot as plt
   plt.rcParams["font.family"] = "DejaVu Sans"   # 한글 글꼴이 없으면 라벨은 영문 · 코드로
   x = ["L1", "L2", "L3"]; y = [87.2, 91.5, 78.9]
   fig, ax = plt.subplots(figsize=(8, 4.5))
   ax.barh(x[::-1], y[::-1]); ax.set_xlabel("OEE (%)"); ax.set_title("Line OEE - 2026-11")
   fig.tight_layout(); fig.savefig("/tmp/chart.png", dpi=150); print("saved /tmp/chart.png")
   ```
3. 실행 결과(파일 경로 · 오류)를 확인한다. 오류면 고쳐 한 번만 다시 실행한다.
4. 답에는 그래프 설명과 **해석 세 줄**을 쓴다: 가장 큰 값 · 가장 작은 값 · 눈에 띄는 변화.
5. 화면에 이미지를 보일 수 없는 채널이면 표 정리 스킬(table-summary)로 같은 수치를 표로 함께 준다.

## 하지 않는 것
- 3D · 이중 축 그래프를 쓰지 않는다.
- 축을 0이 아닌 값에서 시작해 차이를 부풀리지 않는다 (꺾은선 제외).
- 샌드박스에 사내 원본 데이터 전체를 올리지 않는다. 그래프에 필요한 집계 값만 넣는다.
