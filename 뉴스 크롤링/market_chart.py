"""최근 10거래일 시장 추이 꺾은선 그래프 (PNG).

왼쪽: 주요 주가지수 (10거래일 전 = 100으로 맞춰 흐름 비교)
오른쪽: 원/달러 환율
데이터: Yahoo Finance chart API (economy_brief.py와 같은 곳, 키 없음)
"""

from __future__ import annotations

import json
import urllib.parse
from datetime import datetime
from pathlib import Path

import economy_brief as eb
from news_bot import KST

DAYS = 10
INDEXES = [("코스피", "^KS11", "#1D1E42"), ("코스닥", "^KQ11", "#7A8CC2"),
           ("S&P500", "^GSPC", "#C0392B"), ("나스닥", "^IXIC", "#E59866")]
FX = ("원/달러", "KRW=X", "#2E7D32")


def history(symbol: str, days: int = DAYS) -> list[tuple[datetime, float]]:
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?range=1mo&interval=1d")
    res = json.loads(eb.http_get(url))["chart"]["result"][0]
    pts = [(datetime.fromtimestamp(t, KST), c)
           for t, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]) if c is not None]
    return pts[-days:]


def build(out: Path) -> Path | None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    for name in ("Malgun Gothic", "NanumGothic", "AppleGothic"):
        if any(f.name == name for f in font_manager.fontManager.ttflist):
            plt.rcParams["font.family"] = name
            break
    plt.rcParams["axes.unicode_minus"] = False

    series = {}
    for name, sym, color in INDEXES + [FX]:
        try:
            pts = history(sym)
            if len(pts) >= 2:
                series[name] = (pts, color)
        except Exception as e:  # 하나 실패해도 나머지로 그림
            print(f"[그래프] {name}: 실패 ({e})")
    if not any(n in series for n, _, _ in INDEXES):
        return None

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.6, 3.2), dpi=200,
                                   gridspec_kw={"width_ratios": [1.6, 1]})
    for name, _, _ in INDEXES:
        if name not in series:
            continue
        pts, color = series[name]
        base = pts[0][1]
        xs = [d for d, _ in pts]
        ys = [c / base * 100 for _, c in pts]
        ax1.plot(xs, ys, color=color, lw=1.6, marker="o", ms=2.5, label=f"{name} ({ys[-1] - 100:+.1f}%)")
    ax1.axhline(100, color="#999999", lw=0.7, ls="--")
    ax1.set_title(f"주요 주가지수 (10거래일 전 = 100)", fontsize=9)
    ax1.legend(fontsize=7, frameon=False, loc="best")

    if FX[0] in series:
        pts, color = series[FX[0]]
        ax2.plot([d for d, _ in pts], [c for _, c in pts], color=color, lw=1.6, marker="o", ms=2.5)
        ax2.set_title(f"원/달러 환율 (원, 최근 {pts[-1][1]:,.1f})", fontsize=9)
    else:
        ax2.set_visible(False)

    for ax in (ax1, ax2):
        ax.tick_params(labelsize=7)
        ax.grid(alpha=0.25, lw=0.5)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%d"))
        ax.xaxis.set_major_locator(matplotlib.ticker.MaxNLocator(5))
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, facecolor="white")
    plt.close(fig)
    return out


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "chart.png")))
