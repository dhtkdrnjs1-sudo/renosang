"""매일 오후 6시(KST) 국방·사이버 관련 주요 뉴스 2~3개를 텔레그램으로 보내는 봇.

- 수집: 키워드마다 네이버 뉴스 검색(오늘 날짜) + 구글 뉴스 RSS(오늘 KST만)
- 걸러내기: 제목·요약에 키워드가 실제로 들어간 기사만 남긴다
- 묶기: 비슷한 제목끼리 묶고, 많은 언론사가 다룬 기사일수록 높은 점수
- 선정: 점수순으로 고르되 한 키워드에서는 1건만 골라 여러 분야가 섞이게 한다

외부 라이브러리 없이 표준 라이브러리만 사용한다.
환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, (선택) REPORTER_NAME
사용법: python news_bot.py            # 텔레그램 전송
        python news_bot.py --dry-run  # 전송 없이 결과만 출력
"""

from __future__ import annotations

import html
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

KST = timezone(timedelta(hours=9))

# 조사할 키워드
KEYWORDS = [
    "스마트부대",
    "국방실험사업",
    "중국산 화상회의장비",
    "TMMR",
    "국방 5G망",
    "국방광대역통합망",
    "고속상황전파체계",
    "안보폰",
    "국방사이버",
    "침해사고",
    "해킹",
    "사이버국방학과",
    "전자기전",
    "GPS 교란",
    "장병e음",
    "국방 정보체계",
    "국방소프트웨어",
    "국방 상호운용성",
]

# 보고 첫 줄 "언론보도 확인 담당 ㅇㅇㅇ 입니다."에 들어갈 담당자 이름.
# 환경변수 REPORTER_NAME으로 바꿀 수 있다.
REPORTER_NAME = os.environ.get("REPORTER_NAME") or "ㅇㅇㅇ"

MAX_ITEMS = 3

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

# 네이버 결과에서 기사 링크가 아닌 도메인
NAVER_SKIP_HOSTS = ("naver.com", "naver.net", "navercorp.com")


@dataclass
class Article:
    title: str
    url: str
    source: str  # 언론사 이름 또는 도메인
    keyword: str
    origin: str  # "naver" | "google"
    summary: str = ""


@dataclass
class Cluster:
    articles: list[Article] = field(default_factory=list)

    @property
    def outlets(self) -> set[str]:
        return {a.source for a in self.articles}

    @property
    def origins(self) -> set[str]:
        return {a.origin for a in self.articles}

    @property
    def keyword(self) -> str:
        # 가장 많은 기사가 걸린 키워드, 같으면 KEYWORDS 순서가 앞인 것
        counts: dict[str, int] = {}
        for a in self.articles:
            counts[a.keyword] = counts.get(a.keyword, 0) + 1
        return min(counts, key=lambda k: (-counts[k], KEYWORDS.index(k)))

    @property
    def score(self) -> float:
        # 다룬 언론사 수 + 네이버/구글 양쪽에 모두 나오면 가산점
        return len(self.outlets) + (1.5 if len(self.origins) == 2 else 0)

    @property
    def representative(self) -> Article:
        # 언론사 원문 링크가 있는 네이버 기사를 우선, 그중 제목이 "..."로 잘리지 않은 것
        def rank(a: Article) -> tuple[int, int]:
            truncated = a.title.rstrip().endswith(("...", "…"))
            return (0 if a.origin == "naver" else 1, 1 if truncated else 0)

        return min(self.articles, key=rank)


# ---------------------------------------------------------------- 수집


def http_get(url: str, timeout: int = 20, retries: int = 3) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                return resp.read().decode(charset, errors="replace")
        except urllib.error.HTTPError as e:
            # 요청이 많다(429)거나 서버 오류면 잠시 쉬었다가 다시 시도
            if e.code in (429, 500, 502, 503) and attempt < retries - 1:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("unreachable")


def clean_text(s: str) -> str:
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = s.replace("\xa0", " ")
    s = re.sub(r"\s*새 창 열림\s*$", "", s)
    return re.sub(r"\s+", " ", s).strip()


def host_of(url: str) -> str:
    host = urllib.parse.urlparse(url).hostname or ""
    return host.removeprefix("www.")


def fetch_naver(keyword: str, today: datetime) -> list[Article]:
    """네이버 뉴스 검색 결과(오늘 날짜)에서 기사 제목/링크/요약을 뽑는다."""
    day = today.strftime("%Y.%m.%d")
    params = {
        "where": "news",
        # 따옴표 없이 검색해 띄어쓰기 변형도 받고, mentions()로 다시 거른다
        "query": keyword,
        "sort": "0",  # 관련도순
        "pd": "3",
        "ds": day,
        "de": day,
    }
    url = "https://search.naver.com/search.naver?" + urllib.parse.urlencode(params)
    page = http_get(url)

    # 같은 링크가 제목 → 요약 순으로 두 번 나온다.
    texts: dict[str, list[str]] = {}
    order: list[str] = []
    for m in re.finditer(r'<a [^>]*href="(https?://[^"]+)"[^>]*>(.*?)</a>', page, re.S):
        link = html.unescape(m.group(1))
        host = host_of(link)
        if not host or any(host == h or host.endswith("." + h) for h in NAVER_SKIP_HOSTS):
            continue
        text = clean_text(m.group(2))
        if len(text) < 8:
            continue
        if link not in texts:
            texts[link] = []
            order.append(link)
        texts[link].append(text)

    return [
        Article(title=texts[link][0], url=link, source=host_of(link), keyword=keyword,
                origin="naver", summary=texts[link][1] if len(texts[link]) > 1 else "")
        for link in order
    ]


def fetch_google(keyword: str, today: datetime) -> list[Article]:
    """구글 뉴스 RSS에서 오늘(KST) 발행된 기사만 뽑는다."""
    q = urllib.parse.quote(f"{keyword} when:1d")
    url = f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    root = ET.fromstring(http_get(url))

    articles = []
    for item in root.iter("item"):
        title = clean_text(item.findtext("title", ""))
        link = item.findtext("link", "")
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        try:
            published = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(KST)
        except (TypeError, ValueError):
            continue
        if published.date() != today.date():
            continue
        # 구글 제목 끝의 " - 언론사" 제거
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)].strip()
        articles.append(
            Article(title=title, url=link, source=source or host_of(link),
                    keyword=keyword, origin="google")
        )
    return articles


def mentions(article: Article, keyword: str) -> bool:
    text = (article.title + " " + article.summary).replace(" ", "").lower()
    return keyword.replace(" ", "").lower() in text


def collect(today: datetime) -> list[Article]:
    articles: list[Article] = []
    for kw in KEYWORDS:
        for fetch in (fetch_naver, fetch_google):
            try:
                got = [a for a in fetch(kw, today) if mentions(a, kw)]
                print(f"[{fetch.__name__}] {kw}: {len(got)}건", file=sys.stderr)
                articles.extend(got)
            except Exception as e:  # 한쪽이 실패해도 다른 쪽으로 계속
                print(f"[{fetch.__name__}] {kw}: 실패 ({e})", file=sys.stderr)
            time.sleep(0.5)  # 검색 서버에 부담을 주지 않도록
    return articles


# ---------------------------------------------------------------- 묶기/선정


def bigrams(s: str) -> set[str]:
    s = re.sub(r"[^0-9A-Za-z가-힣]", "", s.lower())
    return {s[i : i + 2] for i in range(len(s) - 1)}


def similar(a: str, b: str, threshold: float = 0.35) -> bool:
    x, y = bigrams(a), bigrams(b)
    if not x or not y:
        return False
    return len(x & y) / min(len(x), len(y)) >= threshold


def cluster_articles(articles: list[Article]) -> list[Cluster]:
    """키워드와 상관없이 같은 소식(제목이 비슷한 기사)끼리 묶는다."""
    clusters: list[Cluster] = []
    for art in articles:
        for c in clusters:
            if any(similar(art.title, other.title) for other in c.articles):
                c.articles.append(art)
                break
        else:
            clusters.append(Cluster(articles=[art]))
    return clusters


def select_top(clusters: list[Cluster]) -> list[Cluster]:
    """점수순으로 최대 3건. 한 키워드에서는 1건만 고른다."""
    chosen: list[Cluster] = []
    used_keywords: set[str] = set()
    for c in sorted(clusters, key=lambda c: -c.score):
        if len(chosen) >= MAX_ITEMS:
            break
        if c.keyword in used_keywords:
            continue
        chosen.append(c)
        used_keywords.add(c.keyword)
    return chosen


# ---------------------------------------------------------------- 텔레그램


def top_keyword(articles: list[Article]) -> str:
    """검색된 기사 중 가장 많이 나온 키워드. 같은 수가 여럿이면 무작위로 하나."""
    counts: dict[str, int] = {}
    for a in articles:
        counts[a.keyword] = counts.get(a.keyword, 0) + 1
    best = max(counts.values())
    return random.choice([k for k, n in counts.items() if n == best])


def build_message(today: datetime, articles: list[Article], chosen: list[Cluster]) -> str:
    """언론보도 확인 보고 양식(일반 텍스트)으로 만든다."""
    # 날짜는 실행하는 날(KST) 기준으로 자동으로 들어간다.
    date_label = f"{today.month}월 {today.day}일"
    lines = [f"{date_label} 언론보도 확인 담당 {REPORTER_NAME} 입니다.", ""]

    if not chosen:
        lines.append(f"{date_label} 언론보도 내용 확인 결과 특이사항 없습니다.")
        lines.append("")
    else:
        lines.append(
            f"{date_label} 언론보도 내용 확인 결과 {top_keyword(articles)} 등 "
            f"{len(chosen)}건 확인되었습니다."
        )
        lines.append("")
        for i, c in enumerate(chosen, 1):
            rep = c.representative
            lines.append(f"{i}. ({c.keyword}) {rep.title}")
            lines.append(f"     {rep.url}")
            lines.append("")

    lines.append("오늘 하루도 수고 많이 하셨습니다.")
    lines.append("이상입니다.")
    return "\n".join(lines)


def send_telegram(text: str) -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat_id = os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode(
        {"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}
    ).encode()
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage", data=data
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        body = json.loads(resp.read())
    if not body.get("ok"):
        raise RuntimeError(f"텔레그램 전송 실패: {body.get('description')}")


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    today = datetime.now(KST)
    articles = collect(today)
    chosen = select_top(cluster_articles(articles))
    message = build_message(today, articles, chosen)

    if dry_run:
        print(message)
        return 0

    send_telegram(message)
    print(f"전송 완료: {len(chosen)}건", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
