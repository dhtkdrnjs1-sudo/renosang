"""링의 종목 선정 기준 (v4 초안) 신호 계산.

2010~2026 모의투자 공부(후보 4만 개)에서 2020~2026 수익률 1등으로 뽑힌 초안 기준을
오늘 시세에 적용해서 브리핑 자료로 만든다. 모든 계산은 '오늘까지의' 시세만 쓴다.

- daily_signals(): 시장 필터 상태, 기준 점수 상위 종목, 분야 흐름 순위 (국내·나스닥 따로)
- monthly_draft(): 초안 그대로 굴린 모의 포트폴리오의 이번 달 종목과 지난달 성적

의존: pandas, numpy, yfinance
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd

# ---------------------------------------------------------------- 종목 범위
# "tested": 모의투자에 쓴 범위(2009년 말에 있던 종목). 초안 월간 점검은 이 범위로만 한다.
# "extra": 그 뒤에 커진 종목. 오늘 추천 후보를 넓히는 용도 (초안 검증에는 안 씀).
KR_TESTED = {
    "반도체": {"005930": "삼성전자", "000660": "SK하이닉스", "042700": "한미반도체", "036930": "주성엔지니어링", "058470": "리노공업"},
    "IT부품": {"034220": "LG디스플레이", "066570": "LG전자", "009150": "삼성전기", "011070": "LG이노텍", "091700": "파트론", "046890": "서울반도체"},
    "배터리·화학": {"051910": "LG화학", "006400": "삼성SDI", "096770": "SK이노베이션", "010950": "S-Oil", "011170": "롯데케미칼",
                "010060": "OCI홀딩스", "009830": "한화솔루션", "011780": "금호석유화학", "066970": "엘앤에프", "086520": "에코프로"},
    "바이오": {"068270": "셀트리온", "128940": "한미약품", "000100": "유한양행", "086900": "메디톡스", "006280": "녹십자"},
    "인터넷·게임": {"035420": "NAVER", "035720": "카카오", "036570": "엔씨소프트"},
    "자동차": {"005380": "현대차", "000270": "기아", "012330": "현대모비스"},
    "조선·중공업·건설": {"009540": "HD한국조선해양", "010140": "삼성중공업", "042660": "한화오션", "034020": "두산에너빌리티",
                  "000720": "현대건설", "028050": "삼성E&A"},
    "철강·소재": {"005490": "POSCO홀딩스", "010130": "고려아연", "004020": "현대제철"},
    "금융": {"105560": "KB금융", "055550": "신한지주", "086790": "하나금융지주", "000810": "삼성화재"},
    "소비재": {"090430": "아모레퍼시픽", "051900": "LG생활건강", "033780": "KT&G", "004170": "신세계", "023530": "롯데쇼핑", "097950": "CJ제일제당"},
    "통신·유틸·지주": {"017670": "SK텔레콤", "030200": "KT", "015760": "한국전력", "003550": "LG"},
}
KR_EXTRA = {
    "방산": {"012450.KS": "한화에어로스페이스", "079550.KS": "LIG넥스원", "064350.KS": "현대로템"},
    "전력기기": {"267260.KS": "HD현대일렉트릭", "298040.KS": "효성중공업", "010120.KS": "LS ELECTRIC"},
    "바이오": {"207940.KS": "삼성바이오로직스", "196170.KQ": "알테오젠"},
    "배터리·화학": {"373220.KS": "LG에너지솔루션", "247540.KQ": "에코프로비엠"},
    "조선·중공업·건설": {"329180.KS": "HD현대중공업"},
    "소비재": {"003230.KS": "삼양식품"},
    "인터넷·게임": {"259960.KS": "크래프톤", "352820.KS": "하이브"},
}
US_TESTED = {
    "반도체": ["NVDA", "INTC", "AMAT", "LRCX", "KLAC", "MU", "QCOM", "AVGO", "MRVL", "MCHP", "ASML"],
    "소프트웨어": ["MSFT", "ORCL", "ADBE", "INTU", "ADSK", "CHKP", "VRSN", "AKAM", "CTSH", "INFY", "FISV", "PAYX", "ADP", "GEN"],
    "인터넷": ["GOOGL", "AMZN", "NFLX", "EBAY", "BIDU", "BKNG", "EXPE", "EA", "NTES", "TCOM"],
    "하드웨어": ["AAPL", "CSCO", "NTAP", "STX", "GRMN", "FLEX", "LOGI"],
    "바이오·헬스": ["AMGN", "GILD", "BIIB", "VRTX", "ILMN", "ISRG", "REGN", "XRAY", "QGEN", "TEVA", "HSIC", "IDXX"],
    "소비·리테일": ["COST", "SBUX", "ROST", "DLTR", "ORLY", "URBN", "MAT", "MNST", "WYNN", "LULU"],
    "산업·에너지": ["PCAR", "FAST", "CTAS", "EXPD", "CHRW", "FSLR", "TSLA"],
    "미디어·통신": ["CMCSA", "SIRI", "VOD", "LBTYA"],
}
US_EXTRA = {
    "반도체": ["AMD", "ARM"],
    "소프트웨어": ["PLTR", "CRWD", "PANW", "DDOG", "ZS", "APP"],
    "인터넷": ["META", "MELI", "PDD"],
    "산업·에너지": ["AXON"],
}

# 초안 v4 규칙 (2020~2026 조건 충족 1등)
DRAFT = {
    "KR": dict(w={"m12": 0.5, "m12s": 1, "hi52": 1, "trend": 0.5, "secm": 0.5}, abs=False, k=4, cw=0.3,
               ma=50, f2=True, stop=0.12, ml=0.03, index="^KS11", index_name="코스피"),
    "US": dict(w={"m3": 0.5, "m6": 1, "m12s": 0.5, "hi52": 1, "accel": 0.5}, abs=True, k=3, cw=0.0,
               ma=100, f2=True, stop=0.08, ml=0.05, index="^IXIC", index_name="나스닥"),
}
COST = {"KR": (0.00015, 0.00315), "US": (0.0007, 0.0007)}
ETF_COST = 0.0005


def _universe(mk: str, extra: bool) -> tuple[dict[str, str], dict[str, str]]:
    """(yahoo기호 → 표시이름, yahoo기호 → 분야)."""
    names, sector = {}, {}
    if mk == "KR":
        for s, d in KR_TESTED.items():
            for code, nm in d.items():
                names[code] = nm  # 접미사는 다운로드 때 .KS/.KQ 둘 다 시도
                sector[code] = s
        if extra:
            for s, d in KR_EXTRA.items():
                for sym, nm in d.items():
                    names[sym] = nm
                    sector[sym] = s
    else:
        for s, lst in US_TESTED.items():
            for t in lst:
                names[t] = t
                sector[t] = s
        if extra:
            for s, lst in US_EXTRA.items():
                for t in lst:
                    names[t] = t
                    sector[t] = s
    return names, sector


def _download(mk: str, start: str) -> tuple[pd.DataFrame, pd.Series, dict, dict]:
    import yfinance as yf
    names, sector = _universe(mk, extra=True)
    if mk == "KR":
        plain = [c for c in names if "." not in c]
        tick = [c + ".KS" for c in plain] + [c + ".KQ" for c in plain] + [c for c in names if "." in c]
    else:
        tick = list(names)
    tick.append(DRAFT[mk]["index"])
    d = yf.download(tick, start=start, auto_adjust=True, progress=False, threads=True)["Close"]
    cols = {}
    for c in names:
        if mk == "KR" and "." not in c:
            a, b = d.get(c + ".KS"), d.get(c + ".KQ")
            s = a.combine_first(b) if a is not None and b is not None else (a if a is not None else b)
        else:
            s = d.get(c)
        if s is not None and s.notna().sum() > 260:
            cols[c] = s
    px = pd.DataFrame(cols)
    idx = d[DRAFT[mk]["index"]]
    keep = idx.notna()
    return px[keep].ffill(limit=5), idx[keep], names, sector


def _features(px: pd.DataFrame, sector: dict) -> dict[str, pd.DataFrame]:
    F = {}
    F["m3"] = px / px.shift(63) - 1
    F["m6"] = px / px.shift(126) - 1
    F["m12"] = px / px.shift(252) - 1
    F["m12s"] = px.shift(21) / px.shift(252) - 1          # 최근 1달 뺀 12개월 상승률
    F["hi52"] = px / px.rolling(252).max()                 # 52주 신고가 근접도
    F["accel"] = F["m3"] - F["m12"] / 4                    # 상승 가속
    F["trend"] = px / px.rolling(200).mean() - 1           # 200일선 대비
    secm = pd.DataFrame(index=px.index, columns=px.columns, dtype=float)
    for s in set(sector.values()):
        cs = [c for c in px.columns if sector.get(c) == s]
        if len(cs) >= 2:
            med = F["m6"][cs].median(axis=1)
            for c in cs:
                secm[c] = med
    F["secm"] = secm                                       # 분야 흐름
    return F


def _score_row(F: dict, i: int, cols: list[str], p: dict) -> pd.Series:
    sc = pd.Series(0.0, index=cols)
    for f, w in p["w"].items():
        x = F[f].iloc[i][cols]
        r = x.rank(pct=True) - 0.5
        sc += w * r.fillna(-1)
    ok = F["m12"].iloc[i][cols].notna() & F["m6"].iloc[i][cols].notna()
    if p["abs"]:
        ok &= F["m6"].iloc[i][cols] > 0
    return sc.where(ok, -99)


def _market_on(idx: pd.Series, i: int, p: dict) -> bool:
    ma = idx.rolling(p["ma"]).mean()
    return bool(idx.iloc[i] > ma.iloc[i] and (not p["f2"] or idx.iloc[i] > idx.iloc[i - 21]))


def daily_signals(mk: str, top: int = 8) -> str:
    """오늘 기준 신호 (마지막 종가 기준)."""
    p = DRAFT[mk]
    start = f"{datetime.now().year - 2}-01-01"
    px, idx, names, sector = _download(mk, start)
    F = _features(px, sector)
    i = len(px) - 1
    on = _market_on(idx, i, p)
    ma = idx.rolling(p["ma"]).mean().iloc[i]
    m1 = idx.iloc[i] / idx.iloc[i - 21] - 1
    sc = _score_row(F, i, list(px.columns), p).sort_values(ascending=False)
    lines = [f"[{'국내' if mk == 'KR' else '나스닥'}] 기준일 {px.index[i]:%Y-%m-%d}",
             f"- 시장 필터: {'통과(보유 가능)' if on else '미통과(신규 매수 보류, 현금)'} "
             f"({p['index_name']} {idx.iloc[i]:,.0f} / {p['ma']}일선 {ma:,.0f} / 최근 1달 {m1 * 100:+.1f}%)"]
    lines.append(f"- 기준 점수 상위 {top} (점수 높을수록 초안 기준에 부합. 6개월·12개월 상승률, 신고가 근접, 200일선 대비, 상승 가속, 분야 흐름)")
    tested = set(_universe(mk, extra=False)[0])
    for c in sc.index[:top]:
        if sc[c] <= -99:
            break
        f = {k: F[k].iloc[i][c] for k in ("m6", "m12", "hi52", "trend", "accel")}
        tag = "" if c in tested else " [추가 범위]"
        lines.append(f"  · {names[c]}({c}, {sector[c]}){tag} 점수 {sc[c]:+.2f} | 6개월 {f['m6'] * 100:+.0f}% "
                     f"12개월 {f['m12'] * 100:+.0f}% 신고가대비 {f['hi52'] * 100:.0f}% 200일선 {f['trend'] * 100:+.0f}% "
                     f"가속 {f['accel'] * 100:+.0f}%p")
    # 분야 흐름: 분야별 6개월 중간 상승률 + 200일선 위 종목 비율
    rows = []
    for s in sorted(set(sector.values())):
        cs = [c for c in px.columns if sector.get(c) == s]
        if len(cs) < 2:
            continue
        m6 = F["m6"].iloc[i][cs].median()
        m3 = F["m3"].iloc[i][cs].median()
        br = (F["trend"].iloc[i][cs] > 0).mean()
        rows.append((m6 + 0.5 * (br - 0.5), s, m6, m3, br))
    rows.sort(reverse=True)
    lines.append("- 분야 흐름 순위 (6개월 중간 상승률, 3개월, 200일선 위 종목 비율)")
    for _, s, m6, m3, br in rows:
        lines.append(f"  · {s}: 6개월 {m6 * 100:+.0f}% / 3개월 {m3 * 100:+.0f}% / 상승추세 {br * 100:.0f}%")
    return "\n".join(lines)


def _run_draft(mk: str, px: pd.DataFrame, idx: pd.Series, F: dict, start: pd.Timestamp):
    """초안 규칙 그대로 모의 운용 (bt4.py와 같은 규칙: 주 단위 시장 점검, 손절, 월 손실 한도)."""
    p = DRAFT[mk]
    buy, sell = COST[mk]
    cols = list(px.columns)
    P = px.values
    I = idx.values
    D = px.index
    IX = -1
    ma = idx.rolling(p["ma"]).mean().values
    month_first = pd.Series(range(len(D)), index=D).groupby([D.year, D.month]).first().values
    isM = np.zeros(len(D), bool)
    isM[month_first] = True
    iso = D.isocalendar()
    isW = np.zeros(len(D), bool)
    isW[pd.Series(range(len(D))).groupby([iso.year.values, iso.week.values]).first().values] = True
    cw = p["cw"]

    def price(i, a):
        return I[i] if a == IX else P[i, a]

    def wt(a):
        return cw if a == IX else (1 - cw) / p["k"]

    cash, hold, peak, pend, guard = 1.0, {}, {}, set(), False
    mst = last = 1.0
    eq = pd.Series(np.nan, index=D)
    targets = {}
    s0 = int(np.searchsorted(D, start))
    for i in range(s0, len(D)):
        for a in pend:
            if a in hold:
                cash += hold.pop(a) * price(i, a) * (1 - (ETF_COST if a == IX else sell))
                peak.pop(a, None)
        pend = set()
        if isM[i]:
            guard, mst = False, last
        on = I[i - 1] > ma[i - 1] and (not p["f2"] or I[i - 1] > I[i - 22])
        if isM[i] or isW[i]:
            tgt = None
            if not on or guard:
                if hold:
                    tgt = []
            elif isM[i] or not hold:
                sc = _score_row(F, i - 1, cols, p).sort_values(ascending=False)
                picks = [cols.index(c) for c in sc.index[:p["k"]] if sc[c] > -99 and not np.isnan(P[i, cols.index(c)])]
                tgt = picks + ([IX] if cw > 0 else [])
            if isM[i]:
                targets[D[i].strftime("%Y-%m")] = [] if (not on or guard) else [cols[a] for a in (tgt or []) if a != IX]
            if tgt is not None:
                for a in list(hold):
                    if a not in tgt:
                        cash += hold.pop(a) * price(i, a) * (1 - (ETF_COST if a == IX else sell))
                        peak.pop(a, None)
                new = [a for a in tgt if a not in hold]
                fw = 1 - sum(wt(a) for a in hold)
                if new and fw > 1e-9:
                    c0 = cash
                    for a in new:
                        amt = min(c0 * wt(a) / fw, cash)
                        hold[a] = amt * (1 - (ETF_COST if a == IX else buy)) / price(i, a)
                        peak[a] = price(i, a)
                        cash -= amt
        v = cash
        for a, sh in hold.items():
            pr = price(i, a)
            if np.isnan(pr):
                continue
            v += sh * pr
            peak[a] = max(peak[a], pr)
            if p["stop"] and a != IX and pr < peak[a] * (1 - p["stop"]):
                pend.add(a)
        if p["ml"] and hold and v < mst * (1 - p["ml"]):
            pend |= set(hold)
            guard = True
        eq.iloc[i] = last = v
    monthly = eq.dropna().resample("ME").last().pct_change()
    holding = [("지수 ETF" if a == IX else cols[a]) for a in hold]
    return monthly, targets, holding


def monthly_draft(mk: str, today: datetime) -> str:
    """초안 모의 포트폴리오: 이번 달 종목과 지난달 성적."""
    p = DRAFT[mk]
    px, idx, names, sector = _download(mk, f"{today.year - 2}-01-01")
    tested = [c for c in px.columns if c in _universe(mk, extra=False)[0]]
    px = px[tested]
    F = _features(px, sector)
    start = pd.Timestamp(f"{today.year - 1}-01-01")   # 1년 전부터 굴려서 이번 달 상태를 만든다
    monthly, targets, holding = _run_draft(mk, px, idx, F, start)
    ym = today.strftime("%Y-%m")
    prev = (pd.Timestamp(today.date()).replace(day=1) - pd.Timedelta(days=1))
    pr = monthly.get(pd.Timestamp(prev.date()) + pd.offsets.MonthEnd(0), np.nan)
    ir = idx[idx.index.to_period("M") == prev.to_period("M")]
    i_prev = idx[idx.index < ir.index[0]].iloc[-1] if len(ir) else np.nan
    idx_ret = ir.iloc[-1] / i_prev - 1 if len(ir) else np.nan
    tg = targets.get(ym)
    label = "국내" if mk == "KR" else "나스닥"
    lines = [f"[{label} 초안 모의 포트폴리오]"]
    lines.append(f"- 지난달({prev:%Y-%m}) 초안 성적 {pr * 100:+.1f}% / {p['index_name']} {idx_ret * 100:+.1f}%")
    if tg is None:
        lines.append("- 이번 달 종목: 아직 이번 달 첫 거래일 전")
    elif not tg:
        lines.append("- 이번 달 종목: 없음 (시장 필터 미통과 또는 월 손실 한도 → 현금)")
    else:
        extra = f" + {p['index_name']} ETF {int(p['cw'] * 100)}%" if p["cw"] else ""
        lines.append(f"- 이번 달 종목: " + ", ".join(f"{names[c]}({c})" for c in tg) + extra)
    lines.append(f"- 현재 보유: {', '.join(names.get(h, h) for h in holding) or '현금'}")
    return "\n".join(lines)


if __name__ == "__main__":
    import sys
    for stream in (sys.stdout,):
        stream.reconfigure(encoding="utf-8")
    for mk in ("KR", "US"):
        print(daily_signals(mk))
        print(monthly_draft(mk, datetime.now()))
        print()
