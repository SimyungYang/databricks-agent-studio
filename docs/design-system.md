# Agent Studio 디자인 시스템

Agent Studio 의 화면은 로고 하나, 중립색 위주의 팔레트, 한 계열의 선 아이콘, 한 벌의 부품 모양으로 그립니다.
목표는 "조용하고 믿을 만한 사내 업무 도구"입니다. 눈에 띄는 색과 그림은 뜻이 있는 곳에만 둡니다.

<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:20px 0">
  <div style="background:#fff;border:1px solid #DDE3E7;border-top:3px solid #1B3139;border-radius:10px;padding:16px 18px">
    <div style="font-size:12px;color:#536570;font-weight:600;margin-bottom:6px">원칙 1</div>
    <div style="font-size:15px;font-weight:700;color:#1B3139;margin-bottom:6px">아이콘은 꼭 필요할 때만</div>
    <div style="font-size:13px;color:#3E505A;line-height:1.6">메뉴 · 헤더 도구 · 아이콘만 있는 버튼 · 상태 표시에만 씁니다. 이모지는 쓰지 않습니다.</div>
  </div>
  <div style="background:#fff;border:1px solid #DDE3E7;border-top:3px solid #2272B4;border-radius:10px;padding:16px 18px">
    <div style="font-size:12px;color:#536570;font-weight:600;margin-bottom:6px">원칙 2</div>
    <div style="font-size:15px;font-weight:700;color:#1B3139;margin-bottom:6px">색은 뜻이 있을 때만</div>
    <div style="font-size:13px;color:#3E505A;line-height:1.6">화면의 대부분은 중립 슬레이트입니다. 블루는 "누를 수 있음", 상태색은 "상태"를 뜻합니다.</div>
  </div>
  <div style="background:#fff;border:1px solid #DDE3E7;border-top:3px solid #FF3621;border-radius:10px;padding:16px 18px">
    <div style="font-size:12px;color:#536570;font-weight:600;margin-bottom:6px">원칙 3</div>
    <div style="font-size:15px;font-weight:700;color:#1B3139;margin-bottom:6px">화면당 주 동작은 하나</div>
    <div style="font-size:13px;color:#3E505A;line-height:1.6">채운 블루 버튼은 한 화면에 하나만 둡니다. 행마다 반복되는 버튼은 보조 버튼으로 둡니다.</div>
  </div>
</div>

<img src="ui-v2-mockups-design/png/00-brand-sheet.png" alt="CI · 색 · 아이콘 시안" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px">

## 콘솔형 기준 (2026-12-11 — 아래 0~8장보다 우선)

화면은 Databricks 콘솔(작업 공간 화면)과 같은 모양으로 그립니다. 사용자가 콘솔을 쓰다가 Agent Studio 로 넘어와도 같은 제품처럼 느끼게 하려는 것입니다.
- 사용자 원문: "UI를 기존 Databricks 콘솔과 유사한 테마/스타일로 구성하자."
- 기준 화면: 콘솔 Discover › Browse, 보조 참고: 콘솔 계열 앱 화면 · "표 고르기" 모달
- 값 출처: Databricks 공개 디자인 시스템 `@databricks/design-system` 2.0.19 의 색 · 토큰 · 작업 공간 틀 템플릿

<div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin:16px 0">
  <div style="background:#F7F7F7;border:1px solid #EBEBEB;border-radius:8px;padding:14px 16px"><div style="font-size:12px;color:#6F6F6F">틀</div><div style="font-size:14px;font-weight:600;color:#161616;margin:4px 0">회색 바탕 + 흰 본문 판</div><div style="font-size:12.5px;color:#424242;line-height:1.55">상단 막대 · 왼쪽 메뉴는 회색 바탕 위, 본문만 흰 둥근 판(12px · 1px 테두리 · 여백 8px)</div></div>
  <div style="background:#fff;border:1px solid #EBEBEB;border-radius:8px;padding:14px 16px"><div style="font-size:12px;color:#6F6F6F">동작</div><div style="font-size:14px;font-weight:600;color:#161616;margin:4px 0">주 단추는 검정, 선택은 회색</div><div style="font-size:12.5px;color:#424242;line-height:1.55">파랑은 켜기 · 체크 · 포커스 · 정보 안내에만. 링크는 진한 글 + 밑줄</div></div>
  <div style="background:#fff;border:1px solid #EBEBEB;border-radius:8px;padding:14px 16px"><div style="font-size:12px;color:#6F6F6F">아이콘</div><div style="font-size:14px;font-weight:600;color:#161616;margin:4px 0">왼쪽 메뉴에만</div><div style="font-size:12.5px;color:#424242;line-height:1.55">메뉴 항목마다 작은 회색 선 아이콘. 본문은 0-1 규칙(최소) 그대로</div></div>
</div>

<img src="ui-v2-mockups-design/png/64-console-hub-after.png" alt="콘솔형 허브" style="width:100%;border:1px solid #EBEBEB;border-radius:8px">

### 글꼴 (T92, 2026-12-12)

화면 글꼴은 Databricks 콘솔과 같은 시스템 글꼴을 씁니다. 웹 글꼴(DM Sans · DM Mono · Pretendard)은 불러오지 않습니다.
- 사용자 원문: "뭔가 폰트가 어색한데.. Databricks 콘솔 글씨체 그대로 적용하면 좋을듯."
- 출처: `@databricks/design-system` 2.0.19 — `global-css/page-defaults.css`(글꼴 묶음) · `design-tokens/themes/du-bois-theme.css`(크기 · 줄 높이 · 굵기) · `design-system/Typography`(제목 단계)

| 항목 | 값 | 출처 |
|---|---|---|
| 본문 글꼴 | -apple-system · BlinkMacSystemFont · Segoe UI · Roboto · Helvetica Neue · Arial · Noto Sans | page-defaults.css 기본 묶음 |
| 한글 | Apple SD Gothic Neo(Mac) · 맑은 고딕(Windows) · Noto Sans KR | 덧붙임 (콘솔 묶음에는 한글 지정 없음 — 운영체제 기본과 같음) |
| 코드 글꼴 | ui-monospace · SFMono-Regular · Menlo (+ Consolas) | du-bois `--db-mono-font-family` |
| 크기 | 11 · 12 · 13(본문) / 제목 18 · 22 · 32 | du-bois `--db-font-size-*`, Title 3 · 2 · 1 |
| 줄 높이 | 16 · 20(본문) · 24 · 28 | du-bois `--db-line-height-*` |
| 굵기 | 400 · 600 | du-bois — medium · bold 는 정의 없음 |

- 고정폭 글꼴은 코드 블록 · SQL · JSON · SKILL.md 편집 칸에만 씁니다
- 카탈로그 · 스키마 · 표 · 함수 이름과 트리 · 목록 · 드롭다운 · 콤보박스의 이름은 본문 글꼴로 씁니다 (콘솔 Catalog Explorer 와 같음)
- 전체 경로(catalog.schema.table) 보조줄만 작은 회색(12px · `--c-muted`)으로 둡니다
- 확인 필요: du-bois 토큰은 글꼴 묶음 맨 앞에 "DM Sans"(불러왔을 때만)를 둡니다. 실제 콘솔이 DM Sans 를 불러오는지는 콘솔 화면 실측으로 확인해야 합니다. 목업은 불러오지 않는 쪽(시스템 글꼴)으로 맞췄습니다

<img src="ui-v2-mockups-design/png/93-font-table-picker.png" alt="표 고르기 — 카탈로그 이름 본문 글꼴" style="width:100%;border:1px solid #EBEBEB;border-radius:8px">

### 틀 · 머리 · 왼쪽 메뉴

| 부분 | 규칙 |
|---|---|
| 상단 막대 | 높이 48px, 바탕과 같은 연한 회색 · 테두리 없음. 왼쪽: 사이드바 접기 · Databricks 겹층 로고 · "Agent Studio"(굵게) · 회색 "Beta" 배지 |
| 상단 막대 오른쪽 | 검색칸(흰 · 회색 테두리) · 설명 모드 · 역할 보기 · 알림(종) 하나 · 프로필 원(청록 이니셜). 작업함 · 공지 단추는 따로 두지 않음 (T82) |
| 알림 판 | 종을 누르면 오른쪽 위 작은 판(380px · 흰 · 8px · 높은 그림자). 탭 "확인할 일 · 알림 · 공지", 탭마다 최근 5건 · 처리 단추 없음 — 항목을 누르면 작업함 페이지의 그 항목으로. 판 아래 "작업함 전체 보기" 밑줄 링크 |
| 프로필 메뉴 | 이름 · 이메일 → 내 역할 · 역할 설명 → 설정 · 둘러보기 · 로그아웃 |
| 본문 판 | 회색 바깥(#F6F6F7) 위에 얹힌 흰 둥근 판 — 네 모서리 12px · 1px #E4E4E6 테두리 · 오른쪽 · 아래 8px 여백 · 아주 옅은 그림자 (T183A) |
| 왼쪽 메뉴 | 판 밖 회색 바탕. 맨 위 "+ 새 에이전트" 흰 단추(테두리) → 묶음 제목 없는 항목(홈 · 플레이그라운드 · 허브) |
| 메뉴 묶음 | 회색 작은 묶음 제목(12px) + 항목. 항목 = 16px 회색 선 아이콘 + 진한 글자 14px, 높이 30px |
| 선택 항목 | 흰 알약(6px) + 옅은 그림자 + 굵은 글자, **아이콘만 Databricks 빨강**(#FF3621). 마우스 올림 = 옅은 회색(검정 5%) (T183A) |

### 강조 영역 (T183A, 2026-12-14)

큰 면적은 회색 · 흰색만 쓰고, 색은 **아이콘 · 칩 아이콘 · 안내 띠 · 선택 상태**에만 씁니다. 화면이 "너무 하얗지" 않도록 회색 바깥과 흰 판을 나누되 튀지 않게 둡니다.
- 사용자 원문: "지금 전체 콘솔이 너무 하얀데, … 너무 튀게는 말고, 강조 영역만 살짝"
- 토큰 위치: 목업 `design.css` "T183A" 절 `:root` (앱 반영 때 `shared/theme/tokens.css` 로 옮김)

| 부분 | 규칙 | 토큰 · 값 |
|---|---|---|
| 바탕 · 본문 판 | 머리글 줄 · 왼쪽 메뉴 = 옅은 회색, 본문 = 흰 둥근 판 | `--c-shell-bg` #F6F6F7 · `--c-panel-line` #E4E4E6 · 12px · 여백 8px |
| 선택 메뉴 | 흰 알약 + 옅은 그림자, 아이콘만 빨강 | `--c-nav-on-ico` #FF3621 · `--c-nav-hover` 검정 5% |
| 필터 칩 | 알약 테두리(#D9D9DB), 선택 = 회색 채움(#F0F0F1) + 진한 테두리 + 굵게 | `--chip-*` |
| 칩 아이콘 | 의미 있는 칩에만 14px 아이콘: 즐겨찾기 · 별점 = 별 노랑, 인증 · 공식 = 체크 파랑, 인기 · 많이 쓰는 = 불꽃 주황, 최근 = 시계 회색. 나머지 칩은 글자만 | `--c-ico-fav` #F5B800 · `--c-ico-cert` #2272B4 · `--c-ico-hot` #E8590C |
| 안내 띠 · 중요 | 주의(warn): 살구 바탕 + 주황 1px 테두리 + 왼쪽 경고 아이콘, 글자는 진한 검정 | `--c-banner-bg` #FFF7F0 · `--c-banner-line` #F5C29E · `--c-banner-ico` #D9531E |
| 안내 띠 · 보통 | 안내(info): 옅은 회색 판 + 1px 선 + 왼쪽 파랑 정보 아이콘 | `--c-banner-quiet-bg` #F7F7F8 · 아이콘 #2272B4 |
| 카드 | 위쪽 옅은 회색 머리(이름 · 이니셜 자리, 낮게) + 흰 본문 · 1px · 8px. 허브 · 스킬 · 템플릿 카드 | `--c-card-head` #F7F7F8 |

- 대비: 글자는 모두 4.5:1 이상(회색 머리 위 설명 #6F6F6F = 4.69:1), 아이콘 3:1 이상(빨강 3.6 · 주황 3.8). 별 노랑은 글자 옆 장식이라 대비 기준 밖
- 커넥터 카드 로고: 상표 로고 SVG 가 없으므로 지금처럼 숨김(5장). 생기면 카드 머리에 작은 색 로고 하나만
- 다크 모드: 목업은 콘솔 토큰이 다크 값을 덮어 지원하지 않음(토글 없음). 강조 토큰도 다크 값을 두지 않음

<img src="ui-v2-mockups-design/png/227-console-style-after-06-hub.png" alt="강조 영역 적용 — 허브" style="width:100%;border:1px solid #EBEBEB;border-radius:8px">

### 토큰 (목업 `design.css` "콘솔형 테마" 절 `:root`)

| 토큰 | 값 | 쓰임 |
|---|---|---|
| `--font-sans` | 콘솔 시스템 글꼴 묶음 + 한글 Apple SD Gothic Neo · 맑은 고딕 · Noto Sans KR | 모든 글자 (아래 "글꼴") |
| `--font-mono` | ui-monospace · SFMono-Regular · Menlo · Consolas | 코드 · SQL · JSON 편집에만 |
| `--fs-base` · `--fs-xs` | 13px · 12px | 본문 · 보조 (메뉴만 14px) |
| `--fs-lg` · `--fs-xl` · `--fs-2xl` | 15 · 18 · 22px | 절 제목 · 모달 제목 · 쪽 제목 |
| `--lh-sm` · `--lh-base` · `--lh-lg` · `--lh-xl` | 16 · 20 · 24 · 28px | 보조 · 본문 · 모달 제목 · 쪽 제목 줄 높이 |
| `--fw-regular` · `--fw-semibold` | 400 · 600 | 굵기는 두 단계만 (medium · bold 도 400 · 600 으로 맞춤) |
| `--radius-sm` · `--radius` · `--console-panel-radius` | 4 · 8 · 12px | 단추 · 입력 / 카드 · 모달 / 본문 판 |
| `--c-bg` · `--c-surface` | #F7F7F7 · #FFFFFF | 바탕 · 판 |
| `--c-line` · `--c-line-strong` | #EBEBEB · #CBCBCB | 카드 · 표 선 / 단추 · 입력 테두리 |
| `--c-text` · `--c-text-2` · `--c-muted` | #161616 · #424242 · #6F6F6F | 본문 · 보조 · 설명 |
| `--c-action` · `--c-action-hover` | #161616 · #424242 | 주 단추(검정) |
| `--c-selected-bg` | rgba(82,82,82,.08) | 선택된 메뉴 · 칩 · 행 |
| `--c-primary` | #2272B4 | 켜기 · 체크 · 포커스 테두리 · 정보 안내 |
| `--c-env-bg` · `--c-env-ink` | #FDE2E8 · #9E102C | "Beta" 같은 환경 배지 (옅은 빨강) |
| `--c-ok-*` · `--c-warn-*` · `--c-err-*` | 초록 #277C43 · 주황 #BE501E · 빨강 #C82D4C | 상태 배지에만 (옅은 바탕 + 진한 글자) |
| `--shadow-lg` | 콘솔 높은 그림자 | 떠 있는 메뉴 · 서랍 · 모달만. 카드는 그림자 없음 |

### 부품

| 부품 | 규칙 |
|---|---|
| 쪽 머리 | 왼쪽 굵은 제목(22px) + 필요하면 옆 분할 탭, 오른쪽 보조 단추(테두리) · 주 단추(검정) |
| 검색칸 | 높이 40px · 8px 둥글게 · 얇은 테두리, 오른쪽 안에 회색 "검색" 단추 |
| 필터 줄 | 검색칸 아래 한 줄. 테두리 칩(선택 = 회색 채움) + 오른쪽 "필터 ▾" 드롭다운 단추 |
| 절 | 굵은 제목 · 회색 설명 · 오른쪽 "모두 보기" 밑줄 링크 |
| 카드 | 흰 · 1px #EBEBEB · 8px, 왼쪽 위 이니셜 상자 + 굵은 이름 · 회색 보조줄 · 설명 2줄 · 아래 회색 숫자 |
| 표 | 머리 줄 회색 작은 글자 · 행 구분선 #EBEBEB · 이름 칸 굵게, 마우스를 올리면 밑줄 |
| 배지 | 높이 20px · 알약(999px) · 점 없이 옅은 바탕 + 진한 글자. 태그 = 회색 알약, 상태 = 옅은 초록 · 빨강 알약. 상태가 아닌 분류는 회색 글자만 |
| 알림 숫자 배지 | 작은 알약: 높이 16px · 글자 10px 굵게 · 좌우 여백 5px. 진한 빨강(#C82D4C, `--c-badge-alert`) 하나 + 흰 2px 테두리. 아이콘 오른쪽 위에 걸치고 아이콘을 가리지 않음. 10 이상은 "9+". 종 배지 숫자 = 확인할 일 수 |
| 점 배지 | 숫자가 필요 없을 때(새 공지 등) 6px 빨강 점. 숫자 배지와 같은 색 |
| 개수 배지 | 사이드바 · 탭 · 표의 개수: 알림 배지와 같은 알약 모양(16px · 11px 600 · 여백 5px), 회색 바탕 + 진한 회색 글자. 빨강 · 주황 개수 배지는 쓰지 않음 |
| 머리 아이콘 단추 | 32px 정사각 · 6px 둥글게 · 바탕 없음, 마우스 오버 연한 회색(검정 6%) · 열림 8%. 아이콘 18px, 콘솔 아이콘(`@databricks/design-system`, 채움 도형) 그대로 — 선 굵기를 덧대지 않음 |
| 단추 | 높이 32px(작은 것 28px) · 6px. 보조 = 흰 + #CBCBCB 테두리, 주 = 거의 검정(#1B1B1B), 비활성 = 회색 흐림 |
| 분할 단추 | 회색 바닥 위, 선택 쪽 흰 바탕 + 테두리 (보기 전환 · 방식 고르기 · 역할 보기) |
| 입력 | 라벨은 위 12px 굵게. 입력칸 32px · 4px · #CBCBCB 테두리, 포커스 = 파랑 테두리 + 링 |
| 콤보박스 | 연한 회색 채움 + 오른쪽 아래 화살표(찾기형은 왼쪽 돋보기). 비활성은 더 흐리게 + 이유 글("카탈로그 먼저 고르기") |
| 탭 | 글자 13px, 선택 = 진한 글자 + 3px 검정 밑줄 |
| 모달 | 회색 반투명 덮개 · 흰 판 8px · 약한 그림자. 제목 18px 굵게 + 오른쪽 위 X, 아래 회색 설명 1줄 |
| 모달 아래 | 오른쪽 정렬: 보조(흰 · 테두리) + 주(검정). 주 단추 비활성이면 회색 흐림 |
| 목록 상자 | 얇은 테두리 · 머리 줄(제목 왼쪽 · 개수 오른쪽) · 비면 가운데 회색 안내 글 |
| 연결 상태 | 작은 점 + "연결됨 / 연결 중" 회색 글 |
| 서랍 · 메뉴 | 흰 판 · 8px · 높은 그림자 |
| 툴팁 · 토스트 | 검정(#11171C) 바탕 · 흰 글자 · 4px |
| 코드 · 경로 상자 | 밝은 회색(#F7F7F7) 바탕 · 1px #EBEBEB · 진한 고정폭 12px. 어두운 코드 상자는 쓰지 않음 |
| 글꼴 | 이름 · 본문은 일반 글꼴 13~14px. 고정폭은 코드 · 경로 · 식별자에만 12px |
| 목록 필터 | 칩 묶음 대신 콘솔식 필터 단추 한 줄(예: 상태 · 과제 · 소유자 · 하는 일). 값을 고르면 회색 채움 |

### 문구 규칙 (T65)

사용자 원문: "'표 · 볼륨 · Genie 에이전트 · 대시보드 · 함수 · 모델 · Pages · 노트북 · 잡 — 내가 볼 수 있는 것' 이런 불필요 문구는 삭제해주면 좋을거 같아. UI가 복잡해보여."

| 규칙 | 내용 |
|---|---|
| 안내 나열 금지 | 종류를 늘어놓는 안내 줄("표 · 볼륨 · … 을 찾습니다")은 쓰지 않음. 필터 · 탭 이름이 그 역할을 함 |
| 부제 한 줄 이하 | 쪽 제목 아래 부제는 원칙적으로 없음. 꼭 필요하면 한 줄. 설명은 설명 모드 툴팁(help.js)으로 |
| 내부 동작 설명 금지 | "펼칠 때 불러옴" · "앱에는 남지 않습니다" · "~이 자동으로 준비됩니다" 같은 동작 설명은 화면에 두지 않음 |
| 상태 배지는 설명 모드 | 구현됨 · 일부 · 목업만 배지(`.impl`)는 설명 모드를 켰을 때만 보임 |
| 중복 금지 | 같은 뜻을 두 번 쓰지 않음(절 제목 = 카드 제목, 카드마다 같은 머리말, 아이콘 + 같은 뜻 열) |
| 분류 필터 금지 | 사용자가 거르지 않는 분류(만든 방식: 노코드 · 스킬 기반 · 코드)는 필터 · 열로 두지 않고 상세 머리 한 줄에만 |

### 고급 설정 = 화면 / 코드 편집 (T127, 2026-12-12)

규칙 · 조건이 많은 설정은 화면에 자주 쓰는 칸만 두고, 나머지는 같은 값을 YAML · JSON 으로 고치는 "코드" 보기에서 다룹니다.
- 사용자 원문: "조건이 좀더 다양하고 유연해야 되지 않을까?" → "너무 UI에서 다 처리하려고 하지 않아도 돼.. 특정 규칙을 json, yaml 등으로 수정할수 있어도 됨."
- 적용 화면: 커넥터 조건 붙여 승인 · 하네스 프로필 규칙 · 가드레일 세트 · 승인 규칙 · 정책 등급 · 메뉴 · 알림 규칙

| 부품 | 모양 | 동작 |
|---|---|---|
| 화면 / 코드 탭 | 설정 머리 오른쪽 밑줄 탭 2개, "코드" 옆에 "나머지 N개" 회색 글 | 두 보기는 같은 값. 코드에 오류가 있으면 화면으로 바꾸지 않음 |
| 코드 편집기 | 줄 번호 · 고정폭 글꼴 · YAML(기본) / JSON 전환 · 파일 경로 · "형식 · 스키마 통과" / "오류 N건" | 형식 오류 · 스키마 오류는 줄 번호를 빨갛게, 아래 오류 상자의 "N행"을 누르면 그 줄로 이동 |
| 도구 단추 | AI 로 채우기 · 스키마 안내 · 예시 조각 넣기 · 이전 버전과 차이 · 복사 | AI 로 채우기 = 말로 쓴 조건 → 키(AI 표시 규칙 그대로) · 차이 = 줄 단위 +/- |
| 조건 묶음 | 찾기 칸 + 목록(드롭다운 아님) · 불러오기 · 지우기 · 지금 조건을 묶음으로 저장 | 불러오면 같은 키를 덮어씀, 승인 표에 "묶음으로 승인" 기록 |
| 승인 뒤 변경 | 승인 행에 "조건 바꾸기 · 이력 N" | 바꾼 이유 필수 → 새 버전 · 감사 · 요청자 알림, 이력 창에서 버전 사이 차이 |

| 규칙 | 내용 |
|---|---|
| 화면에 둘 것 | 자주 바꾸는 4~5칸만 (커넥터: 조회만 · 허용 기간 · 행 필터 · 호출 한도 · 자격 증명 방식) |
| 코드에만 둘 것 | 나머지 전부 — 화면 끝에 "코드에서 고치는 조건 N개" 한 줄 + "코드에서 고치기" 단추 |
| 저장 | 코드 보기도 각 화면의 원래 저장 흐름(초안 띠 → 변경 확인 → 게시)을 씀. 변경 확인 창에 "코드에서만 고친 키" 차이를 함께 보임 |
| 오류 | 오류가 있으면 변경 확인 · 승인 단추를 막고 이유를 적음 |
| 뒤 기능 | "자세히"에만: UC 볼륨 YAML 버전 파일(native 없음 — 앱 최소), 강제 = UC 권한 · 행 필터 · 열 마스크 · 하네스 미들웨어 · Unity AI Gateway |

### AI 표시 규칙 (T128, 2026-12-12)

입력 · 고르기 · 운영 화면 곳곳에서 모델이 초안 · 추천 · 이유를 내 줍니다. Genie 처럼 차분하게, 사람이 받기 전에는 아무것도 바뀌지 않습니다.
- 사용자 원문: "UI 중간 중간 Genie 처럼 모델 추천으로 동작하는 기능도 있어도 됨."
- 근거: 마땅한 native 가 없어 앱 최소 구현 허용 범위(native 원칙 보완). 모델 호출은 Unity AI Gateway

| 부품 | 모양 | 동작 |
|---|---|---|
| AI 로 채우기 | 입력칸 라벨 줄 오른쪽 작은 테두리 단추(24px · 아이콘 없음) | 누르면 "생각 중" → 칸에 초안 + "AI 초안" 배지 + 이유 한 줄 · 받기 · 고치기 · 되돌리기 |
| 추천 칩 줄 | 회색 바탕 상자, 칩마다 "추천: …" + 이유 한 줄 · 넣기 · 숨기기 | 넣기 = 초안에만 들어감 · 되돌리기 가능. 규칙 · 승인 조건은 YAML 초안을 칩 안에 보임 |
| 이유 찾기 카드 | 제목 + 오른쪽 단추("이유 찾기" 등) | 요약 1~2문장 + 근거 줄(근거 링크) + 다음 동작 단추. 판단은 사람이 함 |
| 도우미 창 | 머리 오른쪽 "도우미" 글자 단추 → 오른쪽 380px 흰 판 | "보고 있는 것: 에이전트 › 탭" 맥락 줄 · 예시 질문 3개 · 답마다 근거 링크 + 화면 이동 단추 · 대화 / 기록 |
| 설명으로 만들기 | 새 에이전트 "무엇을 만드나요?" 주 단추 | 템플릿을 고르고 구성 화면 절을 채워 엶 — 머리 "설명으로 채웠습니다" · 모두 받기 · 모두 되돌리기, 절마다 AI 초안 · 이유 · 되돌리기 |

| 규칙 | 내용 |
|---|---|
| 표시 | AI 가 채운 칸 · 절 · 요약은 옅은 파랑 "AI 초안 · AI 추천 · AI 요약" 배지 + 왼쪽 2px 파랑 선. 반짝이 · 마법봉 아이콘은 쓰지 않음 |
| 저장 | 받기 전에는 저장되지 않음 — 초안 줄에 한 번만 적음. 저장은 각 화면의 원래 저장 단추 |
| 되돌리기 | 모든 AI 초안 · 넣기에 되돌리기. 되돌리면 AI 이전 값으로 |
| 이유 | 초안 · 추천마다 이유 한 줄(무엇을 보고 만들었나). 숫자는 근거 링크로 |
| 자세히 | 뒤 기능은 "자세히" 접이식에만: Unity AI Gateway 모델 호출 · 과제 비용으로 집계 · 가드레일 적용 |
| 끄기 | 관리 › 기본값 · 기억 › AI 도우미 "AI 도우미 켜기 · 쓰는 모델". 끄면 단추 · 추천 · 창이 모두 숨음 |

넣은 자리 (16곳): 새 에이전트 소개 · 지침 · 이름 / 구성 화면 소개 · 지침 / 도구 설명 / UC 함수 설명 / 데이터 질문 지침 · 표 · 열 설명 / 시험 질문 추천 / 문제 원인 요약 / 지침 고칠 점 제안 / 붙일 스킬 · 데이터 · 도구 추천 / 템플릿 추천(무엇을 만드나요? · 템플릿 고르기) / 하네스 규칙 추천 / 커넥터 승인 조건 추천 / 플레이그라운드 모델 추천 / 비용 급증 이유 / 품질 하락 이유 / 감사 이상 사용

<img src="ui-v2-mockups-design/png/100-ai-03-build-filled.png" alt="설명으로 만들기 — 채워진 구성 화면" style="width:100%;border:1px solid #EBEBEB;border-radius:8px">
<img src="ui-v2-mockups-design/png/100-ai-08-panel-answer.png" alt="도우미 창 — 맥락 · 답 · 근거" style="width:100%;border:1px solid #EBEBEB;border-radius:8px">

### 모든 목록 CRUD 기본 (T126, 2026-12-12)

사용자 원문: "모델 서비스 생성은 어디서? CRUD 기본은 다 제공되어야 함." · "UC함수가 많아지면? 이 UI가 적합할가?"

| 규칙 | 내용 |
|---|---|
| 목록마다 6가지 | 새로 만들기(쪽 머리 주 단추) · 상세(행 누르기) · 편집 · 복제 · 보관 / 되살리기 · 삭제(행 메뉴 ⋮) |
| 없는 것은 이유를 적음 | 원본이 Databricks · 계정에 있어 앱이 만들지 않는 것(사용자 = SSO · SCIM, Databricks 제공 모델)은 단추를 숨기지 않고 꺼 두고 이유를 툴팁으로 |
| 삭제 = 영향 확인 창 | 쓰는 곳(에이전트 · 과제 · 서비스) 목록 → 있으면 "n곳이 멈추는 것을 확인" 체크 → 이름 그대로 넣기 → 빨강 "삭제". 쓰는 곳이 없으면 "대신 보관" 단추 |
| 많아지는 대상은 고르기 창 | 수십 개를 넘을 수 있는 대상(UC 함수 · 표 · 모델 등)은 드롭다운 금지 — 아래 "많아지는 대상은 드롭다운 금지" 절(Databricks 리소스는 리소스 찾기) |

| 구분 | 보관 | 삭제 |
|---|---|---|
| 뜻 | 목록 "보관됨"으로 옮기고 새로 고를 수 없음 | 앱 기록과 뒤 Databricks 자원을 지움 |
| 조건 | 쓰는 곳 0개일 때만 | 쓰는 곳이 있어도 확인 창을 거치면 가능 |
| 되돌리기 | "되살리기" 로 그대로 복원 | 되살릴 수 없음 · 감사 기록만 남음 |
| 권장 | 먼저 보관 | 보관된 것을 정리할 때 |

### 많아지는 대상은 드롭다운 금지 · 공용 고르기 (T52, 2026-12-12)

사용자 원문: "에이전트 많아지면 이렇게 드랍다운으로 선택 못할텐데." · "스킬이 많아지면 저렇게 선택하는 것도 한계가 있지 않을까?"

드롭다운(`select`)은 선택지가 정해져 있고 10개 안팎일 때만 씁니다. 수십 개를 넘을 수 있는 대상은 아래 공용 고르기를 씁니다.

| 대상 | 쓰는 부품 | 모양 |
|---|---|---|
| 에이전트 · 맡길 에이전트 · 과제 · 스킬 · 모델 · 연결 · UC 연결 · 템플릿 · 하네스 프로필 · 가드레일 세트 · 채널 | 고른 값 칸 → 고르기 창 | 검색 + 탭(최근 · 즐겨찾기 · 내 것 · 외부) + 필터(과제 · 도메인 · 상태 · 소유자 · 공식) + 한 줄 메타 목록 + 하나/여러 개(오른쪽 바구니) |
| 사람 · 그룹 | 사람 고르기 | 입력칸에 치면 아래 목록. 목록은 입력칸보다 넓게(최소 440px), 이름 · 메일 1줄 · 팀 · 역할 2줄, 맞는 수 표시 |
| 표 · 뷰 · 볼륨 · 함수 · 색인 · Genie 등 Databricks 리소스 | 리소스 찾기(T50) | 트리 · 검색 · 필터 · 여러 개. 카탈로그 ▸ 스키마 ▸ 볼륨 단계 고르기는 찾아 고르는 칸 |
| 정렬 · 단위 · 기간 · 주기 · 위험도 · 상태 같은 고정 선택지 | 드롭다운 유지 | — |

| 규칙 | 내용 |
|---|---|
| 고른 값 칸 | 고른 이름 + 한 줄 메타 + 오른쪽 "바꾸기"(비었으면 "고르기"). 누르면 고르기 창 |
| 단추 이름 | 값 칸 = 고르기 · 목록에 넣기 = 추가 · 에이전트에 연결 = 붙이기(용어표 D6) |
| 많을 때 | 검색 · 필터는 서버에서, 50개씩 불러오기. 최근 · 즐겨찾기는 사용자별 저장 |
| 맡길 에이전트 | 탭 사내 · 내 에이전트 · 외부, 고른 것은 "언제 맡기나"가 빈 채 들어감. 대표 지침에서 `/` 를 치면 이름을 넣음(@이름) |
| 필터 칸 | 목록 위 필터의 "소유자 · 사용자" 같은 칸은 1차는 드롭다운을 그대로 두고, 값이 수십 개를 넘으면 사람 고르기로 바꿉니다 |

### 로고 · 아이콘 세트 (Databricks 것으로 교체)

- 사용자 원문: "아이콘도 데이터브릭스 아이콘으로 대체."
- 로고: Agent Studio 자체 "A" 마크 대신 **Databricks 겹층 마크(빨강) + 앱 이름 글자**를 씁니다
  - 셸은 고객 작업 공간 안의 Databricks App 이라 Databricks 로고를 써도 됩니다
  - 목업 파일: `brand/databricks-mark.svg`. 사내 덱 템플릿(`99-marp-template/assets`)의 사본입니다
  - 공식 원본: Databricks 브랜드 자료실(공개 databricks.com 브랜드 가이드라인)의 로고 SVG. 앱 반영 전 이 원본 파일로 바꿉니다
  - 1장의 "A" 마크 · `logo-*.svg` 는 쓰지 않습니다 (앱 테마 brand/ 정리는 구현 티켓에서)
- 아이콘: lucide 대신 **Databricks 콘솔 아이콘**(`@databricks/design-system` 2.0.19 `dist/assets/icons`, ISC)을 씁니다
  - 16 격자 채움 도형, 단색(currentColor), 표시 크기 16px. 목업은 24 격자로 늘려 기존 이름(112개)을 그대로 씁니다
  - 이름 대응 예: 홈 Home · 허브 Storefront · 에이전트 Robot · 스킬 Sparkle · 데이터 Data · 연결 Link · 과제 Briefcase · 알림 Notification · 공지 Megaphone
  - 3장 lucide 대응표는 이전 세트 기록입니다. 지금 대응은 목업 `icons.js` 의 `AS_ICON_SRC` 가 기준입니다
- 아이콘을 쓰는 곳: 왼쪽 메뉴 항목 · 상단 막대 도구 · 아이콘만 있는 단추(X · 더보기)뿐입니다. 본문 아이콘은 0-1 규칙 그대로
  - 리소스 종류 아이콘(데이터 찾기 화면 RIc)도 같은 세트 · 같은 회색 · 13px 로 그려집니다

> 코드 상세 — 아이콘 재생성: `python3 docs/ui-v2-mockups-design/_build/gen_icons.py <패키지>/dist/assets/icons icons.js`
> 앱 반영 때는 `@databricks/design-system` 의 아이콘 부품을 직접 가져오거나(antd 4 등이 함께 설치됨), 같은 SVG 를 앱 `icons.tsx` 로 옮깁니다
- 아래 0~8장과 다를 때는 이 절이 우선입니다
  - 0-2 · 2-1 "블루 주 버튼 · 선택 메뉴 블루" → 주 단추 검정 · 선택 회색
  - 7-5 "네이비 헤더" → 밝은 상단 막대
  - 2-5 관리 콘솔 모드의 어두운 머리 → 밝은 머리 + "관리 콘솔" 배지로 구분

> 코드 상세
> - 목업: `docs/ui-v2-mockups-design/design.css` 끝 "콘솔형 테마 (T54)" 절 · `design.js` `consoleShell()` · `profileMenu()`
> - `design.js` 가 붙이는 것: 접기 단추 · 밝은 로고 · Beta 배지 · 메뉴 아이콘 · 프로필 메뉴 · 모달 X (원본 구조 · 문구는 그대로)
> - 캡처: `png/64-console-{home,hub,agent,playground,data}-{before,after}.png` · `64-console-modal-after.png` · `64-console-profile-after.png`

### 앱 구현 때 디자인 패키지

| 패키지 | 라이선스 · React | 판단 |
|---|---|---|
| `@databricks/appkit-ui` 0.111 | Apache-2.0 · React 18/19 · Radix + Tailwind + lucide | 쓸 수 있음. 셸의 shadcn 스택과 같은 계열이라 부품 교체 비용이 낮음 |
| `@databricks/design-system` 2.0.19 (Du Bois / dbui) | ISC · React 제한 없음 | 쓸 수는 있으나 antd 4 · Emotion · moment 를 함께 들여와 shadcn 과 겹침. 토큰 값만 가져옴 |

- 권고: 셸은 지금 스택(shadcn)을 유지하고, 위 토큰을 앱 테마 파일로 옮겨 콘솔 모양을 맞춥니다. Databricks Apps 부품이 필요한 곳은 AppKit UI 를 씁니다

## 0. 디자인 원칙

### 0-1. 아이콘은 꼭 필요할 때만 (1순위)

아이콘은 글자를 대신하거나 상태를 빠르게 알릴 때만 도움이 됩니다.
제목 · 행 · 카드마다 아이콘을 붙이면 눈이 쉴 곳이 없어지고, 화면이 "자동으로 만든 페이지"처럼 보입니다.

| 쓰는 곳 | 쓰지 않는 곳 |
|---|---|
| 왼쪽 메뉴 항목 | 섹션 · 카드 · 패널 제목 |
| 헤더 도구 (검색 · 작업함 · 알림) | 표 · 목록 행 앞 |
| 아이콘만 있는 버튼 (닫기 · 더 보기 · 보내기 · 위로 옮기기) | 묶음 · 템플릿 · 종류 고르기 카드 |
| 상태 표시가 뜻을 더할 때 (점검 목록의 성공 · 주의 · 실패) | 글자가 있는 버튼 옆 (주 동작 1개는 허용) |
| 펼치기 · 접기 화살표, 빈 화면의 그림 1개 | 설명 문장 · 출처 칩 · 단계 칩 안 |

- 화면당 아이콘 수: 메뉴 · 헤더를 빼고 **5개 이하**를 권고합니다
- 아바타: 목록 행에는 두지 않고 이름 · 배지로 구분합니다
  - 정체성이 필요한 곳(허브 카드 · 에이전트 상세 머리 · 대화)에만 중립 이니셜 타일을 둡니다
- 반복 동작 버튼(행마다 "추가" · "열기")은 강조색을 쓰지 않습니다 — 보조 버튼이나 글자 버튼으로 둡니다

### 0-2. 색 · 동작 · 글자

- 중립색이 화면의 약 90% 입니다. 바탕은 차가운 슬레이트(#F5F7F8)와 흰색입니다 (베이지는 쓰지 않음)
- 블루는 누를 수 있는 것에만 씁니다 — 주 버튼 · 링크 · 선택된 메뉴 · 포커스
- 엠버(Databricks 계열 붉은색)는 로고의 점 하나에만 씁니다. 버튼 · 배지 · 선택 상태에는 쓰지 않습니다
- 상태는 색만으로 구분하지 않습니다. 배지는 "점 + 글자"로 쓰고, 글자만 읽어도 뜻이 통하게 합니다
- 글자 굵기는 3단계(400 · 600 · 700)만 씁니다. 800 같은 아주 굵은 글자는 쓰지 않습니다

## 1. CI (브랜드 아이덴티티)

### 1-1. 마크의 뜻

Agent Studio 마크는 **"열린 A" 와 꼭대기의 점**입니다.
점은 에이전트, 두 다리는 지식 · 도구로 이어지는 연결, 가로대는 모두가 함께 쓰는 플랫폼을 뜻합니다.

<div style="border:1px solid #DDE3E7;border-radius:12px;background:#FAFBFC;padding:24px 26px;margin:18px 0">
  <div style="display:grid;grid-template-columns:auto 1fr 1fr 1fr;gap:22px;align-items:center">
    <img src="ui-v2-mockups-design/brand/mark.svg" width="84" alt="마크">
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:14px 16px"><div style="font-size:12px;color:#536570;margin-bottom:4px">점</div><div style="font-size:14px;font-weight:600;color:#1B3139">에이전트</div><div style="font-size:12.5px;color:#3E505A;margin-top:4px">엠버 · 마크에서 유일한 강조색</div></div>
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:14px 16px"><div style="font-size:12px;color:#536570;margin-bottom:4px">두 다리</div><div style="font-size:14px;font-weight:600;color:#1B3139">지식 · 도구 연결</div><div style="font-size:12.5px;color:#3E505A;margin-top:4px">끝이 둥근 굵은 선</div></div>
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:14px 16px"><div style="font-size:12px;color:#536570;margin-bottom:4px">가로대</div><div style="font-size:14px;font-weight:600;color:#1B3139">공용 플랫폼</div><div style="font-size:12.5px;color:#3E505A;margin-top:4px">A 로 읽히게 하는 선</div></div>
  </div>
</div>

- 둥근 네모 타일(모서리 25%) 안에 그려, 앱 아이콘 · 파비콘 · 헤더에서 같은 모양으로 씁니다
- 16px 에서도 A 와 점이 보이도록 선 굵기를 32 격자 기준 3.4 로 잡았습니다
- Databricks 로고(겹친 마름모)와 겹치는 형태가 없습니다. 같은 계열이라는 느낌은 네이비 · 엠버 색으로만 줍니다

### 1-2. 조합과 파일

| 조합 | 밝은 바탕 | 어두운 바탕 | 쓰는 곳 |
|---|---|---|---|
| 마크 | `mark.svg` | `mark-dark.svg` | 좁은 사이드바 · 모바일 · 아바타 자리 |
| 가로 조합 | `logo-horizontal.svg` | `logo-horizontal-dark.svg` | 헤더 · 문서 머리 · 메일 |
| 세로 조합 | `logo-vertical.svg` | `logo-vertical-dark.svg` | 로그인 · 빈 시작 화면 · 표지 |
| 워드마크 | `wordmark.svg` | `wordmark-dark.svg` | 마크가 이미 옆에 있을 때 |
| 단색 마크 | `mark-mono.svg` (currentColor) | 같음 | 인쇄 · 한 가지 색만 쓸 수 있는 곳 |
| 파비콘 · 앱 아이콘 | `favicon.svg` · `app-icon.svg` (512) | — | 브라우저 탭 · 앱 목록 |

- 워드마크는 DM Sans 를 윤곽선으로 바꾼 그림입니다. "Agent" 700 · "Studio" 500, 두 단어의 색을 달리합니다
- 헤더는 `<BrandMark />` 하나만 씁니다. 밝은 바탕에 놓을 때는 `<BrandMark tone="light" />` 를 씁니다

> 코드 상세 — 파일 위치 `apps/shell/frontend/src/shared/theme/brand/`
> `BrandMark` 속성: `compact`(마크만) · `size`(마크 높이 px, 기본 26) · `tone`(`auto` · `light` · `dark`).
> 색은 `--c-brand-*` 토큰을 따릅니다. 앱 `index.html` 에 `<link rel="icon" href="/favicon.svg" type="image/svg+xml">` 를 넣습니다.

### 1-3. 색 · 여백 · 최소 크기 · 금지 예

| 항목 | 값 |
|---|---|
| 브랜드 네이비 | #1B3139 (타일 · 글자) |
| 브랜드 엠버 | #FF3621 (점 하나에만) |
| 워드마크 보조색 | 밝은 바탕 #5E717C · 어두운 바탕 #A9BAC2 |
| 여백 | 사방으로 마크 높이의 ½ 이상 비웁니다 |
| 최소 크기 | 마크 16px · 가로 조합 높이 20px |

- 금지: 돌리기 · 늘리기 · 그림자 · 테두리 추가
- 금지: 색 바꾸기 (엠버 타일 · 무지개색 등)
- 금지: 대비가 낮은 바탕 위에 놓기 (중간 회색 위 네이비 타일 등)
- 금지: Databricks 로고와 붙여 하나의 로고처럼 쓰기 — 함께 쓸 때는 마크 높이만큼 띄웁니다

## 2. 색

### 2-1. 세 가지 역할

색은 세 가지 역할로만 씁니다. 나머지는 모두 중립 슬레이트입니다.

<div style="border:1px solid #DDE3E7;border-radius:12px;background:#FAFBFC;padding:24px 26px;margin:18px 0">
  <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:14px">
    <div style="background:#1B3139;border-radius:10px;padding:16px 18px;color:#fff"><div style="font-family:'DM Mono',monospace;font-size:12px;color:#B3C2C9">#1B3139</div><div style="font-size:15px;font-weight:700;margin:4px 0">네이비 · 구조</div><div style="font-size:12.5px;color:#D5DFE3;line-height:1.55">헤더 · 제목 · 선택된 칩 · 내 말풍선 · 토스트</div></div>
    <div style="background:#2272B4;border-radius:10px;padding:16px 18px;color:#fff"><div style="font-family:'DM Mono',monospace;font-size:12px;color:#D6E6F4">#2272B4</div><div style="font-size:15px;font-weight:700;margin:4px 0">블루 · 동작</div><div style="font-size:12.5px;color:#E8F1F9;line-height:1.55">주 버튼(화면당 1개) · 링크 · 선택된 메뉴 · 포커스 · 토글 켜짐</div></div>
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:16px 18px"><div style="display:flex;gap:8px;align-items:center"><span style="width:12px;height:12px;border-radius:50%;background:#FF3621;display:inline-block"></span><span style="font-family:'DM Mono',monospace;font-size:12px;color:#536570">#FF3621</span></div><div style="font-size:15px;font-weight:700;color:#1B3139;margin:4px 0">엠버 · 브랜드 표식</div><div style="font-size:12.5px;color:#3E505A;line-height:1.55">로고의 점 하나. 버튼 · 배지 · 선택 상태에는 쓰지 않음</div></div>
  </div>
</div>

- 블루는 Databricks 제품 화면의 동작 색과 같은 계열이라, 워크스페이스와 오가도 낯설지 않습니다
- 이전 화면은 라바 주황을 버튼 · 배지 · 선택 상태 · 그래프에 함께 써서, 무엇이 중요한지 알기 어려웠습니다

### 2-2. 중립 · 동작 팔레트

| 이름 | 값 | 토큰 | 쓰임 |
|---|---|---|---|
| 네이비 800 | #1B3139 | `--c-heading` · `--c-dark` · `--c-header-bg` | 제목 · 헤더 · 어두운 부품 |
| 네이비 700 | #2B4651 | `--c-dark-2` | 사용자 동그라미 · 어두운 보조 |
| 본문 | #22313A | `--c-text` | 본문 글자 |
| 슬레이트 600 | #3E505A | `--c-text-2` | 보조 글자 · 메뉴 글자 |
| 슬레이트 500 | #536570 | `--c-muted` | 설명 · 표 머리 · 흐린 글자 |
| 슬레이트 450 | #627480 | `--c-faint` | 개수 · 캡션 (글자 대비 4.5 통과) |
| 슬레이트 400 | #8C9BA5 | `--c-decor` · `--c-disabled-text` | 장식선 · 비활성 (글자에 쓰지 않음) |
| 슬레이트 300 | #BCC7CE | `--c-line-strong` | 버튼 · 입력 테두리 |
| 슬레이트 200 | #DDE3E7 | `--c-line` | 카드 · 표 테두리 |
| 슬레이트 150 | #E9EDF0 | `--c-line-soft` | 표 행 구분선 |
| 슬레이트 100 | #EDF1F3 | `--c-bg-muted` · `--avatar-bg` | 흐린 바탕 · 이니셜 타일 |
| 슬레이트 50 | #F5F7F8 | `--c-bg` | 앱 바탕 |
| 흰색 | #FFFFFF | `--c-surface` | 카드 · 패널 · 사이드바 |
| 블루 600 | #2272B4 | `--c-primary` · `--c-link` | 주 버튼 · 링크 |
| 블루 700 | #1B5F98 | `--c-primary-hover` | 주 버튼 누름 |
| 블루 50 | #EAF2FA | `--c-primary-soft` · `--c-selected-bg` | 선택된 메뉴 · 행 · 단계 바탕 |
| 블루 800 | #164E7D | `--c-selected-ink` | 선택된 메뉴 글자 |

### 2-3. 의미 색과 상태 배지

| 뜻 | 글자 | 바탕 | 점 · 아이콘 | 토큰 |
|---|---|---|---|---|
| 성공 | #13704B | #E7F5EE | #1A7F56 | `--c-ok-ink` · `--c-ok-bg` · `--c-ok` |
| 주의 | #8A5100 | #FFF4E0 | #B86E00 | `--c-warn-ink` · `--c-warn-bg` · `--c-warn` |
| 위험 | #A11D24 | #FDEDEE | #C0262D | `--c-err-ink` · `--c-err-bg` · `--c-err` |
| 정보 | #1A5A8F | #EAF2FA | #2272B4 | `--c-info-ink` · `--c-info-bg` · `--c-info` |
| 중립 | #34474F | #EDF1F3 | #8C9BA5 | `--c-neutral-ink` · `--c-neutral-bg` |

| 상태 글자 | 배지 색 |
|---|---|
| 게시됨 · 사용 가능 · 사용 중 · 연결됨 | 성공 |
| 검토 중 · 인증 대기 · 준비 중 · 관리자 승인 · 접근 필요 | 주의 |
| 실패 · 반려 · 오류 | 위험 |
| 색인 중 · 인증됨 · 외부 A2A | 정보 |
| 초안 · 보관 · 꺼짐 | 중립 |
| 노코드 · 스킬 기반 · 코드 · 연결 방식(복제 적재 등) · 실행 엔진(대용량 문서 색인 등) | 중립 외곽선 — 상태가 아니라 분류 |

- 배지는 높이 20px · 모서리 4px · 글자 11px 600 이고, 상태 배지는 왼쪽에 6px 점을 둡니다
- 분류(방식 · 종류 · 연결 방식)는 색을 쓰지 않고 흰 바탕 + 회색 테두리로 둡니다
- 잠긴 설정은 자물쇠 아이콘 + `--c-muted` 이유 글로 둡니다. 주의색은 쓰지 않고, "승인 요청하기"만 `--c-link` 로 씁니다
- 잠긴 채 켜진 토글은 `--c-disabled-bg` 바탕에 켜짐 위치로 그립니다 (흐린 블루로 그리지 않음)

### 2-4. 대상 구분 색 · 그래프 색

대상 구분 색은 채도를 낮춘 5가지입니다. 아이콘 타일이 아니라 그래프 범례 · 필터 표시 · 사용량 막대에 씁니다.

| 대상 | 글자 · 선 | 바탕 | 토큰 |
|---|---|---|---|
| 에이전트 | #3D4F8F | #EDF0F8 | `--c-kind-agent` · `-bg` |
| 스킬 | #6E5294 | #F3EFF8 | `--c-kind-skill` · `-bg` |
| 데이터 · 지식 | #1F6B6D | #E7F3F3 | `--c-kind-knowledge` · `-bg` |
| 과제 | #7E5D22 | #F6F1E6 | `--c-kind-project` · `-bg` |
| 도구 | #4F626D | #EEF2F4 | `--c-kind-tool` · `-bg` |

- 그래프 계열 색은 순서대로 블루 #2272B4 · 청록 #23787A · 자주 #7C5A9E · 황토 #C08A2E · 슬레이트 #647782 · 적갈 #B8533F 입니다
- 한 가지 값만 보일 때(일별 호출 수 등)는 블루 하나만 씁니다. 크기 단계는 `--c-chart-seq-1~5` 블루 5단계입니다
- 격자선 `--c-chart-grid` · 축 글자 `--c-chart-axis`. 그래프에는 그라데이션 · 그림자 · 3D 를 쓰지 않습니다

### 2-5. 관리 콘솔 모드

관리 콘솔은 왼쪽 메뉴 전체가 관리용으로 바뀌는 별도 모드입니다.
지금 관리 화면에 있다는 것을 한눈에 알 수 있게 헤더 · 메뉴 톤만 인디고 계열로 바꿉니다.

| 요소 | 일반 모드 | 관리 모드 | 토큰 |
|---|---|---|---|
| 헤더 바탕 | 네이비 #1B3139 | 인디고 #262B4A | `--c-admin-header-bg` |
| 헤더 표시 | 없음 | 로고 옆 "관리 콘솔" 배지 (흰 글자 · 반투명 흰 바탕) | `--c-admin-badge-*` |
| 왼쪽 메뉴 바탕 | 흰색 | #FAFAFD | `--c-admin-sidebar-bg` |
| 선택된 메뉴 | 블루 50 · #164E7D | #ECEEF8 · #3A4590 | `--c-admin-selected-*` |
| 주 버튼 | 블루 | 블루 (바꾸지 않음) | `--c-primary` |

- 켜는 법: `<html data-mode="admin">`. 토큰이 헤더 · 선택 색을 알아서 바꿉니다
- 주 버튼 색은 모드와 관계없이 같아야 합니다. 버튼 뜻이 화면마다 달라지면 안 되기 때문입니다

### 2-6. 다크 모드

다크 모드는 토큰만 정의해 두었고, 1차 적용 범위에는 넣지 않습니다.
`<html data-theme="dark">` 로 켜면 바탕 #0E1A1F · 카드 #132228 · 주 버튼 #4C95D6 으로 바뀌고, 모든 글자는 대비 4.5 이상입니다.

### 2-7. 대비 확인 (WCAG 2.1)

글자는 4.5 : 1, 부품 테두리 · 아이콘 · 그래프는 3 : 1 이 기준입니다.

| 쓰임 | 글자 · 그림 | 바탕 | 대비 | 기준 | 결과 |
|---|---|---|---:|---|---|
| 본문 글자 | `--c-text` #22313A | `--c-surface` #FFFFFF | 13.39 | 글자 4.5 | AAA |
| 본문 글자 (앱 바탕) | `--c-text` #22313A | `--c-bg` #F5F7F8 | 12.46 | 글자 4.5 | AAA |
| 제목 | `--c-heading` #1B3139 | `--c-surface` #FFFFFF | 13.59 | 글자 4.5 | AAA |
| 보조 글자 | `--c-text-2` #3E505A | `--c-surface` #FFFFFF | 8.40 | 글자 4.5 | AAA |
| 흐린 글자 | `--c-muted` #536570 | `--c-surface` #FFFFFF | 6.06 | 글자 4.5 | AA |
| 흐린 글자 (앱 바탕) | `--c-muted` #536570 | `--c-bg` #F5F7F8 | 5.64 | 글자 4.5 | AA |
| 개수 · 캡션 | `--c-faint` #627480 | `--c-bg` #F5F7F8 | 4.51 | 글자 4.5 | AA |
| 주 버튼 글자 | `--c-on-primary` #FFFFFF | `--c-primary` #2272B4 | 5.08 | 글자 4.5 | AA |
| 주 버튼 (누름) | `--c-on-primary` #FFFFFF | `--c-primary-hover` #1B5F98 | 6.69 | 글자 4.5 | AA |
| 링크 | `--c-link` #2272B4 | `--c-surface` #FFFFFF | 5.08 | 글자 4.5 | AA |
| 선택된 메뉴 | `--c-selected-ink` #164E7D | `--c-selected-bg` #EAF2FA | 7.68 | 글자 4.5 | AAA |
| 헤더 글자 | `--c-header-text` #FFFFFF | `--c-header-bg` #1B3139 | 13.59 | 글자 4.5 | AAA |
| 헤더 흐린 글자 | `--c-header-dim` #B3C2C9 | `--c-header-bg` #1B3139 | 7.43 | 글자 4.5 | AAA |
| 성공 배지 | `--c-ok-ink` #13704B | `--c-ok-bg` #E7F5EE | 5.42 | 글자 4.5 | AA |
| 주의 배지 | `--c-warn-ink` #8A5100 | `--c-warn-bg` #FFF4E0 | 5.91 | 글자 4.5 | AA |
| 위험 배지 | `--c-err-ink` #A11D24 | `--c-err-bg` #FDEDEE | 6.82 | 글자 4.5 | AA |
| 정보 배지 | `--c-info-ink` #1A5A8F | `--c-info-bg` #EAF2FA | 6.40 | 글자 4.5 | AA |
| 중립 배지 | `--c-neutral-ink` #34474F | `--c-neutral-bg` #EDF1F3 | 8.55 | 글자 4.5 | AAA |
| 삭제 버튼 글자 | `--c-err-ink` #A11D24 | `--c-surface` #FFFFFF | 7.73 | 글자 4.5 | AAA |
| 이니셜 타일 | `--avatar-fg` #1B3139 | `--avatar-bg` #EDF1F3 | 11.96 | 글자 4.5 | AAA |
| 관리 모드 헤더 | #FFFFFF | `--c-admin-header-bg` #262B4A | 13.75 | 글자 4.5 | AAA |
| 관리 모드 선택 메뉴 | `--c-admin-selected-ink` #3A4590 | `--c-admin-selected-bg` #ECEEF8 | 7.46 | 글자 4.5 | AAA |
| 로고 점 (헤더 위) | `--c-brand-ember` #FF3621 | `--c-header-bg` #1B3139 | 3.76 | 그림 3.0 | 통과 |
| 체크박스 · 토글 테두리 | `--c-line-control` #8696A0 | `--c-surface` #FFFFFF | 3.05 | 부품 3.0 | 통과 |
| 성공 아이콘 | `--c-ok` #1A7F56 | `--c-surface` #FFFFFF | 4.98 | 부품 3.0 | 통과 |
| 주의 아이콘 | `--c-warn` #B86E00 | `--c-surface` #FFFFFF | 3.99 | 부품 3.0 | 통과 |
| 그래프 2 · 3 · 5 · 6 | #23787A · #7C5A9E · #647782 · #B8533F | #FFFFFF | 4.66~5.51 | 그림 3.0 | 통과 |
| 그래프 4 (황토) | `--c-chart-4` #C08A2E | `--c-surface` #FFFFFF | 3.04 | 그림 3.0 | 통과 |
| 장식 · 비활성 | `--c-decor` #8C9BA5 | `--c-surface` #FFFFFF | 2.86 | 예외 | 글자에 쓰지 않음 |

- 입력 칸 테두리(#BCC7CE)는 3 : 1 이 안 됩니다. 라벨 · 안내 글 · 포커스 링(블루 3px)으로 칸을 알아보게 합니다
- 비활성 글자는 WCAG 대비 기준의 예외입니다. 그래도 "왜 비활성인지"를 옆에 글로 적습니다

## 3. 아이콘

### 3-1. 한 계열 · 한 굵기

아이콘은 **lucide 한 계열**만 씁니다. 이모지 · 다른 아이콘 세트 · 손그림을 섞지 않습니다.

| 항목 | 규칙 |
|---|---|
| 세트 | lucide-react 0.468.0 (ISC 라이선스) |
| 격자 · 굵기 | 24 격자 · 선 1.75 · 14px 이하는 2 · 끝과 꺾임 둥글게 · 채움 없음 |
| 크기 | 메뉴 18 · 버튼 안 16 · 표 · 칩 안 14 · 빈 화면 24 |
| 색 | 글자색을 따름(`currentColor`). 메뉴 기본 `--c-muted`, 선택 `--c-selected-ink` |
| 정렬 | 글자 첫 줄 가운데에 맞춤 · 글자와 간격 8px (작은 크기 6px) |

- 화면은 아이콘을 직접 그리지 않고 `<Icon name="…" />` 하나만 씁니다. 이름을 바꿀 때는 대응표만 고칩니다
- 아이콘만 있는 버튼에는 `title` 과 `aria-label` 로 뜻을 적습니다

### 3-2. 이름 대응표 (자주 쓰는 50개)

| 묶음 | 뜻 | 이름 (`<Icon name>`) | lucide-react |
|---|---|---|---|
| 메뉴 | 홈 | `home` | House |
| 메뉴 | 허브 | `hub` | Store |
| 메뉴 | 관리 콘솔 | `admin` | UserCog |
| 메뉴 | 설정 | `settings` | Settings |
| 헤더 | 작업함 | `inbox` | Inbox |
| 헤더 | 알림 | `bell` | Bell |
| 헤더 · 입력 | 검색 | `search` | Search |
| 메뉴 · 대상 | 에이전트 | `agent` | Bot |
| 메뉴 · 대상 | 스킬 | `skill` | Puzzle |
| 메뉴 · 대상 | 데이터 · 지식 | `knowledge` | Database |
| 메뉴 · 대상 | 과제 | `project` | Briefcase |
| 대상 | 문서 | `doc` | FileText |
| 대상 | 표 | `table` | Table2 |
| 대상 | 업무 용어 | `term` | BookA |
| 대상 | 외부 원천 | `connector` | Cable |
| 부품 | 지침 | `instructions` | ScrollText |
| 부품 | 도구 | `tool` | Wrench |
| 부품 | 협업 에이전트 | `subagent` | Network |
| 부품 | 기억 | `memory` | Brain |
| 부품 | 안전 | `shield` | ShieldCheck |
| 부품 | 모델 | `model` | Cpu |
| 부품 | 품질 | `quality` | Gauge |
| 부품 | 게시 | `publish` | Rocket |
| 부품 | 고정 스킬 | `pin` | Pin |
| 부품 | 자동 찾기 | `auto-find` | ScanSearch |
| 부품 | 시험 | `test` | FlaskConical |
| 부품 | 실행 기록 | `trace` | ListTree |
| 동작 | 만들기 · 더하기 | `plus` | Plus |
| 동작 | 고치기 | `edit` | PenLine |
| 동작 | 복사 | `copy` | Copy |
| 동작 | 삭제 | `trash` | Trash |
| 동작 | AI 로 다듬기 | `wand` | WandSparkles |
| 동작 | 보내기 | `send` | SendHorizontal |
| 동작 | 새로 고침 · 새 대화 | `refresh` | RefreshCw |
| 동작 | 더 보기 | `more` | Ellipsis |
| 동작 | 닫기 | `close` | X |
| 동작 | 펼치기 · 다음 | `chevron-right` | ChevronRight |
| 동작 | 접기 · 열림 | `chevron-down` | ChevronDown |
| 동작 | 새 창으로 | `external` | ExternalLink |
| 동작 | 내려받기 | `download` | Download |
| 동작 | 올리기 | `upload` | Upload |
| 동작 | 거르기 | `filter` | ListFilter |
| 상태 | 성공 | `success` | CircleCheck |
| 상태 | 주의 | `alert` | TriangleAlert |
| 상태 | 실패 | `error` | CircleX |
| 상태 | 안내 | `info` | Info |
| 상태 | 대기 | `pending` | CircleDashed |
| 상태 | 진행 중 | `loading` | LoaderCircle |
| 상태 | 잠김 · 권한 필요 | `lock` | Lock |
| 상태 | 승인 필요 | `approval` | ClipboardCheck |

- 대응표에 있다고 화면에 다 쓰는 것은 아닙니다. 0-1 의 "쓰는 곳"에서만 씁니다
- 나머지 58개 이름은 부록 A 에 있습니다

## 4. 아바타 — 이니셜 타일

에이전트 · 스킬 · 과제마다 붙이던 이모지 그림은 없앴습니다.
목록에서는 이름과 배지로 충분히 구분되고, 그림이 많을수록 화면이 산만해지기 때문입니다.

| 항목 | 규칙 |
|---|---|
| 모양 | 둥근 네모 · 모서리는 크기의 ¼ · 1px 테두리 `--avatar-line` |
| 글자 | 이름의 첫 글자 1자 (영문 이름은 첫 글자 대문자) · 600 · 크기의 40% |
| 색 | 바탕 `--avatar-bg` #EDF1F3 · 글자 `--avatar-fg` #1B3139 — 대상마다 색을 바꾸지 않음 |
| 크기 | 상세 머리 48 · 허브 카드 40 · 대화 28 |
| 두는 곳 | 허브 카드 · 에이전트 상세 머리 · 대화의 에이전트 쪽 |
| 두지 않는 곳 | 표 · 목록 행 · 즐겨찾기 · 스킬 · 데이터 · 과제 상세 머리 |

> 코드 상세 — `EntityAvatar` 는 구현 담당 소유(`src/shared/kit/Icon.tsx`).
> 바꿀 점: 아이콘 대신 `initialOf(name)` 글자를 그리고, 바탕을 `var(--avatar-bg)` 로 고정합니다.
> `--avatar-1~8` · `--avatar-N-fg` 는 그래프 · 과제 색 구분용으로 남겨 둡니다(기본 아바타에는 쓰지 않음).

## 5. 외부 원천(커넥터) 표기

**권고: 로고 없이 원천 이름 + 분류 배지 글자만 씁니다.** 이모지 · 일반 플러그 아이콘 · 이니셜을 넣은 색 타일은 쓰지 않습니다.

<div style="border:1px solid #DDE3E7;border-radius:12px;background:#FAFBFC;padding:22px 24px;margin:18px 0">
  <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px">
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:12px 14px"><div style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:14px;color:#1B3139">Confluence</b><span style="font-size:11px;font-weight:600;color:#13704B;background:#E7F5EE;border-radius:4px;padding:2px 7px">● 연결됨</span></div><div style="font-size:12px;color:#536570;margin-top:2px">협업 문서</div><div style="margin-top:8px"><span style="font-size:11px;font-weight:600;color:#3E505A;background:#fff;border:1px solid #DDE3E7;border-radius:4px;padding:2px 7px">복제 적재</span></div><div style="font-size:12px;color:#3E505A;margin-top:8px">에이전트에서: 문서 검색</div></div>
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:12px 14px"><div style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:14px;color:#1B3139">Salesforce</b></div><div style="font-size:12px;color:#536570;margin-top:2px">업무 시스템</div><div style="margin-top:8px"><span style="font-size:11px;font-weight:600;color:#3E505A;background:#fff;border:1px solid #DDE3E7;border-radius:4px;padding:2px 7px">복제 적재</span></div><div style="font-size:12px;color:#3E505A;margin-top:8px">에이전트에서: 표 질문 (고객 · 영업 기회)</div></div>
    <div style="background:#fff;border:1px solid #DDE3E7;border-radius:10px;padding:12px 14px"><div style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:14px;color:#1B3139">Oracle</b><span style="font-size:11px;font-weight:600;color:#8A5100;background:#FFF4E0;border-radius:4px;padding:2px 7px">● 관리자 승인</span></div><div style="font-size:12px;color:#536570;margin-top:2px">데이터베이스</div><div style="margin-top:8px"><span style="font-size:11px;font-weight:600;color:#3E505A;background:#fff;border:1px solid #DDE3E7;border-radius:4px;padding:2px 7px">실시간 조회</span></div><div style="font-size:12px;color:#3E505A;margin-top:8px">에이전트에서: 표 질문</div></div>
  </div>
</div>

| 선택지 | 판단 | 이유 |
|---|---|---|
| (a) 원천 공식 로고 (원색 또는 단색) | 지금은 쓰지 않음 | 상표마다 사용 규칙 · 허락 절차가 다르고, 20개 이상을 한 모양으로 맞추기 어려움 |
| (b) 이름 + 분류 배지 글자 | **권고** | 이름이 가장 확실한 구분 수단. 법무 검토 없이 바로 쓰고, 원천이 늘어도 모양이 같음 |
| 이니셜 색 타일 · 플러그 아이콘 · 이모지 | 금지 | 뜻 없는 장식이라 "자동으로 만든 화면" 느낌을 줌 |

- 공개 아이콘 모음(simple-icons 등)은 그림 자체는 CC0 여도 상표권은 각 회사에 남습니다
  - 일부 회사(예: Microsoft 계열)는 요청으로 모음에서 빠져 있어, 20개 이상을 한 계열로 갖출 수 없습니다
- 나중에 로고를 넣는다면 법무 확인 후 회사 공식 브랜드 자료에서 받은 **단색 16px** 로만, 이름 왼쪽에 둡니다
- 갤러리 카드 · 상세 머리 모두 같은 규칙입니다. 분류(협업 문서 · 업무 시스템 · 데이터베이스 …)는 필터 칩으로 고릅니다

## 6. 글꼴 · 간격 · 형태

### 6-1. 글꼴

| 쓰임 | 글꼴 | 불러오기 |
|---|---|---|
| 본문 · 제목 · 숫자 | Pretendard Variable (숫자는 고정폭 숫자 `tabular-nums`) | jsDelivr `orioncactus/pretendard@v1.3.9` variable |
| 코드 · ID · 시간 | DM Mono 400 · 500 | Google Fonts |
| 로고 워드마크 | DM Sans 700 · 500 (윤곽선으로 그림에 담김) | 불러오지 않음 |

| 단계 | 크기 | 줄 간격 | 굵기 | 쓰임 | 토큰 |
|---|---|---|---|---|---|
| 화면 제목 | 22 | 1.35 | 700 | 페이지 제목 | `--fs-2xl` |
| 큰 수치 | 28 | 1.2 | 700 | KPI 숫자 | `--fs-3xl` |
| 소제목 | 18 | 1.35 | 600 | 모달 제목 | `--fs-xl` |
| 섹션 제목 | 15 | 1.4 | 600 | 섹션 · 카드 제목 | `--fs-lg` |
| 본문 | 14 | 1.55 | 400 | 본문 · 메뉴 | `--fs-base` |
| 버튼 · 표 | 13 | 1.5 | 600 / 400 | 버튼 글자 · 표 칸 | `--fs-md` |
| 보조 | 12.5 · 12 | 1.5 | 400 | 설명 · 캡션 | `--fs-sm` · `--fs-xs` |
| 배지 | 11 | 1 | 600 | 배지 · 개수 | `--fs-2xs` |

### 6-2. 간격 · 모서리 · 그림자 · 테두리

| 항목 | 값 | 토큰 |
|---|---|---|
| 간격 (4/8 체계) | 4 · 8 · 12 · 16 · 20 · 24 · 32 · 40 · 48 | `--sp-1` ~ `--sp-12` |
| 모서리 | 배지 4 · 버튼 · 입력 6 · 작은 카드 8 · 카드 · 패널 10 · 모달 12 · 칩 둥글게 | `--radius-sm` ~ `--radius-xl` · `--radius-pill` |
| 그림자 | 카드 거의 없음(1px) · 올렸을 때 4/14 · 모달 16/40 | `--shadow` · `--shadow-hover` · `--shadow-lg` |
| 테두리 | 카드 `--c-line` · 행 구분 `--c-line-soft` · 버튼 · 입력 `--c-line-strong` | — |
| 포커스 | 블루 3px 링 (투명도 28%) | `--focus-ring` |

- 카드는 테두리로 나누고 그림자는 거의 쓰지 않습니다. 마우스를 올렸을 때만 그림자를 조금 줍니다
- 화면 여백은 위 28 · 좌우 36, 카드 사이 14~16 입니다

### 6-3. 밀도

| 부품 | 높이 · 여백 | 비고 |
|---|---|---|
| 표 행 | 44~48 (위아래 12) | 이름 + 설명 2줄이면 56 |
| 표 머리 | 36 · 글자 12 · 500 · `--c-muted` | 바탕 `--c-surface-2` |
| 카드 안쪽 | 16~20 | 허브 카드 16 |
| 메뉴 항목 | 36 (위아래 8) | 아이콘 18 · 간격 10 |
| 버튼 | 34 · 작게 30 · 아주 작게 26 | 좌우 14 · 12 · 9 |

## 7. 부품 시각 명세

### 7-1. 버튼

| 종류 | 모양 | 쓰는 곳 |
|---|---|---|
| 주 버튼 | 블루 채움 · 흰 글자 · 600 | 화면당 1개 — 게시하기 · 초안 만들기 · 과제 등록 |
| 보조 버튼 | 흰 바탕 · `--c-line-strong` 테두리 · 네이비 글자 | 그 밖의 동작, 행마다 반복되는 동작 |
| 글자 버튼 | 테두리 없음 · `--c-text-2` 글자, 올리면 흐린 바탕 | 새 대화 · 취소 · 제외 |
| 위험 버튼 | 흰 바탕 · `--c-err-line` 테두리 · `--c-err-ink` 글자 | 삭제 · 보관. 확인 모달 안에서만 빨강 채움 |
| 아이콘 버튼 | 34 정사각 · 글자 버튼 모양 · `title` 필수 | 닫기 · 더 보기 · 위로 옮기기 |

- 글자 버튼 옆에는 아이콘을 두지 않습니다. 주 버튼 1개만 앞에 아이콘(만들기 `plus` 등)을 둘 수 있습니다
- 비활성 버튼은 투명도 대신 `--c-disabled-bg` · `--c-disabled-text` 로 그립니다

### 7-2. 입력 · 고르기

- 입력 칸: 높이 36 · 모서리 6 · `--c-line-strong` 테두리, 포커스 때 테두리 블루 + `--focus-ring`
- 라벨은 칸 위에 13 · 600, 안내 글은 칸 아래 12 · `--c-muted`. 오류는 칸 테두리 `--c-err` + 아래 `--c-err-ink` 글
- 체크박스 · 토글: 꺼짐 테두리 · 바탕 `--c-line-control`, 켜짐 블루. 토글은 36 × 20

### 7-3. 탭 · 칩 · 단계

- 탭: 글자 14 · 500 `--c-muted`, 선택은 네이비 600 + 아래 2px 블루 선. 개수는 회색 둥근 숫자, 알림은 주의 색 숫자
- 칩(필터): 30 높이 · 둥글게 · 흰 바탕, 선택은 네이비 채움 + 흰 글자
- 단계(품질 7단계 · 마법사): 선택된 단계는 블루 50 바탕 + 블루 테두리, 끝낸 단계 번호는 성공 색

### 7-4. 카드 · 표 · 배지

- 카드: 흰 바탕 · `--c-line` 테두리 · 모서리 10 · 그림자 거의 없음. 누를 수 있는 카드만 올렸을 때 `--shadow-hover`
- 표: 머리 줄 흐린 바탕, 행 구분 `--c-line-soft`, 누를 수 있는 행은 올렸을 때 `--c-surface-2`
- 표 숫자는 고정폭 숫자로 쓰고 오른쪽 정렬합니다. 행 앞에 아바타 · 아이콘을 두지 않습니다
- 배지: 2-3 의 상태 대응표를 따릅니다. 한 행에 배지는 2개까지만 둡니다

### 7-5. 헤더 · 사이드바 · 상세 머리

<div style="border:1px solid #DDE3E7;border-radius:12px;background:#FAFBFC;padding:20px 22px;margin:18px 0">
  <div style="border-radius:8px;overflow:hidden;border:1px solid #DDE3E7">
    <div style="background:#1B3139;height:44px;display:flex;align-items:center;gap:14px;padding:0 14px"><img src="ui-v2-mockups-design/brand/logo-horizontal-dark.svg" height="22"><div style="flex:1;max-width:340px;height:28px;border-radius:8px;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.14);font-size:12px;color:#B3C2C9;display:flex;align-items:center;padding:0 10px">검색</div><div style="margin-left:auto;font-size:12px;color:#B3C2C9">작업함 · 알림 · 사용자</div></div>
    <div style="display:grid;grid-template-columns:170px 1fr;background:#F5F7F8">
      <div style="background:#fff;border-right:1px solid #DDE3E7;padding:10px 8px;font-size:12.5px;color:#3E505A;line-height:2.1"><div style="border:1px solid #BCC7CE;border-radius:8px;text-align:center;font-weight:600;color:#1B3139;margin-bottom:6px">+ 새 에이전트</div><div>홈</div><div>허브</div><div style="background:#EAF2FA;color:#164E7D;font-weight:600;border-radius:6px;padding:0 6px;margin:0 -6px">에이전트</div><div>스킬</div><div>데이터 · 지식</div><div>과제</div></div>
      <div style="padding:14px 18px"><div style="font-size:11px;color:#536570">에이전트 › 인사 규정 AI</div><div style="display:flex;align-items:center;gap:10px;margin-top:6px"><span style="width:36px;height:36px;border-radius:9px;background:#EDF1F3;border:1px solid #DDE3E7;display:grid;place-items:center;font-weight:600;color:#1B3139">사</span><b style="font-size:17px;color:#1B3139">사내 규정 비서</b><span style="font-size:11px;font-weight:600;color:#13704B;background:#E7F5EE;border-radius:4px;padding:2px 7px">● 게시됨</span><span style="font-size:11px;font-weight:600;color:#3E505A;background:#fff;border:1px solid #DDE3E7;border-radius:4px;padding:2px 7px">노코드</span><span style="margin-left:auto;font-size:12px;border:1px solid #BCC7CE;border-radius:6px;padding:5px 10px;color:#1B3139;font-weight:600">허브에서 보기</span><span style="font-size:12px;background:#2272B4;border-radius:6px;padding:6px 11px;color:#fff;font-weight:600">게시하기</span></div><div style="display:flex;gap:18px;margin-top:12px;border-bottom:1px solid #DDE3E7;font-size:12.5px;color:#536570"><span style="color:#1B3139;font-weight:600;border-bottom:2px solid #2272B4;padding-bottom:6px">구성</span><span>품질</span><span>게시</span><span>운영 현황</span></div></div>
    </div>
  </div>
</div>

- 헤더: 네이비 52px. 왼쪽 가로 조합 로고, 가운데 검색(반투명 흰 칸), 오른쪽 알림(종) 아이콘 버튼과 사용자 동그라미 — 콘솔형 기준이 우선
  - 알림 개수 배지는 콘솔형 기준 "알림 숫자 배지"(빨강 작은 알약 + 흰 2px 테두리)
- 사이드바: 흰 바탕 224px. "새 에이전트"는 보조 버튼 모양(흰 바탕 · 테두리)으로 두어 화면의 주 버튼과 겹치지 않게 합니다
  - 선택된 메뉴는 블루 50 바탕 + 블루 800 글자 + 600. 개수는 `--c-faint` 고정폭 숫자
  - 즐겨찾기는 글자만 둡니다 (아바타 없음)
  - 묶음 제목(관리 콘솔 등 접히는 묶음)은 11 · 600 · `--c-muted` 글자 + 오른쪽 펼침 화살표 하나만 둡니다
- 상세 머리: 빵 부스러기 → 이니셜 타일(에이전트만) + 제목 22 · 700 + 상태 배지 + 방식 배지 → 오른쪽 보조 버튼 · 주 버튼 1개

### 7-6. 빈 화면 · 오류 · 불러오는 중

| 상태 | 모양 |
|---|---|
| 빈 화면 | 흐린 네모(48 · 모서리 10) 안에 회색 아이콘 1개 + 제목 15 · 600 + 설명 1줄 + 동작 버튼 1개 |
| 오류 | 같은 틀, 아이콘 `error` 를 `--c-err` 로, 설명에 다시 시도 방법. 버튼은 보조 "다시 시도" |
| 불러오는 중 | 목록 · 카드는 회색 뼈대(`--c-bg-muted` 막대, 깜박임 1.6초), 버튼 안에서는 `loading` 아이콘 회전 |
| 오래 걸리는 작업 | 진행 막대 6px(바탕 `--c-bg-muted` · 채움 블루) + 단계 글 "색인 중 62%" |

- 처음 쓰는 화면의 빈 상태는 "무엇을 하는 곳인지 1줄 + 첫 동작 1개"만 둡니다. 예시 카드를 여러 개 늘어놓지 않습니다

### 7-7. 미리보기 대화

- 내 말풍선: 네이비 채움 · 흰 글자 · 모서리 12 (오른쪽 아래만 4)
- 에이전트 말풍선: 흰 바탕 · `--c-line` 테두리 · 모서리 12 (왼쪽 아래만 4). 에이전트 쪽에만 28px 이니셜 타일
- 말풍선 위 실행 단계 칩: 흐린 바탕 · 회색 글자 · 모서리 4 · 아이콘 없음 ("스킬: 근거 인용 답변", "문서 3건 찾음", "2.4초")
- 출처 칩: 흐린 바탕 · 보조 글자 · 아이콘 없음. 누르면 원문 서랍
- 도움 됨 · 아쉬움 · 실행 기록 보기: 글자 버튼, 선택되면 블루 글자
- 사람 확인 카드: 주의 바탕 + 주의 테두리, 안에 주 버튼 "허락" 1개 + 보조 "거절"

### 7-8. 점검 패널

- 맨 위 진행 고리(64px · 선 6): 85 이상 성공 · 70 이상 주의 · 그 밖 위험 색. 가운데 숫자 700
- 항목: 왼쪽 20px 상태 동그라미(성공 체크 · 주의 느낌표 · 할 일 빈 원) + 제목 13.5 · 600 + 설명 12 `--c-muted`
- "하러 가기"는 블루 글자 링크 (빨강 · 주황 쓰지 않음)

### 7-9. 스킬 카드 — 고정 스킬 · 자동 찾기

구성 탭의 스킬 카드는 두 칸입니다. **고정 스킬**은 늘 쓰는 스킬, **자동 찾기**는 질문에 맞는 스킬을 실행 중에 찾아 쓰는 기능입니다.

<img src="ui-v2-mockups-design/png/98-components.png" alt="스킬 카드 상태" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px">

| 상태 | 모양 |
|---|---|
| 카드 머리 (접힘) | "스킬" 600 + 요약 "고정 3 · 자동 찾기 켬" `--c-muted` + 개수 배지(중립) |
| 고정 스킬 행 | 순서 번호(DM Mono · `--c-muted`) + 이름 600 + 종류 · 버전 · 품질 12 → 오른쪽 아이콘 버튼 2개(위로 · 빼기) |
| 고정 스킬 더하기 | 점선 테두리 줄 + 블루 글자 "스킬 더하기 — 추천 · 묶음 · 검색" |
| 자동 찾기 켬 | 제목 600 + 토글(블루) + 설명 1줄 → 찾을 범위 칩(네이비 채움) · 위험도 상한 · 한 답에 최대 |
| 자동 찾기 꺼짐 | 토글 회색 + "꺼짐 — 고정 스킬만 씁니다" `--c-muted` 1줄. 범위 · 상한 칸은 접음 |
| 이번 답에서 자동으로 찾은 스킬 | 미리보기 단계 칩을 블루 50 바탕 + 블루 800 글자로 표시 ("자동으로 찾은 스킬: 출장비 계산") |
| 고정 스킬로 올리기 | 찾은 스킬 칩 옆 글자 버튼 "고정하기". 누르면 고정 스킬 목록 맨 아래에 추가 |

- 고정 스킬 칩은 중립(흐린 바탕), 자동으로 찾은 스킬 칩만 블루 계열입니다. 두 종류를 색 하나로 구분하고 글자로도 밝힙니다
- 점검 패널에는 "고정 스킬 3개 · 자동 찾기 켬" 한 줄과, 최근 미리보기에서 찾은 횟수를 적습니다

### 7-10. 쪽 이동

긴 목록의 쪽 이동은 **목록 맨 아래의 얇은 줄**입니다. 별도 상자로 감싸지 않습니다.

| 경우 | 모양 |
|---|---|
| 자리 | 목록 영역 맨 아래에 고정 — 내용이 짧아도 화면 아래쪽에 둠 |
| 구분 | 위쪽 1px `--c-line` 선 하나. 바탕 · 테두리 상자 · 그림자 없음 |
| 여러 쪽 | 왼쪽 "1-20 / 126개", 가운데 쪽 번호(현재 쪽은 블루 50 바탕 + 블루 800 글자), 오른쪽 쪽 입력 · 개수 고르기 |
| 한 쪽에 다 들어감 | 쪽 번호 · 입력 · 개수 고르기를 숨기고 왼쪽에 "전체 N개"만 |
| 표 안 목록 | 표 카드 안 마지막 줄에 같은 모양으로 붙임 |

- 쪽 번호 단추는 30 × 30 · 모서리 6 · 흰 바탕. 현재 쪽에 네이비 채움을 쓰지 않습니다

### 7-11. 흐름 캔버스

| 요소 | 모양 |
|---|---|
| 노드 | 흰 바탕 · `--c-line-strong` 1px 테두리 · 모서리 8. 종류 글 11 · `--c-muted`, 이름 12.5 · 600 |
| 고른 노드 | 블루 테두리 + `--focus-ring` (색 막대 · 주황 쓰지 않음) |
| 끈 노드 | 점선 테두리 + `--c-surface-2` 바탕 + `--c-faint` 글자 (투명도로 흐리게 하지 않음) |
| 연결선 · 화살표 | `--c-decor` 1.5px. 실행 중 경로만 블루 |
| 노드 메뉴 | 네이비(`--c-dark`) 작은 막대 + 흰 글자 (복제 · 끄기 · 지우기), 아이콘 없음 |
| 도구 막대 | 모두 보조 버튼. 자동 저장이 있으면 "저장"도 보조 — 주 버튼은 화면 머리의 게시하기 1개 |

- 노드 종류(에이전트 · 도구 · 조건 분기 · 사람 승인)는 색이 아니라 종류 글로 구분합니다

## 8. 구현 적용 지침 (UI v2 프런트)

토큰 · 아이콘 · 로고 파일을 바꾸면 대부분의 색은 저절로 바뀝니다.
아래는 **클래스 규칙을 직접 고쳐야 하는 곳**입니다. 적용 예는 디자인 적용 목업의 `design.css` 에 같은 클래스 이름으로 있습니다.

| 클래스 · 부품 (`src/shared/kit/ui.css`) | 바꿀 점 |
|---|---|
| `.topbar` | 그대로(토큰). 관리 모드는 `<html data-mode="admin">` 만 켜고 로고 옆에 "관리 콘솔" 배지 |
| `.new-btn` | 블루 채움 → 보조 버튼 모양 (`--c-surface` 바탕 · `--c-line-strong` 테두리 · `--c-heading` 글자) |
| `.nav-item.on` · `.nav-item.on svg` | `--c-selected-bg` 바탕 · `--c-selected-ink` 글자 · 600 |
| `.icon-btn .as-badge` | (T82) 빨강 `--c-badge-alert` 작은 알약 16px + 흰 2px 테두리 · 10 이상 9+. 점 배지는 `.as-badge.dot` 6px |
| `.avatar-btn` | `--c-accent` → `--c-dark-2` 바탕 · 흰 글자 · 600 |
| `.btn` | 높이 34 · 모서리 `--radius-md` · 테두리 `--c-line-strong` · 600 · `--shadow-sm` |
| `.btn.green` | 없애고 `.btn.primary` 로 통일 |
| `.badge` | 높이 20 · 모서리 `--radius-sm` · 11px 600. 상태 배지는 `::before` 6px 점 |
| `.badge.lava` · `.badge.navy` · `.badge.brand` | 방식 · 분류 배지 → 흰 바탕 · `--c-line` 테두리 · `--c-text-2` 글자 |
| `.tab.on` · `.tab .n` | 선택 600 · 아래 선 / 개수는 회색 작은 알약(`.n.alert` 도 회색, T82) |
| `.card.click:hover` · `.kind-card:hover` | 테두리 `--c-line-strong` · `--shadow-hover` (위로 뜨는 움직임 없음) |
| `.stp.on` · `.wstep.on` · `.subnav button.on` | `--c-selected-bg` 바탕 · 블루 테두리(단계) · 그림자 없음 |
| `.note.brand` | 흐린 중립 안내(`--c-surface-2` 바탕 · `--c-line` 테두리) |
| `.progress > div` · `.bars > div` | 블루 하나(`--c-primary` · `--c-chart-1`). 그라데이션 없음 |
| `.msg.bot .bubble` | 흰 바탕 · `--c-line` 테두리 |
| `.link` · `.check a.fix` | `--c-link` 블루 |
| `.page-title` · `.section-title` | 22 · 700 / 15 · 600 (`--fw-heavy` 를 700 으로 내림) |
| `EntityAvatar` (`kit/Icon.tsx`) | 아이콘 → 이름 첫 글자, 바탕 `--avatar-bg` · 글자 `--avatar-fg` · 테두리 `--avatar-line` |
| 목록 · 표 화면 (각 모듈) | 행 앞 `EntityAvatar` · 아이콘 빼기. 섹션 · 카드 제목 · 글자 버튼의 `<Icon>` 빼기 |
| 행마다 반복되는 `Button primary` | `Button` 기본(보조)으로. 주 버튼은 화면 머리의 1개만 |
| 커넥터 갤러리 · 외부 원천 상세 | 글자 타일(`conn-logo`) 빼고 이름 + 분류 · 연결 방식 배지만 |
| 앱 `index.html` | 파비콘 `favicon.svg` · Pretendard Variable CDN · DM Mono 불러오기 |
| `.pager` · `.pgb.on` | 7-10 규칙 — 목록 바닥 줄 · 한 쪽이면 "전체 N개"만 · 현재 쪽은 `--c-selected-*` |

> 코드 상세 — 계약 이름은 바꾸지 않았습니다(토큰 · `IconName` · `BrandMark`). 새로 더한 토큰:
> `--c-line-control` `--c-decor` `--c-disabled-*` `--c-link` `--c-selected-*` `--c-brand-*` `--c-ok-line` `--c-err-ink` `--c-info-ink` `--c-info-line`
> `--c-kind-*` `--c-chart-*` `--avatar-bg/fg/line` `--avatar-N-fg` `--c-admin-*` `--fs-3xl` `--ls-tight` `--sp-10` `--sp-12` `--icon-*` `--font-num`.
> `--fw-bold` 는 600, `--fw-heavy` 는 700 으로 값을 바꿨습니다. `Icon` 의 기본 `strokeWidth` 는 1.75 를 권고합니다.

## 9. 적용 전후 비교

<img src="ui-v2-mockups-design/png/99-before-after.png" alt="적용 전후 비교" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px">

| 화면 | 적용 후 |
|---|---|
| 홈 | <img src="ui-v2-mockups-design/png/01-home.png" alt="홈" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 허브 | <img src="ui-v2-mockups-design/png/04-hub-list.png" alt="허브" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 새 에이전트 · 스킬로 만들기 | <img src="ui-v2-mockups-design/png/11-agent-new-skill.png" alt="새 에이전트" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 에이전트 구성 | <img src="ui-v2-mockups-design/png/14-agent-build.png" alt="에이전트 구성" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 에이전트 품질 | <img src="ui-v2-mockups-design/png/16-agent-quality.png" alt="품질" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 스킬 목록 | <img src="ui-v2-mockups-design/png/23-skills-list.png" alt="스킬" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 데이터 · 지식 목록 | <img src="ui-v2-mockups-design/png/27-knowledge-list.png" alt="데이터" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 외부 원천 갤러리 | <img src="ui-v2-mockups-design/png/28-knowledge-external.png" alt="외부 원천" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 과제 목록 | <img src="ui-v2-mockups-design/png/32-projects-list.png" alt="과제" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |
| 관리 콘솔 | <img src="ui-v2-mockups-design/png/36-admin.png" alt="관리" style="width:100%;max-width:100%;border:1px solid #DDE3E7;border-radius:8px"> |

- 디자인 적용 목업: `docs/ui-v2-mockups-design/index.html` (원본과 같은 화면 · 같은 문구, 시각만 바뀜)
- 원본 목업이 바뀌면 `python3 docs/ui-v2-mockups-design/_build/apply_design.py` 로 다시 만듭니다

## 부록 A. 나머지 아이콘 이름

`check`, `chevron-left`, `chevron-up`, `arrow-right`, `star`, `thumbs-up`, `thumbs-down`, `link`, `users`, `user`, `plug`, `code`, `chat`,
`play`, `chart`, `clock`, `layers`, `git`, `globe`, `flow`, `eye`, `eye-off`, `cost`, `list`, `server`, `key`, `activity`, `archive`, `logout`,
`template`, `folder`, `sparkles`, `help`, `menu`, `calendar`, `mail`, `history`, `cloud`, `file-search`, `sun`, `moon`, `command`, `hand`,
`unlock`, `target`, `book`, `grid`, `sort`, `minus`, `calc`, `route`, `tag`, `shield-off`, `pause`, `stop`, `dataset`, `feedback`, `guard`

## 부록 B. 파일

| 파일 | 내용 |
|---|---|
| `apps/shell/frontend/src/shared/theme/tokens.css` | 모든 색 · 글꼴 · 간격 토큰 (밝은 · 다크 · 관리 모드) |
| `apps/shell/frontend/src/shared/theme/icons.tsx` | 이름 → lucide-react 대응 (`ICONS` · `IconName` · `ICON_NAMES`) |
| `apps/shell/frontend/src/shared/theme/brand/` | 로고 SVG 11종 · `BrandMark.tsx` · `brand.css` |
| `docs/ui-v2-mockups-design/` | 디자인 적용 목업 · `brand.html`(CI 시트) · `components.html`(부품 시트) · `png/` |
| `docs/ui-v2-mockups-design/_build/apply_design.py` | 원본 목업 → 디자인 적용 목업 생성 |
