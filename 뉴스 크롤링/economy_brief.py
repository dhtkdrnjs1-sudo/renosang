"""링의 아침 경제 브리핑: 매일 아침 9시(KST) 텔레그램으로 보내는 자산관리용 경제 소식.

링이 비서이자 자산매니저로서, 아침에 꼭 알아야 할 경제 상황을 한 번에 정리한다.
1. 시장 한눈에: 국내외 주가지수, 환율, 금리, 유가, 금, 비트코인 (직전 거래일 종가와 등락률)
2. 링의 체크: 크게 움직인 지표만 골라 짚어 줌
3. 해외 경제 (CNN): CNN Business 주요 기사를 한국어로 번역
4. 국내 경제: 주요 경제 언론사(한국경제, 매일경제, 서울경제, 머니투데이, 파이낸셜뉴스, 연합뉴스)가
   지난 24시간 동안 많이 다룬 소식 순. [증시] [부동산] 같은 분야 표시
5. 오늘의 경제 키워드: 국내 경제 기사에 자주 나온 단어

API 키 없이 동작한다 (Yahoo Finance 시세, CNN 웹페이지, 언론사 RSS, 구글 뉴스 RSS, 구글 번역).
외부 라이브러리 없이 표준 라이브러리만 사용한다.
환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
사용법: python economy_brief.py                    # 바로 전송
        python economy_brief.py --dry-run          # 전송 없이 결과만 출력
        python economy_brief.py --send-at 09:00    # 모은 뒤 9시(KST)까지 기다렸다가 전송
"""

from __future__ import annotations

import html
import json
import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime

from news_bot import KST, clean_text, http_get, send_telegram, similar

TELEGRAM_LIMIT = 4000

# ---------------------------------------------------------------- 설정

# (표시 이름, Yahoo 기호, 단위, 소수 자리, "크게 움직였다"로 볼 등락률 %)
MARKETS = [
    ("코스피", "^KS11", "", 2, 1.5),
    ("코스닥", "^KQ11", "", 2, 1.5),
    ("S&P500", "^GSPC", "", 2, 1.5),
    ("나스닥", "^IXIC", "", 2, 1.5),
    ("다우", "^DJI", "", 2, 1.5),
    ("원/달러", "KRW=X", "원", 2, 0.7),
    ("미 국채 10년", "^TNX", "%", 3, 2.0),
    ("WTI 유가", "CL=F", "달러", 2, 3.0),
    ("금", "GC=F", "달러", 1, 2.0),
    ("비트코인", "BTC-USD", "달러", 0, 5.0),
]

# CNN: RSS는 2018년에 멈춰서 섹션 페이지에서 기사 링크를 뽑는다. 페이지에 나온 순서 = 편집 비중.
CNN_PAGES = ["https://edition.cnn.com/business", "https://edition.cnn.com/markets",
             "https://edition.cnn.com/economy"]
# 경제·시장 섹션을 먼저, 그다음 일반 비즈니스·기술 순으로 고른다
CNN_SECTIONS = ("economy", "markets", "investing", "business", "tech")
CNN_TOP = 5

# 국내 경제 언론사: 경제 섹션 RSS가 있으면 RSS, 없으면 구글 뉴스 "site:" 검색
KR_FEEDS = [
    ("매일경제", "https://www.mk.co.kr/rss/30100041/"),   # 경제
    ("매일경제", "https://www.mk.co.kr/rss/50200011/"),   # 증권
    ("매일경제", "https://www.mk.co.kr/rss/50300009/"),   # 부동산
    ("서울경제", "https://www.sedaily.com/rss/economy"),
    ("서울경제", "https://www.sedaily.com/rss/finance"),
    ("파이낸셜뉴스", "https://www.fnnews.com/rss/r20/fn_realnews_economy.xml"),
    ("연합뉴스", "https://www.yna.co.kr/rss/economy.xml"),
    ("연합뉴스", "https://www.yna.co.kr/rss/market.xml"),
]
KR_GOOGLE_SITES = [("한국경제", "hankyung.com"), ("머니투데이", "mt.co.kr")]
KR_TOP = 7

# 분야 표시: 제목에 이 단어가 있으면 해당 분야 (앞에 있는 분야 우선)
CATEGORIES = [
    ("코인", ["비트코인", "가상자산", "코인", "가상화폐", "이더리움", "스테이블"]),
    ("환율·금리", ["환율", "원·달러", "원달러", "강달러", "약달러", "달러화", "금리", "기준금리", "국채", "채권", "한은", "연준", "Fed", "FOMC"]),
    ("증시", ["코스피", "코스닥", "증시", "주가", "상장", "공모", "ETF", "증권", "외국인", "개미", "배당", "공매도", "나스닥", "S&P"]),
    ("부동산", ["부동산", "아파트", "집값", "분양", "전세", "월세", "청약", "재건축", "주택", "대출", "DSR", "LTV"]),
    ("물가·경기", ["물가", "CPI", "인플레", "경기", "성장률", "GDP", "수출", "무역", "경상", "고용", "실업"]),
    ("정책·세금", ["세금", "세제", "과세", "정부", "기재부", "금융위", "금감원", "예산", "규제", "관세"]),
]

STOPWORDS = {
    "기자", "뉴스", "사진", "종합", "단독", "속보", "오늘", "어제", "내일", "올해", "지난해", "내년",
    "관련", "대한", "위한", "통해", "대해", "이번", "지난", "현재", "가운데", "이후", "이상", "이하",
    "우리", "한국", "국내", "등을", "등의", "것으로", "것이", "그러나", "하지만", "또한", "위해", "따라",
    "추진", "강화", "확대", "개최", "발표", "진행", "예정", "전망", "최대", "최고", "역대", "만에",
    "억원", "조원", "만원", "달러", "추가", "지원", "서울", "정부", "대통령", "포토", "영상", "인터뷰", "칼럼", "사설", "게시판",
}
JOSA = sorted(
    ["으로써", "에서는", "에게서", "으로는", "이라고", "에서", "에게", "으로", "까지", "부터",
     "보다", "처럼", "이나", "라고", "하고", "과의", "와의", "은", "는", "이", "가", "을", "를",
     "의", "에", "로", "와", "과", "도", "만"],
    key=len, reverse=True,
)


# ---------------------------------------------------------------- 시세


@dataclass
class Quote:
    name: str
    price: float
    change_pct: float
    unit: str
    digits: int
    alert: float


def fetch_quote(name: str, symbol: str, unit: str, digits: int, alert: float) -> Quote | None:
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?range=10d&interval=1d")
    data = json.loads(http_get(url))
    res = data["chart"]["result"][0]
    closes = [c for c in res["indicators"]["quote"][0]["close"] if c is not None]
    price = res["meta"].get("regularMarketPrice") or closes[-1]
    if len(closes) < 2:
        return None
    prev = closes[-2]  # 마지막 막대 = 최근 거래일, 그 앞 = 직전 거래일 종가
    if not prev:
        return None
    return Quote(name, price, (price - prev) / prev * 100, unit, digits, alert)


def collect_quotes() -> list[Quote]:
    out = []
    for m in MARKETS:
        try:
            q = fetch_quote(*m)
            if q:
                out.append(q)
        except Exception as e:
            print(f"[시세] {m[0]}: 실패 ({e})", file=sys.stderr)
        time.sleep(0.3)
    return out


def fmt_quote(q: Quote) -> str:
    arrow = "▲" if q.change_pct > 0.005 else ("▼" if q.change_pct < -0.005 else "-")
    price = f"{q.price:,.{q.digits}f}{q.unit}"
    return f"- {q.name} {price} ({arrow}{abs(q.change_pct):.2f}%)"


def ring_checks(quotes: list[Quote]) -> list[str]:
    """크게 움직인 지표만 짚는다. 판단은 사용자 몫이라 사실만 쓴다."""
    notes = []
    for q in quotes:
        if abs(q.change_pct) < q.alert:
            continue
        move = "급등" if q.change_pct > 0 else "급락"
        if q.name == "원/달러":
            move = "원화 약세(환율 상승)" if q.change_pct > 0 else "원화 강세(환율 하락)"
        if q.name == "미 국채 10년":
            move = "금리 급등" if q.change_pct > 0 else "금리 급락"
        notes.append(f"- {q.name} {q.change_pct:+.2f}% {move}")
    return notes


# ---------------------------------------------------------------- 번역


def translate(text: str) -> str:
    """구글 번역(키 없는 공개 주소)으로 영어 → 한국어. 실패하면 원문 그대로."""
    if not text:
        return text
    try:
        url = ("https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=ko&dt=t&q="
               + urllib.parse.quote(text))
        data = json.loads(http_get(url))
        return "".join(seg[0] for seg in data[0] if seg and seg[0]).strip() or text
    except Exception as e:
        print(f"[번역] 실패 ({e})", file=sys.stderr)
        return text


# ---------------------------------------------------------------- CNN


@dataclass
class CnnStory:
    title: str
    summary: str
    url: str


def meta(page: str, name: str) -> str:
    m = re.search(r'<meta[^>]*(?:name|property)="' + re.escape(name) + r'"[^>]*content="([^"]*)"', page)
    return html.unescape(m.group(1)).strip() if m else ""


def collect_cnn(now: datetime) -> list[CnnStory]:
    since = now - timedelta(hours=30)
    links: list[str] = []
    for page_url in CNN_PAGES:
        try:
            page = http_get(page_url)
        except Exception as e:
            print(f"[CNN] {page_url}: 실패 ({e})", file=sys.stderr)
            continue
        pat = r'href="(/(\d{4})/(\d{2})/(\d{2})/(' + "|".join(CNN_SECTIONS) + r')/(?!video/)[^"#?]+)"'
        for m in re.finditer(pat, page):
            path = m.group(1)
            day = datetime(int(m.group(2)), int(m.group(3)), int(m.group(4)), tzinfo=KST)
            if path.endswith("-spc") or "/video/" in path:  # -spc = 광고성 협찬 기사
                continue
            if day.date() >= (since - timedelta(days=1)).date() and path not in links:
                links.append(path)
    order = {s: i for i, s in enumerate(CNN_SECTIONS)}
    links.sort(key=lambda p: order[p.split("/")[4]])  # 섹션 우선순위 (같은 섹션 안에서는 페이지 순서)

    stories: list[CnnStory] = []
    for path in links:
        if len(stories) >= CNN_TOP:
            break
        url = "https://edition.cnn.com" + path
        try:
            page = http_get(url)
        except Exception as e:
            print(f"[CNN] {url}: 실패 ({e})", file=sys.stderr)
            continue
        m = re.search(r'"datePublished":"([^"]+)"', page)
        if m:
            try:
                published = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
                if published < since:
                    continue
            except ValueError:
                pass
        t = re.search(r"<title>([^<]*)</title>", page)
        title = html.unescape(t.group(1)).split(" | ")[0].strip() if t else meta(page, "og:title")
        if not title:
            continue
        stories.append(CnnStory(translate(title), translate(meta(page, "og:description")), url))
        time.sleep(0.3)
    print(f"[CNN] {len(stories)}건", file=sys.stderr)
    return stories


# ---------------------------------------------------------------- 국내 경제


@dataclass
class KrArticle:
    title: str
    url: str
    outlet: str


@dataclass
class Story:
    articles: list[KrArticle] = field(default_factory=list)

    @property
    def outlets(self) -> set[str]:
        return {a.outlet for a in self.articles}

    @property
    def title(self) -> str:
        # 말머리를 뺀 제목 중 잘리지 않은 것
        return min((a.title for a in self.articles), key=lambda t: (t.endswith(("...", "…")), len(t)))

    @property
    def url(self) -> str:
        direct = [a.url for a in self.articles if "news.google.com" not in a.url]
        return direct[0] if direct else self.articles[0].url

    @property
    def category(self) -> str:
        text = " ".join(a.title for a in self.articles)
        for name, words in CATEGORIES:
            if any(w in text for w in words):
                return name
        return "경제"


def parse_rss(xml_text: str):
    root = ET.fromstring(xml_text)
    for item in root.iter("item"):
        title = clean_text(item.findtext("title", ""))
        link = (item.findtext("link", "") or "").strip()
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(KST)
        except (TypeError, ValueError):
            published = None
        src = item.find("source")
        yield title, link, published, (src.text or "").strip() if src is not None else ""


def collect_korea(now: datetime) -> list[KrArticle]:
    since = now - timedelta(hours=24)
    out: list[KrArticle] = []

    def add(outlet: str, title: str, link: str, published):
        if published is not None and published < since:
            return
        title = re.sub(r"^\s*(\[[^\]]{1,12}\]\s*)+", "", title).strip()  # [단독] 같은 말머리
        if len(title) >= 8:
            out.append(KrArticle(title, link, outlet))

    for outlet, url in KR_FEEDS:
        try:
            n0 = len(out)
            for title, link, published, _ in parse_rss(http_get(url)):
                add(outlet, title, link, published)
            print(f"[국내] {outlet} {url}: {len(out) - n0}건", file=sys.stderr)
        except Exception as e:
            print(f"[국내] {outlet} {url}: 실패 ({e})", file=sys.stderr)
        time.sleep(0.3)

    for outlet, site in KR_GOOGLE_SITES:
        url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(f"site:{site} when:1d")
               + "&hl=ko&gl=KR&ceid=KR:ko")
        try:
            n0 = len(out)
            for title, link, published, source in parse_rss(http_get(url)):
                if source and title.endswith(" - " + source):
                    title = title[: -len(" - " + source)]
                add(outlet, title, link, published)
            print(f"[국내] {outlet} (구글): {len(out) - n0}건", file=sys.stderr)
        except Exception as e:
            print(f"[국내] {outlet} (구글): 실패 ({e})", file=sys.stderr)
        time.sleep(0.5)

    # 같은 링크·제목 중복 제거
    seen, unique = set(), []
    for a in out:
        key = (a.outlet, a.title)
        if key not in seen and a.url not in seen:
            seen.update([key, a.url])
            unique.append(a)
    return unique


def group_stories(articles: list[KrArticle]) -> list[Story]:
    stories: list[Story] = []
    for a in articles:
        for s in stories:
            if any(similar(a.title, b.title, 0.35) for b in s.articles):
                s.articles.append(a)
                break
        else:
            stories.append(Story([a]))
    return stories


def top_stories(stories: list[Story]) -> list[Story]:
    """여러 언론사가 다룬 소식 순. 한 분야에서 최대 3건, 경제와 무관해 보이는 '경제'(분류 없음)는 뒤로."""
    ranked = sorted(stories, key=lambda s: (-len(s.outlets), s.category == "경제", -len(s.articles)))
    chosen, per_cat = [], Counter()
    for s in ranked:
        if len(chosen) >= KR_TOP:
            break
        if per_cat[s.category] >= 3:
            continue
        chosen.append(s)
        per_cat[s.category] += 1
    return chosen


def strip_josa(word: str) -> str:
    for j in JOSA:
        if word.endswith(j) and len(word) - len(j) >= 2:
            return word[: -len(j)]
    return word


def top_words(stories: list[Story], n: int = 10) -> list[tuple[str, int]]:
    """여러 언론사가 다룬 소식일수록 크게 쳐서 자주 나온 단어를 뽑는다."""
    counter: Counter = Counter()
    for s in stories:
        words = set()
        for a in s.articles:
            for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", a.title):
                w = strip_josa(w)
                if len(w) < 2 or w.isdigit() or w in STOPWORDS:
                    continue
                if re.search(r"(한|된|했|하는|되는|하며|하고|했다|된다|한다|이다|있다|없다)$", w):
                    continue
                words.add(w)
        for w in words:
            counter[w] += len(s.outlets)
    return counter.most_common(n)


# ---------------------------------------------------------------- 메시지


def build_message(now: datetime, quotes: list[Quote], cnn: list[CnnStory],
                  stories: list[Story]) -> str:
    wd = "월화수목금토일"[now.weekday()]
    lines = [f"{now.month}월 {now.day}일({wd}) 링의 아침 경제 브리핑입니다.", ""]

    if quotes:
        lines.append("■ 시장 한눈에 (직전 거래일 대비)")
        lines += [fmt_quote(q) for q in quotes]
        lines.append("")
        checks = ring_checks(quotes)
        lines.append("■ 링의 체크")
        lines += checks or ["- 크게 움직인 지표는 없습니다."]
        lines.append("")

    if cnn:
        lines.append("■ 해외 경제 (CNN)")
        for i, s in enumerate(cnn, 1):
            lines.append(f"{i}. {s.title}")
            if s.summary:
                summary = s.summary if len(s.summary) <= 110 else s.summary[:108] + "…"
                lines.append(f"   {summary}")
            lines.append(f"   {s.url}")
        lines.append("")

    top = top_stories(stories)
    if top:
        lines.append("■ 국내 경제 주요 소식 (여러 언론사가 다룬 순)")
        for i, s in enumerate(top, 1):
            lines.append(f"{i}. [{s.category}] {s.title} - {len(s.outlets)}곳")
            lines.append(f"   {s.url}")
        lines.append("")

    words = top_words(stories)
    if words:
        lines.append("■ 오늘의 경제 키워드")
        lines.append(", ".join(w for w, _ in words))
        lines.append("")

    lines += ["※ 시세는 Yahoo Finance 기준이며, 투자 판단은 본인 몫입니다.",
              "오늘도 좋은 하루 보내세요. 링이었습니다."]
    return "\n".join(lines)


def split_message(text: str) -> list[str]:
    parts, cur = [], ""
    for block in text.split("\n\n"):
        piece = block if not cur else cur + "\n\n" + block
        if len(piece) <= TELEGRAM_LIMIT:
            cur = piece
        else:
            if cur:
                parts.append(cur)
            cur = block[:TELEGRAM_LIMIT]
    if cur:
        parts.append(cur)
    return parts


def wait_until(hhmm: str) -> None:
    h, m = map(int, hhmm.split(":"))
    now = datetime.now(KST)
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target > now:
        secs = (target - now).total_seconds()
        print(f"{hhmm}까지 {secs / 60:.0f}분 기다린 뒤 전송합니다.", file=sys.stderr)
        time.sleep(secs)


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    send_at = sys.argv[sys.argv.index("--send-at") + 1] if "--send-at" in sys.argv else None
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    now = datetime.now(KST)
    stories = group_stories(collect_korea(now))
    cnn = collect_cnn(now)
    if send_at:
        wait_until(send_at)
    # 시세는 보내기 직전에 받아 최신 값으로 (미국 장 마감 반영)
    quotes = collect_quotes()
    message = build_message(datetime.now(KST), quotes, cnn, stories)

    if dry_run:
        print(message)
        return 0
    for part in split_message(message):
        send_telegram(part)
    print("전송 완료", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
