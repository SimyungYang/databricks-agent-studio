"""Demo corpus for the document-connection wizard — 24 synthetic Korean regulation PDFs (POC-15 corpus).

Folder = permission group (wizard step 7 "폴더별 허용 그룹"): ``all/`` · ``hr/`` · ``fin/`` · ``exec/``.
Local helper only (not run in the job):  poc/.venv/bin/python jobs/data_rag_ingest/sample_corpus.py <out_dir>
"""

from __future__ import annotations

import sys
from pathlib import Path

# (code, folder, title, body)
DOCS = [
    ("HR-LV-001", "all", "연차휴가 규정", "입사 1년 이상 근속한 직원에게는 연 15일의 연차휴가를 부여한다. 근속 2년마다 1일을 가산하며 최대 25일까지로 한다. 미사용 연차는 다음 해 3월까지 이월할 수 있다."),
    ("HR-LV-002", "all", "병가 및 질병휴직 규정", "업무 외 질병으로 출근이 어려운 경우 연 60일 이내의 병가를 사용할 수 있다. 7일 이상 병가는 의사 진단서를 제출해야 한다. 병가 기간 중 급여는 기본급의 70%를 지급한다."),
    ("HR-LV-003", "all", "경조사 휴가 기준", "본인 결혼 시 5일, 자녀 결혼 시 1일, 배우자 출산 시 10일, 부모 사망 시 5일의 경조사 휴가를 유급으로 부여한다. 경조사 휴가는 사유 발생일로부터 30일 이내에 사용한다."),
    ("HR-WK-010", "all", "재택근무 운영 지침", "재택근무는 주 2회까지 팀장 승인을 받아 실시한다. 재택근무일에도 오전 10시부터 오후 4시까지는 메신저 응답이 가능해야 한다. 보안 등급 3 이상 업무는 재택근무 대상에서 제외한다."),
    ("HR-WK-011", "all", "유연근무제(시차출퇴근) 지침", "직원은 오전 7시부터 10시 사이에 출근 시각을 선택할 수 있다. 하루 8시간 근무를 원칙으로 하며 선택한 시차는 월 단위로 변경한다."),
    ("HR-PY-020", "hr", "급여 지급 및 공제 규정", "급여는 매월 25일에 지급하며 지급일이 휴일이면 직전 영업일에 지급한다. 소득세, 4대 보험료, 사우회비를 원천 공제한다."),
    ("HR-PY-021", "hr", "성과급 산정 기준", "성과급은 회사 실적과 개인 평가 등급(S, A, B, C)에 따라 연 1회 지급한다. S 등급은 기본급의 300%, A 등급은 200%, B 등급은 100%를 지급하며 C 등급은 지급하지 않는다."),
    ("HR-EV-030", "hr", "인사평가 운영 규정", "인사평가는 상반기와 하반기 연 2회 실시한다. 평가는 업적 70%, 역량 30%로 구성하며 이의 신청은 결과 통보 후 7일 이내에 한다."),
    ("FIN-TR-007", "all", "국내 출장비 지급 기준", "국내 출장 시 일비는 1일 3만 원, 숙박비는 1박 10만 원 한도로 실비 정산한다. 교통비는 KTX 일반실 기준으로 지급한다. 출장 종료 후 7일 이내에 정산서를 제출한다."),
    ("FIN-TR-008", "all", "해외 출장비 지급 기준", "해외 출장 일비는 미화 60달러, 숙박비는 지역 등급에 따라 1박 150~250달러 한도로 지급한다. 항공권은 일반석을 원칙으로 하되 비행 8시간 이상이면 임원은 비즈니스석을 이용할 수 있다."),
    ("FIN-EX-012", "all", "법인카드 사용 지침", "법인카드는 업무 목적의 경비에만 사용한다. 1회 50만 원 이상 결제는 사전 품의가 필요하다. 유흥업소, 상품권 구매에는 사용할 수 없다."),
    ("FIN-EX-013", "fin", "접대비 집행 기준", "거래처 접대비는 1인당 10만 원 이내로 집행한다. 접대 후 3일 이내에 참석자와 목적을 기재한 증빙을 제출해야 한다."),
    ("FIN-BG-014", "fin", "예산 편성 및 전용 절차", "부서 예산은 매년 11월에 편성하며 항목 간 전용은 재무팀 승인을 받아야 한다. 1천만 원을 넘는 전용은 CFO 결재가 필요하다."),
    ("FIN-AU-015", "fin", "내부감사 대응 절차", "감사 요청 자료는 요청일로부터 5영업일 이내에 제출한다. 감사 지적 사항은 30일 이내에 개선 계획을 수립해 보고한다."),
    ("SEC-IT-040", "all", "개인정보 처리 지침", "개인정보는 수집 목적 달성 후 지체 없이 파기한다. 주민등록번호는 법령 근거가 있는 경우에만 수집하며 암호화해 저장한다."),
    ("SEC-IT-041", "all", "비밀번호 관리 기준", "비밀번호는 영문 대소문자, 숫자, 특수문자를 조합해 12자 이상으로 설정하고 90일마다 변경한다. 최근 3회 사용한 비밀번호는 다시 쓸 수 없다."),
    ("SEC-IT-042", "all", "외부 저장매체 사용 통제", "USB 등 외부 저장매체는 보안팀에 등록한 기기만 사용할 수 있다. 등록 기기도 자료 반출 시 결재 기록을 남긴다."),
    ("SEC-IT-043", "all", "보안사고 신고 절차", "악성코드 감염, 계정 도용 등 보안사고를 인지하면 1시간 이내에 보안팀(내선 7777)에 신고한다. 신고 후 해당 PC는 네트워크에서 분리한다."),
    ("GA-FA-050", "all", "사무용품 구매 절차", "사무용품은 매월 둘째 주에 총무팀에 신청하며 10만 원 이하는 팀장 승인으로 구매한다."),
    ("GA-FA-051", "all", "법인차량 운영 규정", "법인차량은 사내 예약 시스템으로 신청한다. 운행 후 주행 거리와 주유 내역을 당일 입력한다. 사고 발생 시 즉시 총무팀에 보고한다."),
    ("EXE-GV-060", "exec", "임원 보수 결정 절차", "임원 보수는 보상위원회 심의를 거쳐 이사회에서 결정한다. 장기 성과급은 3년 단위 성과에 따라 주식으로 지급할 수 있다."),
    ("EXE-GV-061", "exec", "이사회 운영 규정", "정기 이사회는 분기마다 개최하며 안건은 회의 7일 전에 이사에게 송부한다. 의결은 재적 이사 과반수 출석과 출석 이사 과반수 찬성으로 한다."),
    ("HR-ED-070", "all", "사내 교육 이수 기준", "직원은 연간 40시간 이상의 교육을 이수해야 한다. 필수 교육(정보보호, 성희롱 예방, 직장 내 괴롭힘 예방)은 매년 이수한다."),
    ("HR-WK-012", "all", "육아휴직 및 육아기 근로시간 단축", "만 8세 이하 자녀를 둔 직원은 최대 1년의 육아휴직을 사용할 수 있다. 육아휴직 대신 주 15~35시간으로 근로시간 단축을 신청할 수 있다."),
]

FONT = "/System/Library/Fonts/Supplemental/AppleGothic.ttf"


def write_pdfs(out: Path) -> list[Path]:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    pdfmetrics.registerFont(TTFont("KR", FONT))
    paths = []
    for code, folder, title, body in DOCS:
        p = out / folder / f"{code}.pdf"
        p.parent.mkdir(parents=True, exist_ok=True)
        c = canvas.Canvas(str(p), pagesize=A4)
        c.setTitle(f"{code} {title}")
        y = 800
        c.setFont("KR", 16)
        c.drawString(60, y, f"{title}")
        y -= 24
        c.setFont("KR", 10)
        c.drawString(60, y, f"규정 코드: {code}   시행일: 2026-01-01   주관: 경영지원본부")
        y -= 30
        c.setFont("KR", 12)
        c.drawString(60, y, "제1조 (목적 및 기준)")
        y -= 20
        c.setFont("KR", 11)
        for sentence in body.split(". "):
            line = sentence.strip().rstrip(".") + "."
            while line:
                c.drawString(70, y, line[:42])
                line = line[42:]
                y -= 18
        c.showPage()
        c.save()
        paths.append(p)
    return paths


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/as_regs")
    print(len(write_pdfs(out)), "pdfs ->", out)
