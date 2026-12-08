"""매일 아침 9시(KST) 전날 국방·사이버 뉴스를 종합 분석해 텔레그램으로 보내는 봇.

저녁 6시 봇(news_bot.py)이 그날의 주요 기사 2~3개를 골라 보낸다면,
이 봇은 전날 하루치 기사 전체를 모아 아래 내용을 정리한다.
- 한눈에 보기: 전체 기사 수(전일 대비), 보도한 언론사 수, 가장 많이 보도된 키워드
- 키워드별 기사 수와 전일 대비 증감
- 주요 이슈 Top 5: 많은 언론사가 다룬 소식 순
- 함께 많이 나온 단어: 기사 제목·요약에 자주 나온 단어
- 많이 보도한 언론사

수집 방법·키워드·기사 묶는 방법은 news_bot.py와 같다.
외부 라이브러리 없이 표준 라이브러리만 사용한다.
환경변수: TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, (선택) REPORTER_NAME
사용법: python morning_brief.py                    # 바로 전송
        python morning_brief.py --dry-run          # 전송 없이 결과만 출력
        python morning_brief.py --send-at 09:00    # 수집 후 9시(KST)까지 기다렸다가 전송
"""

from __future__ import annotations

import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta
from email.utils import parsedate_to_datetime

from news_bot import (
    KEYWORDS,
    KST,
    REPORTER_NAME,
    Article,
    Cluster,
    clean_text,
    cluster_articles,
    fetch_naver,
    host_of,
    http_get,
    mentions,
    send_telegram,
)

TOP_ISSUES = 5
TOP_WORDS = 10
TOP_OUTLETS = 5
TELEGRAM_LIMIT = 4000  # 텔레그램 한 메시지 최대 4096자, 여유를 둠

# 네이버 결과는 언론사 이름 대신 도메인만 있어서 자주 나오는 곳은 이름으로 바꾼다.
OUTLET_NAMES = {
    "yna.co.kr": "연합뉴스",
    "yonhapnewstv.co.kr": "연합뉴스TV",
    "news1.kr": "뉴스1",
    "newsis.com": "뉴시스",
    "chosun.com": "조선일보",
    "biz.chosun.com": "조선비즈",
    "joongang.co.kr": "중앙일보",
    "donga.com": "동아일보",
    "hani.co.kr": "한겨레",
    "khan.co.kr": "경향신문",
    "hankookilbo.com": "한국일보",
    "kmib.co.kr": "국민일보",
    "seoul.co.kr": "서울신문",
    "segye.com": "세계일보",
    "munhwa.com": "문화일보",
    "mk.co.kr": "매일경제",
    "hankyung.com": "한국경제",
    "sedaily.com": "서울경제",
    "mt.co.kr": "머니투데이",
    "edaily.co.kr": "이데일리",
    "asiae.co.kr": "아시아경제",
    "fnnews.com": "파이낸셜뉴스",
    "heraldcorp.com": "헤럴드경제",
    "etnews.com": "전자신문",
    "dt.co.kr": "디지털타임스",
    "zdnet.co.kr": "지디넷코리아",
    "ddaily.co.kr": "디지털데일리",
    "boannews.com": "보안뉴스",
    "dailysecu.com": "데일리시큐",
    "kookbang.dema.mil.kr": "국방일보",
    "news.kbs.co.kr": "KBS",
    "imnews.imbc.com": "MBC",
    "news.sbs.co.kr": "SBS",
    "ytn.co.kr": "YTN",
    "jtbc.co.kr": "JTBC",
    "news.jtbc.co.kr": "JTBC",
    "mbn.co.kr": "MBN",
    "ichannela.com": "채널A",
    "tvchosun.com": "TV조선",
    "nocutnews.co.kr": "노컷뉴스",
    "ohmynews.com": "오마이뉴스",
    "pressian.com": "프레시안",
    "newspim.com": "뉴스핌",
    "inews24.com": "아이뉴스24",
    "bloter.net": "블로터",
    "dailian.co.kr": "데일리안",
    "ajunews.com": "아주경제",
    "nate.com": "네이트",
}

# "함께 많이 나온 단어"에서 뺄 흔한 단어
STOPWORDS = {
    "기자", "뉴스", "사진", "종합", "단독", "속보", "오늘", "어제", "내일", "올해", "지난해",
    "관련", "대한", "위한", "통해", "대해", "이번", "지난", "현재", "가운데", "이후", "이상",
    "정부", "우리", "한국", "국내", "있다", "없다", "했다", "한다", "된다", "밝혔다", "말했다",
    "등을", "등의", "것으로", "것이", "그러나", "하지만", "또한", "있는", "없는", "하는", "되는",
    "위해", "따라", "대비", "가능성", "추진", "강화", "확대", "개최", "발표", "진행", "예정",
}

# 단어 끝에 붙은 조사를 떼어 낸다 (긴 것부터)
JOSA = sorted(
    ["으로써", "에서는", "에게서", "으로는", "이라고", "에서", "에게", "으로", "까지", "부터",
     "보다", "처럼", "이나", "라고", "하고", "과의", "와의", "은", "는", "이", "가", "을", "를",
     "의", "에", "로", "와", "과", "도", "만", "나"],
    key=len, reverse=True,
)


# ---------------------------------------------------------------- 수집


def fetch_google_days(keyword: str, days: set[date]) -> list[tuple[date, Article]]:
    """구글 뉴스 RSS(최근 3일)에서 원하는 날짜(KST)에 나온 기사만 (날짜, 기사)로 뽑는다."""
    q = urllib.parse.quote(f"{keyword} when:3d")
    url = f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"
    root = ET.fromstring(http_get(url))

    out = []
    for item in root.iter("item"):
        title = clean_text(item.findtext("title", ""))
        link = item.findtext("link", "")
        source_el = item.find("source")
        source = (source_el.text or "").strip() if source_el is not None else ""
        try:
            day = parsedate_to_datetime(item.findtext("pubDate", "")).astimezone(KST).date()
        except (TypeError, ValueError):
            continue
        if day not in days:
            continue
        if source and title.endswith(" - " + source):
            title = title[: -len(" - " + source)].strip()
        out.append((day, Article(title=title, url=link, source=source or host_of(link),
                                 keyword=keyword, origin="google")))
    return out


def collect_days(target: date, prev: date) -> dict[date, list[Article]]:
    """전날(target)과 그 전날(prev) 기사를 키워드마다 모은다."""
    result: dict[date, list[Article]] = {target: [], prev: []}
    for kw in KEYWORDS:
        for day in (target, prev):
            try:
                got = [a for a in fetch_naver(kw, datetime.combine(day, datetime.min.time(), KST))
                       if mentions(a, kw)]
                result[day].extend(got)
                print(f"[naver] {kw} {day}: {len(got)}건", file=sys.stderr)
            except Exception as e:  # 한쪽이 실패해도 계속
                print(f"[naver] {kw} {day}: 실패 ({e})", file=sys.stderr)
            time.sleep(0.5)
        try:
            got = [(d, a) for d, a in fetch_google_days(kw, {target, prev}) if mentions(a, kw)]
            for d, a in got:
                result[d].append(a)
            print(f"[google] {kw}: {len(got)}건", file=sys.stderr)
        except Exception as e:
            print(f"[google] {kw}: 실패 ({e})", file=sys.stderr)
        time.sleep(0.5)
    return result


# ---------------------------------------------------------------- 분석


def outlet_name(article: Article) -> str:
    src = article.source
    if article.origin == "naver":
        for domain, name in OUTLET_NAMES.items():
            if src == domain or src.endswith("." + domain):
                return name
    return src


def unique_by_story(articles: list[Article]) -> list[Article]:
    """같은 기사가 여러 키워드에 걸려 중복으로 세지지 않도록 (키워드, 링크) 기준으로 한 번만."""
    seen, out = set(), []
    for a in articles:
        key = (a.keyword, a.url)
        if key not in seen:
            seen.add(key)
            out.append(a)
    return out


def keyword_counts(articles: list[Article]) -> Counter:
    """키워드별 기사 수 (같은 소식을 여러 언론사가 쓰면 각각 한 건)."""
    counts: Counter = Counter({kw: 0 for kw in KEYWORDS})
    counts.update(a.keyword for a in articles)
    return counts


def strip_josa(word: str) -> str:
    for j in JOSA:
        if word.endswith(j) and len(word) - len(j) >= 2:
            return word[: -len(j)]
    return word


def top_words(clusters: list[Cluster]) -> list[tuple[str, int]]:
    """소식(묶음)마다 한 번씩 세어, 여러 소식에 걸쳐 자주 나온 단어를 뽑는다."""
    kw_parts = {p.lower() for kw in KEYWORDS for p in kw.split()} | {
        kw.replace(" ", "").lower() for kw in KEYWORDS}
    counter: Counter = Counter()
    for c in clusters:
        words = set()
        for a in c.articles:
            text = re.sub(r"\[[^\]]*\]", " ", a.title + " " + a.summary)  # [단독] 같은 말머리 제거
            for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", text):
                w = strip_josa(w)
                if len(w) < 2 or w.isdigit() or w.lower() in kw_parts or w in STOPWORDS:
                    continue
                if re.search(r"(한|된|했|하는|되는|하며|하고|했다|된다|한다|이다|있다)$", w):  # 동사·형용사 꼴
                    continue
                words.add(w)
        counter.update(words)
    return [(w, n) for w, n in counter.most_common(TOP_WORDS) if n >= 2]


def top_issues(clusters: list[Cluster]) -> list[Cluster]:
    """많은 언론사가 다룬 소식 순으로 최대 5건. 한 키워드에서 최대 2건까지."""
    chosen, per_kw = [], Counter()
    # 다룬 언론사 수가 많은 순, 같으면 네이버·구글 양쪽에 나온 소식 먼저
    for c in sorted(clusters, key=lambda c: (-len(c.outlets), -c.score)):
        if len(chosen) >= TOP_ISSUES:
            break
        if per_kw[c.keyword] >= 2:
            continue
        chosen.append(c)
        per_kw[c.keyword] += 1
    return chosen


def diff_label(now: int, before: int) -> str:
    if now == before:
        return "-"
    return f"▲{now - before}" if now > before else f"▼{before - now}"


# ---------------------------------------------------------------- 메시지


def build_message(today: datetime, target: date, cur: list[Article], prev: list[Article]) -> str:
    cur, prev = unique_by_story(cur), unique_by_story(prev)
    clusters = cluster_articles(cur)
    counts_now, counts_prev = keyword_counts(cur), keyword_counts(prev)
    total_now, total_prev = len({a.url for a in cur}), len({a.url for a in prev})
    outlets = Counter()
    for c in clusters:  # 언론사마다 소식 하나당 한 번만 셈
        for name in {outlet_name(a) for a in c.articles}:
            outlets[name] += 1

    t_label = f"{target.month}월 {target.day}일"
    lines = [
        f"{today.month}월 {today.day}일 언론보도 종합 담당 {REPORTER_NAME} 입니다.",
        "",
        f"{t_label} 국방·사이버 언론보도 종합 결과 보고드립니다.",
        "",
    ]

    if total_now == 0:
        lines += [f"{t_label} 키워드 관련 보도는 확인되지 않았습니다.", "", "이상입니다."]
        return "\n".join(lines)

    best = max(counts_now.values())
    best_kws = [k for k in KEYWORDS if counts_now[k] == best]
    lines += [
        "■ 한눈에 보기",
        f"- 기사 {total_now}건 (전일 {total_prev}건, {diff_label(total_now, total_prev)})",
        f"- 보도 언론사 {len(outlets)}곳, 소식 {len(clusters)}건",
        f"- 가장 많이 보도된 키워드: {', '.join(best_kws)} ({best}건)",
        "",
        "■ 키워드별 기사 수 (전일 대비)",
    ]
    shown = [k for k in KEYWORDS if counts_now[k] or counts_prev[k]]
    for k in sorted(shown, key=lambda k: (-counts_now[k], -counts_prev[k], KEYWORDS.index(k))):
        lines.append(f"- {k} {counts_now[k]}건 ({diff_label(counts_now[k], counts_prev[k])})")
    silent = len(KEYWORDS) - len(shown)
    if silent:
        lines.append(f"- 그 외 {silent}개 키워드는 이틀간 보도 없음")
    lines.append("")

    lines.append(f"■ 주요 이슈 Top {min(TOP_ISSUES, len(clusters))}")
    for i, c in enumerate(top_issues(clusters), 1):
        rep = c.representative
        lines.append(f"{i}. ({c.keyword}) {rep.title} - 언론사 {len(c.outlets)}곳")
        lines.append(f"     {rep.url}")
    lines.append("")

    words = top_words(clusters)
    if words:
        lines.append("■ 함께 많이 나온 단어")
        lines.append(", ".join(f"{w}({n})" for w, n in words))
        lines.append("")

    lines.append("■ 많이 보도한 언론사")
    lines.append(", ".join(f"{name} {n}건" for name, n in outlets.most_common(TOP_OUTLETS)))
    lines += ["", "오늘 하루도 힘내세요.", "이상입니다."]
    return "\n".join(lines)


def split_message(text: str) -> list[str]:
    """텔레그램 글자 수 제한을 넘으면 빈 줄 단위로 나눈다."""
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
    """오늘 hh:mm(KST)까지 기다린다. 이미 지났으면 바로 넘어간다."""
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

    today = datetime.now(KST)
    target = today.date() - timedelta(days=1)
    prev = target - timedelta(days=1)
    data = collect_days(target, prev)
    message = build_message(today, target, data[target], data[prev])

    if dry_run:
        print(message)
        return 0

    if send_at:
        wait_until(send_at)
    for part in split_message(message):
        send_telegram(part)
    print("전송 완료", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
