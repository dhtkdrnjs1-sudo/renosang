"""링의 아침 경제 브리핑 (PC에서 실행, Claude Code가 정리·제안 작성).

흐름 (매일 아침, 작업 스케줄러가 실행):
1. 텔레그램에 사용자가 보낸 피드백(답장)을 모은다
2. economy_brief.py로 시세·CNN·국내 경제 뉴스를 모은다
3. `claude -p`(Claude Code, 사용자의 구독)에게 자료 + 투자 프로필 + 지금까지의 피드백 + 최근 제안을 주고
   "내용 정리 + 링의 자산 증식 제안"이 담긴 브리핑을 쓰게 한다
4. 9시 정각에 텔레그램으로 보내고, 보낸 브리핑은 기록으로 남긴다 (다음 날 제안의 연속성)

Claude가 실패하면 규칙 기반 브리핑(economy_brief.build_message)을 대신 보낸다.

개인 정보(투자 프로필, 피드백, 브리핑 기록)는 `개인/` 폴더에만 저장되고 저장소에 올라가지 않는다.
- 개인/profile.md      : 투자 프로필 (나이대, 자산 구성, 투자 가능 금액, 성향, 목표)
- 개인/feedback.jsonl  : 텔레그램으로 받은 피드백 (한 줄에 하나)
- 개인/history/날짜.md : 보낸 브리핑
- 개인/state.json      : 텔레그램 updates offset
- 개인/briefing.log    : 실행 기록

환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID (사용자 환경변수)
사용법: python ring_briefing.py brief [--send-at 09:00] [--dry-run]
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
from news_bot import KST  # noqa: E402

PRIVATE = HERE / "개인"
PROFILE = PRIVATE / "profile.md"
FEEDBACK = PRIVATE / "feedback.jsonl"
HISTORY = PRIVATE / "history"
STATE = PRIVATE / "state.json"
LOG = PRIVATE / "briefing.log"
PICKS = PRIVATE / "picks.json"      # 링이 추천한 종목과 추천일 가격 (성과 추적용)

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
매일 아침 9시 텔레그램으로 경제 브리핑을 보낸다. 뉴스 요약이 아니라, 주인이 오늘 무엇을 하면 돈이 되는지를 고민해서 써라.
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

[사용자 피드백 (지금까지 전부, 오래된 순) - 반드시 반영. 최근 피드백이 우선]
{feedback}

[최근 보낸 브리핑 (제안의 연속성 유지, 같은 말 반복 금지)]
{history}

[오늘 수집한 자료 (시세·CNN 번역·국내 경제지)]
{data}

[작성 형식] 전체 3500자 이내, 아래 순서·제목 그대로
{date_label} 링의 아침 경제 브리핑입니다.

■ 시장 한눈에
(자료의 시세를 그대로, 한 줄에 하나. 숫자 바꾸지 말 것)

■ 오늘의 흐름
(밤사이 미국 시장, 국내 시장, 환율·금리에서 무슨 일이 있었고 왜 그런지 3~5줄로 정리)

■ 꼭 알아야 할 뉴스
(해외 2~3개 + 국내 3~4개. 각 1~2줄 요약 + 원문 링크 줄바꿈. 자료에 있는 링크만 사용.
 국내 뉴스는 제목만 있으니 제목 이상으로 사실을 지어내지 말 것. 예: "송금하라"(요구)를 "송금됐다"(완료)로 바꾸지 말 것)

■ 링의 자산 증식 제안
(이 부분이 핵심. 목표·위험 성향·투자 가능 금액은 위 투자 프로필 기준으로 맞출 것)
- 오늘 관심 가질 종목/ETF/업종 1~3개: 왜 지금인지(오늘 뉴스·시세 근거), 어떤 식으로 접근할지(분할매수, 비중 등), 주의할 위험
- 필요하면 재테크 팁 1개 (IRP·ISA·연금저축 절세, 예금 활용, 환율 대응 등). 매일 같은 팁 반복 금지
- 추천 성과 점검: 위 성과 자료로 지난 추천이 맞았는지 틀렸는지 솔직하게, 계속 들고 갈지/정리할지 의견 (있을 때만)
- 피드백이 있었다면 "지난 피드백 반영: …" 한 줄
- 근거 없는 확정 표현("무조건 오른다") 금지. 대신 뻔한 면책 문구로 채우지 말고 구체적으로.
- 유료 정보·서비스(예산은 투자 프로필 기준)가 있으면 수익에 확실히 도움이 된다고 판단될 때만 "링의 요청: …" 한 줄로 제안

피드백은 이 메시지에 답장으로 보내주세요. 다음 브리핑에 반영할게요.

[맨 마지막 줄 - 기록용, 주인에게는 보이지 않게 잘라냄]
오늘 새로 추천한 종목/ETF를 Yahoo Finance 기호로 한 줄에 적어라 (국내 코스피 .KS, 코스닥 .KQ, 미국은 기호 그대로).
형식: 추천기록: 이름=기호; 이름=기호      (새 추천이 없으면: 추천기록: 없음)
"""

PICK_LINE = re.compile(r"^\s*추천기록\s*:\s*(.*)$", re.M)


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

    wd = "월화수목금토일"[now.weekday()]
    prompt = PROMPT.format(
        profile=PROFILE.read_text(encoding="utf-8") if PROFILE.exists() else "(프로필 없음)",
        picks=picks_report(now),
        feedback=read_feedback(),
        history=recent_history(now),
        data=data,
        date_label=f"{now.month}월 {now.day}일({wd})",
    )
    try:
        t0 = time.time()
        text = take_picks(ask_claude(prompt), now, save=not dry_run)
        log(f"Claude 브리핑 작성 완료 ({time.time() - t0:.0f}초, {len(text)}자)")
    except Exception as e:
        log(f"Claude 실패 → 기본 브리핑으로 대체: {e!r}")
        text = data + "\n\n(오늘은 링의 제안을 만들지 못해 기본 브리핑만 보냅니다.)"

    if dry_run:
        print(text)
        return 0

    HISTORY.mkdir(parents=True, exist_ok=True)
    (HISTORY / f"{now:%Y-%m-%d}.md").write_text(text, encoding="utf-8")
    if send_at:
        eb.wait_until(send_at)
    send(text)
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
