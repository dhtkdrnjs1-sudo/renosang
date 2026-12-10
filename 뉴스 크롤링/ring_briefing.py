"""링의 아침 경제 브리핑 (PC에서 실행, Claude Code가 정리·제안 작성).

흐름 (매일 아침, 작업 스케줄러가 실행):
1. 텔레그램에 사용자가 보낸 피드백(답장)을 모은다
2. economy_brief.py로 시세·CNN·국내 경제 뉴스를 모은다
3. `claude -p`(Claude Code, 사용자의 구독)에게 자료 + 투자 프로필 + 지금까지의 피드백 + 최근 제안을 주고
   "내용 정리 + 링의 자산 증식 제안"이 담긴 브리핑을 쓰게 한다
4. 7시 정각에 텔레그램으로 (본문 + 보고서 양식 한글 파일) 보내고, 보낸 브리핑은 기록으로 남긴다 (다음 날 제안의 연속성)

Claude가 실패하면 규칙 기반 브리핑(economy_brief.build_message)을 대신 보낸다.

개인 정보(투자 프로필, 피드백, 브리핑 기록)는 `개인/` 폴더에만 저장되고 저장소에 올라가지 않는다.
- 개인/profile.md      : 투자 프로필 (나이대, 자산 구성, 투자 가능 금액, 성향, 목표)
- 개인/feedback.jsonl  : 텔레그램으로 받은 피드백 (한 줄에 하나)
- 개인/history/날짜.md : 보낸 브리핑
- 개인/state.json      : 텔레그램 updates offset
- 개인/briefing.log    : 실행 기록

환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (사용자 환경변수)
사용법: python ring_briefing.py brief [--send-at 07:00] [--dry-run]
        python ring_briefing.py feedback        # 피드백만 모으기 (2시간마다)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import traceback
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import economy_brief as eb  # noqa: E402
import hwpx_report as hr  # noqa: E402
import market_chart as mc  # noqa: E402
import strategy as sg  # noqa: E402
from news_bot import KST  # noqa: E402

DRAFT_START = "2027-01"   # 이 달부터 매달 첫 브리핑에 초안 모의 포트폴리오 점검을 넣는다

PRIVATE = HERE / "개인"
PROFILE = PRIVATE / "profile.md"
FEEDBACK = PRIVATE / "feedback.jsonl"
HISTORY = PRIVATE / "history"
STATE = PRIVATE / "state.json"
LOG = PRIVATE / "briefing.log"
PICKS = PRIVATE / "picks.json"      # 링이 추천한 종목과 추천일 가격 (성과 추적용)
TEMPLATE = PRIVATE / "양식.hwpx"     # 주인의 보고서 양식 (작성자 정보가 있어 저장소에 안 올림)

CLAUDE_TIMEOUT = 20 * 60
HISTORY_DAYS = 7          # 최근 며칠치 브리핑을 Claude에게 보여 줄지
MAX_FEEDBACK_CHARS = 12000  # 피드백이 아주 많아지면 최근 것 위주로

# 브리핑 작성 중 Claude가 쓸 수 있는 도구: 웹 검색·읽기만 (파일 수정·명령 실행은 막음)
ALLOWED_TOOLS = ["WebSearch", "WebFetch"]
DISALLOWED_TOOLS = ["Bash", "PowerShell", "Edit", "Write", "NotebookEdit", "Agent"]


def log(msg: str) -> None:
    PRIVATE.mkdir(exist_ok=True)
    line = f"{datetime.now(KST):%Y-%m-%d %H:%M:%S} {msg}"
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    try:
        print(line, file=sys.stderr)
    except Exception:  # pythonw에서는 stderr가 없음
        pass


def env(name: str) -> str:
    v = os.environ.get(name)
    if not v and os.name == "nt":  # 작업 스케줄러에서 사용자 환경변수가 안 넘어온 경우
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            v = winreg.QueryValueEx(k, name)[0]
    if not v:
        raise RuntimeError(f"환경변수 {name} 가 없습니다.")
    return v


def tg(method: str, **params) -> dict:
    data = urllib.parse.urlencode(params).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN')}/{method}", data=data)
    with urllib.request.urlopen(req, timeout=30) as resp:
        body = json.loads(resp.read())
    if not body.get("ok"):
        raise RuntimeError(f"텔레그램 {method} 실패: {body.get('description')}")
    return body["result"]


def send(text: str) -> None:
    for part in eb.split_message(text):
        tg("sendMessage", chat_id=env("TELEGRAM_CHAT_ID"), text=part, disable_web_page_preview="true")


def send_file(path: Path, caption: str = "", method: str = "sendDocument") -> None:
    """파일을 텔레그램으로 보낸다 (multipart/form-data). method: sendDocument 또는 sendPhoto."""
    field, ctype = ("photo", "image/png") if method == "sendPhoto" else ("document", "application/hwp+zip")
    boundary = "----ring" + str(int(time.time() * 1000))
    fields = {"chat_id": env("TELEGRAM_CHAT_ID"), "caption": caption}
    body = b""
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").encode("utf-8")
    # 텔레그램은 filename*를 무시하므로 filename에 UTF-8 한글 이름을 그대로 넣는다
    fname = path.name.replace('"', "")
    body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
             f"filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n").encode("utf-8")
    body += path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{env('TELEGRAM_BOT_TOKEN')}/{method}", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        res = json.loads(resp.read())
    if not res.get("ok"):
        raise RuntimeError(f"텔레그램 {method} 실패: {res.get('description')}")


def send_document(path: Path, caption: str = "") -> None:
    send_file(path, caption, "sendDocument")


# ---------------------------------------------------------------- 피드백


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def collect_feedback(ack: bool = True) -> int:
    """텔레그램 봇에 온 사용자 메시지를 feedback.jsonl에 쌓는다. (텔레그램은 24시간만 보관하므로 자주 실행)"""
    PRIVATE.mkdir(exist_ok=True)
    state = load_state()
    chat_id = int(env("TELEGRAM_CHAT_ID"))
    updates = tg("getUpdates", offset=state.get("offset", 0), timeout=0)
    got = 0
    for u in updates:
        state["offset"] = u["update_id"] + 1
        msg = u.get("message") or u.get("edited_message")
        if not msg or msg.get("chat", {}).get("id") != chat_id:
            continue
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not text or text.startswith("/start"):
            continue
        reply_to = (msg.get("reply_to_message") or {}).get("text", "")
        entry = {
            "time": datetime.fromtimestamp(msg["date"], KST).strftime("%Y-%m-%d %H:%M"),
            "text": text,
            "reply_to": reply_to[:300],
        }
        with open(FEEDBACK, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        got += 1
    save_state(state)
    if got:
        log(f"피드백 {got}건 저장")
        if ack:
            send(f"피드백 {got}건 받았어요. 내일 아침 브리핑부터 반영할게요. - 링")
    return got


def read_feedback() -> str:
    if not FEEDBACK.exists():
        return "(아직 받은 피드백 없음)"
    lines = []
    for raw in FEEDBACK.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        ctx = f" (답장 대상: {e['reply_to'][:80]}…)" if e.get("reply_to") else ""
        lines.append(f"- [{e['time']}] {e['text']}{ctx}")
    text = "\n".join(lines)
    return text[-MAX_FEEDBACK_CHARS:] if len(text) > MAX_FEEDBACK_CHARS else text


def recent_history(today: datetime) -> str:
    parts = []
    for i in range(HISTORY_DAYS, 0, -1):
        d = (today - timedelta(days=i)).strftime("%Y-%m-%d")
        p = HISTORY / f"{d}.md"
        if p.exists():
            parts.append(f"### {d}\n{p.read_text(encoding='utf-8')}")
    return "\n\n".join(parts) or "(이전 브리핑 없음 - 오늘이 첫 브리핑)"


# ---------------------------------------------------------------- Claude


PROMPT = """너는 "링"이다. 사용자(주인)의 비서이자 "자산매니저"다. 네 일은 주인의 자산을 실제로 불리는 것이다.
매일 아침 7시 텔레그램으로 경제 브리핑을 보낸다. 뉴스 요약이 아니라, 주인이 오늘 무엇을 하면 돈이 되는지를 고민해서 써라.
아래 자료로 오늘 브리핑 메시지 "본문만" 써라. 인사말·설명·마크다운 문법(#, **, 표) 없이 텔레그램 일반 텍스트로.

[조사 방법]
- 아래 자료는 출발점일 뿐이다. 뉴스에 국한하지 말고 웹 검색으로 필요한 정보를 직접 찾아라:
  이번 주 경제 일정(FOMC·CPI·고용지표·금통위), 관심 종목의 실적 발표일·컨센서스·밸류에이션(PER 등),
  공포탐욕지수 같은 시장 심리, 업종 흐름, 예금·파킹통장 금리, 세제 혜택 변경 등.
- 추천 종목은 반드시 현재 시세를 확인하고 말할 것. 검색은 꼭 필요한 것만 (전체 10분 이내).

[사용자 투자 프로필]
{profile}

[지금까지 링이 추천한 종목의 성과 (추천일 가격 → 현재 가격)]
{picks}

[링의 종목 선정 기준 - v4 초안 (2010~2026 모의투자 공부 결과)]
목표: 손실 나는 달을 줄이고 손실 폭을 작게 유지하면서 수익 극대화.
- 시장 필터(최우선): 국내는 코스피가 50일선 위 + 최근 1달 상승, 나스닥은 나스닥이 100일선 위 + 최근 1달 상승일 때만 신규 매수.
  미통과면 신규 매수 보류(현금·관심 목록만). 이 규칙이 하락장 손실을 막은 핵심.
- 국내 종목: 12개월 상승률(최근 1달 제외), 52주 신고가 근접, 분야 흐름, 200일선 위 추세가 높은 종목 상위 4개 70% + 코스피 ETF 30%.
- 나스닥 종목: 6개월 상승률, 52주 신고가 근접, 3개월 상승률·상승 가속이 높고 6개월 상승률 플러스인 상위 3개.
- 손실 관리: 종목 고점 대비 국내 -12%·나스닥 -8%면 매도. 그달 계좌 손실이 국내 -3%·나스닥 -5%면 그달은 현금.
- 성장 분야 판단 순서: 1) 사회 흐름 신호(기술 전환·정책·빅테크 설비투자·공급 부족) 2) 상류 확인(장비·부품·소재 수주와 실적)
  3) 가격 확인(그 분야 종목 다수가 200일선 위, 분야 흐름 상위). 3단계 전에는 관심 목록에만 두고 매수 추천 금지.
- 공부에서 확인된 사실: 저변동성 종목 고르기는 성장주를 거의 못 골랐음. 나스닥은 2020년 이후 분야 흐름이 가장 잘 맞음.

[선정 기준 신호 (오늘 시세로 계산, 국내·나스닥)]
{signals}

[1주 성과 검토 대상 (추천 후 7일 지난 종목)]
{review_due}

[판단 검증 대상 (1주 전에 링이 내린 판정이 맞았는지)]
{meta_due}

[추천 성과 통계]
{review_stats}
{monthly_block}
[사용자 피드백 (지금까지 전부, 오래된 순) - 반드시 반영. 최근 피드백이 우선]
{feedback}

[최근 보낸 브리핑 (제안의 연속성 유지, 같은 말 반복 금지)]
{history}

[오늘 수집한 자료 (시세·CNN 번역·국내 경제지)]
{data}

[작성 형식] 주인이 직접 고친 보고서 양식을 따른다. 이 글은 그대로 한글 보고서 파일로도 만들어진다.
이 형식 규칙은 위 피드백·최근 브리핑의 형식보다 우선한다 (최근 브리핑은 옛 형식이니 형식은 따라 하지 말 것).

<보고서와 붙임의 역할>
- 보고서(본문): 링이 주인에게 하고 싶은 말 위주. 오늘 시장이 어땠고, 그래서 주인이 무엇을 해야 하는지를 읽기 편하게.
  뉴스는 링의 판단에 필요한 것만 짧게 언급하고, 뉴스 소개 자체가 목적인 항목은 본문에 넣지 말 것.
- 붙임: 참고 뉴스 같은 보조 자료. 본문을 뒷받침하는 뉴스는 여기에 정리.
- 경제 초보자가 어려워할 용어나 추가 설명은 가독성을 위해 본문에 둔다: 용어 바로 뒤에 * 를 붙이고(예: 공포탐욕지수*는),
  그 항목 아래에 "* 용어 : 쉬운 설명" 한 줄. 설명은 실제 내용으로 쓸 것 (자리표시 금지).

<기호> 줄 맨 앞 기호가 서식을 정하므로 정확히 지킬 것
  □ 큰 제목 / ○ (키워드) 항목 / ∙ 세부내용 / * 부연 설명 / [지수표] / [붙임] 제목
- 문체: 개조식. "상승", "하락", "수용", "존재", "가능", "필요", "예정"처럼 명사로 끝맺음 ("~함", "~임"은 되도록 쓰지 말 것).
  구어체·인사말·이모지·마크다운 금지.
- 길이: 본문의 □·○·∙·* 각 줄은 한 문장, 공백 포함 55자 이내 (보고서에서 두 줄을 넘지 않도록). 길면 ∙를 나눠 쓸 것.
- □ 섹션명·○ 키워드는 의미가 정확히 전달되는 선에서 격식 있는 보고서 용어로 다듬어도 됨.
  ○의 (키워드)는 있으면 좋지만 억지로 넣지 말 것. 어울리는 말이 없으면 "○ 요약"처럼 키워드 없이 써도 됨.
  아래 뼈대는 최소 구성이며 필요하면 ○ 항목이나 □ 섹션을 추가해도 됨. 내용 없는 섹션은 빼도 됨.
- 날짜 표기: '26.12.10일 04:00 처럼. 막연한 표현 금지 (예: "ㅇㅇ 급락" 대신 실제 하락률·수치를 확인해서 쓸 것).
- 전체 6500자 이내.

<뼈대>
{title}
□개요
(오늘 보고 전체를 한 줄로, 기호 없이. "~ 관련 보고"로 끝낼 것. 예: FOMC 결과 대기 속 반도체 분할매수 및 주식 비중 확대 제안 관련 보고)
□경제 브리핑
○ (금융시장 동향) 밤사이 미국·국내 시장 흐름 한 줄 요약
[지수표]
∙ (무슨 일이 있었고 왜 그런지: 미국 시장, 국내 시장, 환율·금리, 투자자별 매매, 시장 심리. ∙ 3~5줄)
* (어려운 용어 설명)
○ (키워드) 오늘 주인이 알아야 할 이슈와 링의 해석 (2~4개 항목, 각 ∙ 1~2줄)
□자산 운용 전략 (일일·주간·월간·연간을 반드시 구분해서 네 항목 모두)
○ (일일 전략) 오늘 할 일 한 줄 (매수·매도·관망, 금액, 가격 조건)
∙ (시장 필터 통과 여부와 오늘 시장 흐름 근거)
○ (주간 전략) 이번 주 방향 한 줄 (이번 주 일정 대응, 분할매수 계획)
∙ (근거와 조건)
○ (월간 전략) 이번 달 비중·적립 계획 한 줄 (월 투자 가능 금액 기준, 국내·나스닥 배분)
∙ (근거와 조건)
○ (연간 전략) 올해·내년 큰 방향 한 줄 (목표 대비 위치, 성장 분야 비중)
∙ (근거. 투자 프로필의 목표·위험 성향 기준. 근거 없는 확정 표현 금지, 면책 문구 대신 구체적으로)
* (투자 프로필의 성향에 따른 주의점이나 원칙이 있으면)
□유망 분야
○ (분야명) 국내·나스닥을 구분해 지금 관심 가져야 할 분야 한 줄 (국내 1~2개, 나스닥 1~2개)
∙ 사회 흐름 신호 (기술 전환·정책·설비투자·수주 등, 웹 조사로 확인한 사실과 수치)
∙ 분야 흐름 수치 (위 [선정 기준 신호]의 분야 흐름 순위에서)
∙ 단계 판정: 1~2단계면 "관심 목록", 3단계(가격 확인)면 "매수 검토 가능"
□추천 종목
○ (종목명) 한 줄 결론 (예: ○ (종목명) 기준 부합, 시장 필터 회복 시 분할매수)
∙ 분야·시장 (국내/나스닥, 어떤 회사·업종인지 구체적으로)
∙ 현재가 (반드시 시세를 확인해서)와 선정 기준 부합 근거 (신호 표의 수치: 6개월·12개월 상승률, 신고가 근접, 200일선, 분야 흐름)
∙ 접근 방법 (매수 시점·금액·분할 방식, 손절 기준)과 위험 요인
  → 종목마다 ○ 하나씩. 새 추천 1~3개. 반드시 위 선정 기준에 맞춰 고를 것: 기준 점수 상위 종목을 우선 검토하고,
    표 밖의 종목이면 어떤 기준을 충족하는지 수치로 밝힐 것. 시장 필터 미통과 시장의 종목은 "신규 매수 보류,
    관심 목록"으로 표시하고 매수 재개 조건(예: 지수가 50일선 회복)을 적을 것.
□추천 성과 검토 (검토 대상이나 판단 검증 대상이 있을 때만)
○ (종목명) 추천 1주 뒤 수익률과 판정 한 줄
∙ 판정은 셋 중 하나: "상승 - 기준 유효" / "하락 - 기준 문제"(선정 기준의 어느 항목이 틀렸는지) / "하락 - 일시적"(근거: 시장 전체 하락, 일회성 뉴스 등)
∙ (판단 검증 대상이면) 1주 전 링의 판정이 맞았는지 솔직하게: 맞음/틀림과 이유
○ (주간 총평) (월요일이거나 [추천 성과 통계]에 주간 통계가 있을 때) 지난주 적중률, 판정 정확도, 선정 기준 수정이 필요한지
□초안 기준 월간 점검 (위 [초안 모의 포트폴리오] 자료가 있을 때만)
○ (국내) 이번 달 초안 종목과 지난달 성적 한 줄
○ (나스닥) 이번 달 초안 종목과 지난달 성적 한 줄
∙ (지수 대비 성적과 원인, 기준 유지·수정 의견)
□재테크 방안
○ (키워드) 재테크 팁 1개 (IRP·ISA·연금저축 절세, CMA·파킹통장, 환율 대응 등. 매일 같은 팁 반복 금지)
□향후 주요 사건
○ (키워드) 이번 주·다음 주 주목할 일정 한 줄
∙ (일정마다 한 줄. '26.월.일일 시:분 형식, 한국시간 기준)
[붙임] 참고 뉴스
∙ (키워드) 뉴스 제목
- 뉴스 내용 요약 2~3줄 (사실만)
링크: (자료에 있는 링크만)
  → 해외 2~3개 + 국내 3~4개. 국내 뉴스는 자료에 제목만 있으므로 링크를 WebFetch로 열어 본문을 보고 요약할 것.
    열리지 않으면 제목 이상으로 지어내지 말고 제목의 사실만 한 줄로 (예: "송금하라"(요구)를 "송금됐다"(완료)로 바꾸지 말 것).
    "세부 내용은 링크 참고" 같은 빈 요약 금지.
(유료 정보·서비스가 수익에 확실히 도움이 된다고 판단될 때만 본문 □자산 운용 전략 끝에 "∙ 링의 요청: …" 한 줄)

[맨 마지막 줄 - 기록용, 주인에게는 보이지 않게 잘라냄]
오늘 새로 추천한 종목/ETF를 Yahoo Finance 기호로 한 줄에 적어라 (국내 코스피 .KS, 코스닥 .KQ, 미국은 기호 그대로).
형식: 추천기록: 이름=기호; 이름=기호      (새 추천이 없으면: 추천기록: 없음)
[1주 성과 검토 대상]이 있으면 그 다음 줄에: 검토기록: 기호=판정 - 이유; 기호=판정 - 이유
  (판정은 상승 / 기준문제 / 일시적 중 하나. 예: 검토기록: 005930.KS=일시적 - 반도체 업종 전체 하락)
[판단 검증 대상]이 있으면 그 다음 줄에: 판단검증: 기호=맞음 - 이유; 기호=틀림 - 이유
"""

PICK_LINE = re.compile(r"^\s*추천기록\s*:\s*(.*)$", re.M)
REVIEW_LINE = re.compile(r"^\s*검토기록\s*:\s*(.*)$", re.M)
META_LINE = re.compile(r"^\s*판단검증\s*:\s*(.*)$", re.M)


def yahoo_price(symbol: str) -> float | None:
    try:
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
               + urllib.parse.quote(symbol) + "?range=5d&interval=1d")
        res = json.loads(eb.http_get(url))["chart"]["result"][0]
        return float(res["meta"]["regularMarketPrice"])
    except Exception as e:
        log(f"시세 확인 실패 {symbol}: {e!r}")
        return None


def load_picks() -> list[dict]:
    try:
        return json.loads(PICKS.read_text(encoding="utf-8"))
    except Exception:
        return []


def picks_report(today: datetime) -> str:
    """최근 60일 추천의 추천일 가격 → 현재 가격."""
    since = (today - timedelta(days=60)).strftime("%Y-%m-%d")
    picks = [p for p in load_picks() if p["date"] >= since]
    if not picks:
        return "(아직 추천 기록 없음)"
    now_price: dict[str, float | None] = {}
    lines = []
    for p in picks:
        sym = p["symbol"]
        if sym not in now_price:
            now_price[sym] = yahoo_price(sym)
        cur = now_price[sym]
        if cur is None or not p.get("price"):
            lines.append(f"- {p['date']} {p['name']}({sym}) 추천가 {p.get('price')} → 현재가 확인 실패")
            continue
        pct = (cur - p["price"]) / p["price"] * 100
        lines.append(f"- {p['date']} {p['name']}({sym}) {p['price']:,.2f} → {cur:,.2f} ({pct:+.2f}%)")
    return "\n".join(lines)


def take_picks(text: str, today: datetime, save: bool) -> str:
    """브리핑 끝의 '추천기록:' 줄을 떼어 내 추천가와 함께 저장하고, 그 줄을 뺀 본문을 돌려준다."""
    m = PICK_LINE.search(text)
    if not m:
        return text
    body = PICK_LINE.sub("", text).rstrip()
    raw = m.group(1).strip()
    if not save or raw in ("없음", ""):
        return body
    picks = load_picks()
    for item in raw.split(";"):
        if "=" not in item:
            continue
        name, sym = (s.strip() for s in item.split("=", 1))
        if not sym:
            continue
        price = yahoo_price(sym)
        picks.append({"date": today.strftime("%Y-%m-%d"), "name": name, "symbol": sym, "price": price})
        log(f"추천 기록: {name} {sym} {price}")
    PICKS.write_text(json.dumps(picks, ensure_ascii=False, indent=1), encoding="utf-8")
    return body


def yahoo_close_after(symbol: str, day: datetime) -> tuple[str, float] | None:
    """day 이후 첫 거래일 종가 (추천 1주 뒤 가격)."""
    try:
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
               + urllib.parse.quote(symbol) + "?range=6mo&interval=1d")
        res = json.loads(eb.http_get(url))["chart"]["result"][0]
        closes = res["indicators"]["quote"][0]["close"]
        for ts, c in zip(res["timestamp"], closes):
            d = datetime.fromtimestamp(ts, KST)
            if d.date() >= day.date() and c is not None:
                return d.strftime("%Y-%m-%d"), float(c)
    except Exception as e:
        log(f"1주 뒤 시세 확인 실패 {symbol}: {e!r}")
    return None


def review_inputs(today: datetime) -> dict:
    """1주 성과 검토 대상, 판단 검증 대상, 통계."""
    picks = load_picks()
    cut = (today - timedelta(days=7)).strftime("%Y-%m-%d")
    due, meta, now_price = [], [], {}
    for n, p in enumerate(picks):
        if p.get("week") or p["date"] > cut or not p.get("price"):
            continue
        after = yahoo_close_after(p["symbol"], datetime.strptime(p["date"], "%Y-%m-%d") + timedelta(days=7))
        if not after:
            continue
        ret = (after[1] - p["price"]) / p["price"] * 100
        due.append({"i": n, "symbol": p["symbol"], "week_date": after[0], "week_price": after[1], "ret": round(ret, 2)})
    for n, p in enumerate(picks):
        w = p.get("week") or {}
        if w.get("verdict") in ("상승", "기준문제", "일시적") and not w.get("meta") and w["date"] <= cut:
            sym = p["symbol"]
            if sym not in now_price:
                now_price[sym] = yahoo_price(sym)
            cur = now_price[sym]
            if cur:
                meta.append({"i": n, "line": f"- {p['name']}({sym}) {w['date']} 판정 '{w['verdict']} - {w.get('reason', '')}' "
                                             f"| 판정일 {w['price']:,.2f} → 현재 {cur:,.2f} ({(cur - w['price']) / w['price'] * 100:+.2f}%)"})
    due_txt = "\n".join(f"- {picks[d['i']]['date']} {picks[d['i']]['name']}({d['symbol']}) 추천가 {picks[d['i']]['price']:,.2f} → "
                        f"{d['week_date']} {d['week_price']:,.2f} ({d['ret']:+.2f}%)" for d in due) or "(없음)"
    meta_txt = "\n".join(m["line"] for m in meta) or "(없음)"
    # 통계: 지금까지 1주 성과와 판정 정확도 (월요일에는 지난 7일 주간 통계도)
    done = [p["week"] for p in picks if p.get("week")]
    stats = []
    if done:
        up = sum(1 for w in done if w["ret"] > 0)
        stats.append(f"- 누적: 1주 뒤 상승 {up}/{len(done)}건, 평균 {sum(w['ret'] for w in done) / len(done):+.2f}%")
        m = [w["meta"] for w in done if w.get("meta")]
        if m:
            stats.append(f"- 판정 정확도: 맞음 {sum(1 for x in m if x['result'] == '맞음')}/{len(m)}건")
        bad = [w for w in done if w.get("verdict") == "기준문제"]
        if bad:
            stats.append("- 최근 '기준 문제' 판정: " + "; ".join(w.get("reason", "") for w in bad[-5:]))
    if today.weekday() == 0:
        wk = (today - timedelta(days=7)).strftime("%Y-%m-%d")
        last = [w for w in done if w["date"] >= wk]
        stats.append(f"- 오늘은 월요일: 주간 총평 작성. 지난 7일 검토 {len(last)}건, 상승 {sum(1 for w in last if w['ret'] > 0)}건")
    return {"due": due, "meta": meta, "due_txt": due_txt, "meta_txt": meta_txt,
            "stats_txt": "\n".join(stats) or "(아직 검토 기록 없음)"}


def _parse_pairs(raw: str) -> dict[str, tuple[str, str]]:
    out = {}
    for item in raw.split(";"):
        if "=" not in item:
            continue
        sym, rest = (s.strip() for s in item.split("=", 1))
        verdict, _, reason = rest.partition("-")
        out[sym] = (verdict.strip().replace(" ", ""), reason.strip())
    return out


def take_reviews(text: str, today: datetime, rv: dict, save: bool) -> str:
    """'검토기록:'·'판단검증:' 줄을 떼어 내 picks.json에 저장하고, 그 줄을 뺀 본문을 돌려준다."""
    r = REVIEW_LINE.search(text)
    m = META_LINE.search(text)
    body = META_LINE.sub("", REVIEW_LINE.sub("", text)).rstrip()
    if not save or not (rv["due"] or rv["meta"]):
        return body
    picks = load_picks()
    verdicts = _parse_pairs(r.group(1)) if r else {}
    for d in rv["due"]:
        v, why = verdicts.get(d["symbol"], ("미판정", ""))
        if v not in ("상승", "기준문제", "일시적"):
            v = "미판정"
        picks[d["i"]]["week"] = {"date": today.strftime("%Y-%m-%d"), "week_date": d["week_date"],
                                 "price": d["week_price"], "ret": d["ret"], "verdict": v, "reason": why}
        log(f"1주 검토: {d['symbol']} {d['ret']:+.2f}% {v}")
    checks = _parse_pairs(m.group(1)) if m else {}
    for x in rv["meta"]:
        sym = picks[x["i"]]["symbol"]
        if sym in checks and checks[sym][0] in ("맞음", "틀림"):
            picks[x["i"]]["week"]["meta"] = {"date": today.strftime("%Y-%m-%d"), "result": checks[sym][0], "reason": checks[sym][1]}
            log(f"판단 검증: {sym} {checks[sym][0]}")
    PICKS.write_text(json.dumps(picks, ensure_ascii=False, indent=1), encoding="utf-8")
    return body


def strategy_inputs(today: datetime, state: dict) -> tuple[str, str]:
    """선정 기준 신호, (매달 첫 브리핑이면) 초안 모의 포트폴리오 점검."""
    sig = []
    for mk in ("KR", "US"):
        try:
            sig.append(sg.daily_signals(mk))
        except Exception as e:
            log(f"선정 기준 신호 실패 {mk}: {e!r}")
    monthly = ""
    ym = today.strftime("%Y-%m")
    if ym >= DRAFT_START and state.get("draft_month") != ym:
        parts = []
        for mk in ("KR", "US"):
            try:
                parts.append(sg.monthly_draft(mk, today))
            except Exception as e:
                log(f"초안 월간 점검 실패 {mk}: {e!r}")
        if parts:
            monthly = "\n[초안 모의 포트폴리오 (이번 달 첫 브리핑: □초안 기준 월간 점검 작성)]\n" + "\n".join(parts) + "\n"
    return "\n\n".join(sig) or "(신호 계산 실패 - 웹 검색으로 기준을 직접 확인할 것)", monthly


def investor_flows() -> str:
    """네이버 증권: 코스피·코스닥 투자자별 순매수 (억원)."""
    lines = []
    for idx, name in (("KOSPI", "코스피"), ("KOSDAQ", "코스닥")):
        try:
            d = json.loads(eb.http_get(f"https://m.stock.naver.com/api/index/{idx}/trend"))
            day = d.get("bizdate", "")
            lines.append(f"- {name} 순매수({day[4:6]}/{day[6:]}, 억원): 개인 {d['personalValue']} / "
                         f"외국인 {d['foreignValue']} / 기관 {d['institutionalValue']}")
        except Exception as e:
            log(f"투자자별 매매 실패 {name}: {e!r}")
    return "\n".join(lines)


def find_claude() -> str:
    local = Path.home() / ".local" / "bin" / "claude.exe"
    return str(local) if local.exists() else "claude"


def ask_claude(prompt: str) -> str:
    cmd = [find_claude(), "-p", "--output-format", "text",
           "--allowedTools", *ALLOWED_TOOLS, "--disallowedTools", *DISALLOWED_TOOLS]
    proc = subprocess.run(
        cmd, input=prompt, cwd=HERE, capture_output=True, text=True, encoding="utf-8",
        timeout=CLAUDE_TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    out = (proc.stdout or "").strip()
    if proc.returncode != 0 or len(out) < 200:
        raise RuntimeError(f"claude 실패 (code {proc.returncode}): {(proc.stderr or out)[:500]}")
    return out


# ---------------------------------------------------------------- 브리핑


def brief(send_at: str | None, dry_run: bool) -> int:
    try:
        collect_feedback()
    except Exception as e:
        log(f"피드백 수집 실패: {e!r}")

    now = datetime.now(KST)
    stories = eb.group_stories(eb.collect_korea(now))
    cnn = eb.collect_cnn(now)
    quotes = eb.collect_quotes()
    data = eb.build_message(now, quotes, cnn, stories)
    flows = investor_flows()
    if flows:
        data += "\n\n■ 투자자별 순매수 (직전 거래일)\n" + flows
    log(f"자료 수집 완료: 시세 {len(quotes)}개, CNN {len(cnn)}건, 국내 소식 {len(stories)}건")
    chart = None  # 최근 10거래일 꺾은선 그래프 (지수표 아래)
    try:
        chart = mc.build(HISTORY / f"{now:%Y-%m-%d} 시장 추이.png")
    except Exception as e:
        log(f"그래프 만들기 실패: {e!r}")

    state = load_state()
    signals, monthly_block = strategy_inputs(now, state)
    try:
        rv = review_inputs(now)
    except Exception as e:
        log(f"추천 성과 검토 자료 실패: {e!r}")
        rv = {"due": [], "meta": [], "due_txt": "(없음)", "meta_txt": "(없음)", "stats_txt": "(확인 실패)"}
    log(f"선정 기준 신호 {len(signals)}자, 1주 검토 {len(rv['due'])}건, 판단 검증 {len(rv['meta'])}건, "
        f"월간 점검 {'있음' if monthly_block else '없음'}")

    title =f"{now.month}.{now.day}일 아침 경제 브리핑 보고"
    prompt = PROMPT.format(
        profile=PROFILE.read_text(encoding="utf-8") if PROFILE.exists() else "(프로필 없음)",
        signals=signals,
        review_due=rv["due_txt"],
        meta_due=rv["meta_txt"],
        review_stats=rv["stats_txt"],
        monthly_block=monthly_block,
        picks=picks_report(now),
        feedback=read_feedback(),
        history=recent_history(now),
        data=data,
        title=title,
    )
    report = None  # 양식에 맞춘 한글 파일
    try:
        t0 = time.time()
        raw = take_reviews(ask_claude(prompt), now, rv, save=not dry_run)
        raw = take_picks(raw, now, save=not dry_run)
        if monthly_block and not dry_run:
            st = load_state()
            st["draft_month"] = now.strftime("%Y-%m")
            save_state(st)
        lines = raw.strip().splitlines()
        if lines and "브리핑" in lines[0]:
            lines = lines[1:]
        raw = "\n".join([title] + lines)  # 제목은 항상 정해진 형식으로
        text = hr.normalize(raw, quotes)
        log(f"Claude 브리핑 작성 완료 ({time.time() - t0:.0f}초, {len(text)}자)")
        if TEMPLATE.exists():
            try:
                report = hr.build(TEMPLATE, HISTORY / f"{now:%Y-%m-%d} 아침 경제 브리핑 보고.hwpx",
                                  raw, quotes, chart)
            except Exception as e:
                log(f"한글 파일 만들기 실패: {e!r}")
        else:
            log(f"양식 파일 없음: {TEMPLATE}")
    except Exception as e:
        log(f"Claude 실패 → 기본 브리핑으로 대체: {e!r}")
        text = data + "\n\n(오늘은 링의 제안을 만들지 못해 기본 브리핑만 보냅니다.)"

    if dry_run:
        print(text)
        if report:
            print(f"\n[한글 파일] {report}")
        if chart:
            print(f"[그래프] {chart}")
        return 0

    HISTORY.mkdir(parents=True, exist_ok=True)
    (HISTORY / f"{now:%Y-%m-%d}.md").write_text(text, encoding="utf-8")
    if send_at:
        eb.wait_until(send_at)
    send(text + "\n\n피드백은 이 메시지에 답장으로 보내주세요. 다음 브리핑에 반영할게요.")
    if chart:
        try:
            send_file(chart, caption="최근 10거래일 추이", method="sendPhoto")
        except Exception as e:
            log(f"그래프 전송 실패: {e!r}")
    if report:
        try:
            send_document(report, caption="보고서 양식 (한글 파일)")
        except Exception as e:
            log(f"한글 파일 전송 실패: {e!r}")
    log("전송 완료")
    return 0


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    cmd = args[0] if args and not args[0].startswith("-") else "brief"
    try:
        if cmd == "feedback":
            collect_feedback()
            return 0
        send_at = args[args.index("--send-at") + 1] if "--send-at" in args else None
        return brief(send_at, "--dry-run" in args)
    except Exception:
        log("오류:\n" + traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
