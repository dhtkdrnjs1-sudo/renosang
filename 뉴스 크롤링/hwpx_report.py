"""보고서 양식(.hwpx)에 브리핑 텍스트를 채워 한글 파일을 만든다.

양식은 개인/양식.hwpx (주인이 직접 고친 브리핑 파일. 작성자 정보가 있어 저장소에 안 올림).
양식에서 제목 상자, 붙임 제목 표, 글자·문단 모양(내어쓰기 포함)을 가져와 그대로 쓴다.

브리핑 텍스트 규칙 (줄 맨 앞 기호로 서식이 정해짐):
    □경제 브리핑          큰 제목
    (□개요 아래 기호 없는 줄)  개요 내용
    ○ (키워드) 요약       항목
    ∙ 세부내용            세부 내용. 용어 뒤 * 는 위첨자 각주 표시
    * 용어: 설명          부연 설명 (작은 글씨)
    [지수표]              시세 표 (코드가 수집한 시세로 채움)
    [붙임] 참고 뉴스       새 쪽에 붙임 제목 표 + 테두리 상자. 이후 줄은 상자 안으로
        ∙ (키워드) 뉴스 제목
        - 요약
        링크: URL         (텔레그램에만 남고 한글 파일에서는 뺌)
"""

from __future__ import annotations

import random
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

FW = object()   # 전각 공백 <hp:fwSpace/>
BR = object()   # 줄바꿈 <hp:lineBreak/>

# 양식(개인/양식.hwpx)의 글자 모양
C_EMPTY, C_HEAD, C_ITEM, C_OVERVIEW, C_KEYWORD, C_NOTE = "0", "9", "10", "11", "12", "13"
C_TABLE, C_STAR, C_ATTACH = "15", "16", "26"
# 문단 모양: 24~29는 줄이 넘어가면 글자 시작 위치에 맞춰 들여쓰는 내어쓰기
P_DEFAULT, P_CENTER, P_HEAD_GAP, P_GAP_SMALL = "0", "20", "21", "22"
P_OVERVIEW, P_ITEM_FIRST, P_NOTE, P_ITEM, P_DETAIL_FIRST, P_DETAIL = "24", "25", "26", "27", "28", "29"

KEYWORD_LINE = re.compile(r"^○\s*\(\s*(.+?)\s*\)\s*(.*)$")
LINK_LINE = re.compile(r"^(원문|출처|링크)\s*:\s*\S+\s*$")
ATTACH_LINE = re.compile(r"^\[붙임\d*\]\s*(.*)$")
STAR = re.compile(r"(?<=\S)\*")  # 용어 바로 뒤 * (각주 표시)

# 지수표 테두리 (양식 표의 행별 셀 테두리 번호: 머리행 / 첫 행 / 가운데 행 / 마지막 행)
TB_HEAD, TB_FIRST, TB_MID, TB_LAST = ("14", "16", "18"), ("13", "15", "17"), ("7", "8", "9"), ("10", "11", "12")
TB_COLS = (13610, 14742, 14742)
B_SOLID = "3"  # 네 변 실선


def _t(*parts) -> str:
    out = []
    for p in parts:
        out.append("<hp:fwSpace/>" if p is FW else "<hp:lineBreak/>" if p is BR else escape(p))
    return "<hp:t>" + "".join(out) + "</hp:t>"


def _run(char_pr: str, *parts) -> str:
    return f'<hp:run charPrIDRef="{char_pr}">{_t(*parts)}</hp:run>'


def _para(para_pr: str, *runs: str, page_break: bool = False) -> str:
    body = "".join(runs) or f'<hp:run charPrIDRef="{C_ITEM}"/>'
    return (f'<hp:p id="0" paraPrIDRef="{para_pr}" styleIDRef="0" pageBreak="{int(page_break)}" '
            f'columnBreak="0" merged="0">{body}</hp:p>')


def _starred(char_pr: str, text: str) -> str:
    """'공포탐욕지수*는' → 용어 뒤 * 만 위첨자로."""
    pieces = STAR.split(text)
    runs = []
    for i, piece in enumerate(pieces):
        if piece:
            runs.append(_run(char_pr, piece))
        if i < len(pieces) - 1:
            runs.append(_run(C_STAR, "*"))
    return "".join(runs)


def _id() -> str:
    return str(random.randint(1_000_000_000, 2_000_000_000))


def _cell(col: int, row: int, width: int, height: int, border: str, inner: str,
          valign: str = "CENTER", margin: tuple[int, int, int, int] | None = None) -> str:
    m = margin or (510, 510, 141, 141)
    return (f'<hp:tc name="" header="0" hasMargin="{int(margin is not None)}" protect="0" editable="0" dirty="0" '
            f'borderFillIDRef="{border}"><hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" '
            f'vertAlign="{valign}" linkListIDRef="0" linkListNextIDRef="0" textWidth="0" textHeight="0" '
            f'hasTextRef="0" hasNumRef="0">{inner}</hp:subList><hp:cellAddr colAddr="{col}" rowAddr="{row}"/>'
            f'<hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="{width}" height="{height}"/>'
            f'<hp:cellMargin left="{m[0]}" right="{m[1]}" top="{m[2]}" bottom="{m[3]}"/></hp:tc>')


def _table(rows: list[str], cols: int, width: int, height: int, inline: bool, page_break: str = "CELL") -> str:
    return (f'<hp:tbl id="{_id()}" zOrder="5" numberingType="TABLE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" '
            f'lock="0" dropcapstyle="None" pageBreak="{page_break}" repeatHeader="1" rowCnt="{len(rows)}" '
            f'colCnt="{cols}" cellSpacing="0" borderFillIDRef="{B_SOLID}" noAdjust="0">'
            f'<hp:sz width="{width}" widthRelTo="ABSOLUTE" height="{height}" heightRelTo="ABSOLUTE" protect="0"/>'
            f'<hp:pos treatAsChar="{int(inline)}" affectLSpacing="0" flowWithText="1" allowOverlap="0" '
            f'holdAnchorAndSO="0" vertRelTo="PARA" horzRelTo="PARA" vertAlign="TOP" horzAlign="LEFT" '
            f'vertOffset="0" horzOffset="0"/><hp:outMargin left="283" right="283" top="283" bottom="283"/>'
            f'<hp:inMargin left="510" right="510" top="141" bottom="141"/>'
            + "".join(f"<hp:tr>{r}</hp:tr>" for r in rows) + "</hp:tbl>")


# ---------------------------------------------------------------- 지수표


def quote_rows(quotes) -> list[tuple[str, str, str]]:
    rows = []
    for q in quotes:
        arrow = "▲" if q.change_pct > 0.005 else ("▼" if q.change_pct < -0.005 else "-")
        rows.append((q.name, f"{q.price:,.{q.digits}f}{q.unit}", f"{arrow}{abs(q.change_pct):.2f}"))
    return rows


def _index_table_para(quotes) -> str:
    data = quote_rows(quotes)
    head_h, row_h = 2148, 2082
    rows = []
    cells = [("구분", "지수", "변화율(%)")] + data
    for r, values in enumerate(cells):
        if r == 0:
            borders = TB_HEAD
        elif r == len(cells) - 1:
            borders = TB_LAST
        elif r == 1:
            borders = TB_FIRST
        else:
            borders = TB_MID
        h = head_h if r == 0 else row_h
        rows.append("".join(
            _cell(c, r, TB_COLS[c], h, borders[c], _para(P_CENTER, _run(C_TABLE, v)))
            for c, v in enumerate(values)))
    height = head_h + row_h * len(data)
    tbl = _table(rows, 3, sum(TB_COLS), height, inline=True)
    return (f'<hp:p id="0" paraPrIDRef="{P_NOTE}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
            f'<hp:run charPrIDRef="{C_NOTE}">{_t("      *", FW, "세부 경제 지수", BR)}{tbl}<hp:t/></hp:run></hp:p>')


def _png_size(data: bytes) -> tuple[int, int]:
    return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")


def _chart_para(png: bytes, bin_id: str) -> str:
    """지수표 아래 '* 최근 10거래일 추이' + 그래프 그림 (표와 같은 너비, 글자처럼 취급)."""
    pw, ph = _png_size(png)
    w = sum(TB_COLS)
    h = int(w * ph / pw)
    pic = (f'<hp:pic id="{_id()}" zOrder="6" numberingType="PICTURE" textWrap="TOP_AND_BOTTOM" textFlow="BOTH_SIDES" '
           f'lock="0" dropcapstyle="None" href="" groupLevel="0" instid="{_id()}" reverse="0">'
           f'<hp:offset x="0" y="0"/><hp:orgSz width="{w}" height="{h}"/><hp:curSz width="{w}" height="{h}"/>'
           f'<hp:flip horizontal="0" vertical="0"/>'
           f'<hp:rotationInfo angle="0" centerX="{w // 2}" centerY="{h // 2}" rotateimage="1"/>'
           f'<hp:renderingInfo><hc:transMatrix e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/>'
           f'<hc:scaMatrix e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/>'
           f'<hc:rotMatrix e1="1" e2="0" e3="0" e4="0" e5="1" e6="0"/></hp:renderingInfo>'
           f'<hc:img binaryItemIDRef="{bin_id}" bright="0" contrast="0" effect="REAL_PIC" alpha="0"/>'
           f'<hp:imgRect><hc:pt0 x="0" y="0"/><hc:pt1 x="{w}" y="0"/><hc:pt2 x="{w}" y="{h}"/>'
           f'<hc:pt3 x="0" y="{h}"/></hp:imgRect><hp:imgClip left="0" right="{pw * 75}" top="0" bottom="{ph * 75}"/>'
           f'<hp:inMargin left="0" right="0" top="0" bottom="0"/>'
           f'<hp:imgDim dimwidth="{pw * 75}" dimheight="{ph * 75}"/><hp:effects/>'
           f'<hp:sz width="{w}" widthRelTo="ABSOLUTE" height="{h}" heightRelTo="ABSOLUTE" protect="0"/>'
           f'<hp:pos treatAsChar="1" affectLSpacing="0" flowWithText="1" allowOverlap="0" holdAnchorAndSO="0" '
           f'vertRelTo="PARA" horzRelTo="PARA" vertAlign="TOP" horzAlign="LEFT" vertOffset="0" horzOffset="0"/>'
           f'<hp:outMargin left="283" right="283" top="283" bottom="283"/>'
           f'<hp:shapeComment>최근 10거래일 시장 추이 그래프</hp:shapeComment></hp:pic>')
    return (f'<hp:p id="0" paraPrIDRef="{P_NOTE}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
            f'<hp:run charPrIDRef="{C_NOTE}">{_t("      *", FW, "최근 10거래일 추이", BR)}{pic}<hp:t/></hp:run></hp:p>')


# ---------------------------------------------------------------- 붙임


def _attach_header(template_para: str, title: str, label: str) -> str:
    p = template_para.replace("<hp:t>참고 뉴스</hp:t>", f"<hp:t>{escape(title)}</hp:t>", 1)
    p = p.replace("<hp:t>붙임</hp:t>", f"<hp:t>{escape(label)}</hp:t>", 1)
    if label != "붙임":  # '붙임 1'이 한 줄에 들어가게 첫 칸을 넓힘 (표 전체 너비는 그대로)
        p = p.replace('<hp:cellSz width="5120"', '<hp:cellSz width="7000"', 1)
        p = p.replace('<hp:cellSz width="41344"', '<hp:cellSz width="39464"', 1)
    p = re.sub(r'<hp:tbl id="\d+"', f'<hp:tbl id="{_id()}"', p, count=1)
    return re.sub(r'pageBreak="0"', 'pageBreak="1"', p, count=1)  # 붙임은 새 쪽에서


def _attach_box(lines: list[str]) -> str:
    inner = []
    for s in lines:
        if LINK_LINE.match(s):
            continue
        if s.startswith(("∙", "•", "·")):
            text = re.sub(r"^[∙•·]\s*", "", s)
            m = re.match(r"^\(\s*(.+?)\s*\)\s*(.*)$", text)
            parts = ("∙(", m.group(1), ")", FW, m.group(2)) if m else ("∙", text)
            inner.append(_para(P_GAP_SMALL if inner else P_DEFAULT, _run(C_ATTACH, *parts)))
        else:
            text = re.sub(r"^[-–]\s*", "", s)
            inner.append(_para(P_DETAIL_FIRST, _run(C_ATTACH, "  - " + text)))  # 내어쓰기
    width, height = 47767, 62000  # 양식처럼 거의 한 쪽짜리 상자. 내용이 많으면 늘어나고 다음 쪽으로 이어짐
    cell = _cell(0, 0, width, height, B_SOLID, "".join(inner) or _para(P_DEFAULT),
                 valign="TOP", margin=(850, 850, 850, 850))
    tbl = _table([cell], 1, width, height, inline=False, page_break="TABLE")
    return f'<hp:p id="0" paraPrIDRef="{P_DEFAULT}" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="{C_ITEM}">{tbl}<hp:t/></hp:run></hp:p>'


# ---------------------------------------------------------------- 본문


def kind(s: str) -> str:
    if s.startswith("□"):
        return "head"
    if s.startswith("○"):
        return "item"
    if s.startswith(("∙", "•", "·")):
        return "detail"
    if s.startswith("*"):
        return "note"
    if s.startswith("[지수표]"):
        return "table"
    if ATTACH_LINE.match(s):
        return "attach"
    return "text"


def _strip_mark(s: str) -> str:
    return re.sub(r"^[∙•·\-*ㅇ]\s*", "", s.strip())


def split_attachments(lines: list[str]) -> tuple[list[str], list[tuple[str, list[str]]]]:
    body, attach = [], []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        m = ATTACH_LINE.match(s)
        if m:
            attach.append((m.group(1).strip() or "참고 자료", []))
        elif attach:
            attach[-1][1].append(s)
        else:
            body.append(s)
    return body, attach


def body_paragraphs(lines: list[str], quotes, chart: bytes | None = None) -> list[str]:
    paras = [_para(P_DEFAULT, f'<hp:run charPrIDRef="{C_EMPTY}"/>')]  # 제목 상자 아래 빈 줄
    first_head, section, prev = True, "", ""
    for s in lines:
        k = kind(s)
        if k == "head":
            paras.append(_para(P_DEFAULT if first_head else P_HEAD_GAP, _run(C_HEAD, s.replace("□ ", "□"))))
            first_head, section = False, s
        elif k == "table":
            if quotes:
                paras.append(_index_table_para(quotes))
            if chart:
                paras.append(_chart_para(chart, CHART_ID))
            if quotes or chart:
                paras.append(_para(P_GAP_SMALL))
        elif k == "item":
            pp = P_ITEM_FIRST if prev == "head" else P_ITEM
            m = KEYWORD_LINE.match(s)
            if m:
                paras.append(_para(pp, _run(C_ITEM, "  ○", FW),
                                   _run(C_KEYWORD, "(", FW, m.group(1), FW, ")"),
                                   _run(C_ITEM, FW), _starred(C_ITEM, m.group(2))))
            else:
                paras.append(_para(pp, _run(C_ITEM, "  ○", FW), _starred(C_ITEM, s.lstrip("○ "))))
        elif k == "note":
            paras.append(_para(P_NOTE, _run(C_NOTE, "      *", FW, _strip_mark(s))))
        elif LINK_LINE.match(_strip_mark(s)):
            continue  # 보고서 본문에는 링크를 넣지 않음
        elif k == "text" and "개요" in section:
            paras.append(_para(P_OVERVIEW, _run(C_OVERVIEW, "   " + _strip_mark(s))))
        else:  # 세부내용 (기호 없는 줄도 세부내용으로)
            pp = P_DETAIL_FIRST if prev == "item" else P_DETAIL
            paras.append(_para(pp, _run(C_ITEM, "    ∙"), _starred(C_ITEM, _strip_mark(s))))
        prev = k
    return paras


def normalize(text: str, quotes=()) -> str:
    """텔레그램용 텍스트: 양식처럼 들여쓰고, [지수표]는 시세 줄로 바꾼다."""
    out = []
    for line in text.splitlines():
        s = line.strip()
        k = kind(s)
        if not s:
            out.append("")
        elif k == "head":
            out += ["", s]
        elif k == "attach":
            out += ["", "━━━━━━━━━━", "붙임 | " + ATTACH_LINE.match(s).group(1)]
        elif k == "table":
            out.append("      * 세부 경제 지수")
            out += [f"        {n} {p} ({c}%)" for n, p, c in quote_rows(quotes)]
        elif k == "item":
            out.append("  " + s)
        elif k == "detail":
            out.append("    ∙ " + _strip_mark(s))
        elif k == "note":
            out.append("      * " + _strip_mark(s))
        elif s.startswith(("- ", "–")):
            out.append("      - " + _strip_mark(s.lstrip("–")))
        else:
            out.append(("   " if not LINK_LINE.match(s) else "      ") + _strip_mark(s))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


CHART_ID = "ringchart"
CHART_PATH = f"BinData/{CHART_ID}.png"


def build(template: Path, out: Path, text: str, quotes=(), chart: Path | None = None) -> Path:
    """text의 첫 줄을 제목으로, 나머지를 양식 서식에 맞춰 out(.hwpx)에 쓴다. chart: 지수표 아래 넣을 PNG."""
    lines = [l for l in text.splitlines() if l.strip()]
    title = lines[0].strip() if lines else "제목"
    body, attachments = split_attachments(lines[1:])
    png = chart.read_bytes() if chart and chart.exists() else None

    with zipfile.ZipFile(template) as zin:
        items = [(i, zin.read(i.filename)) for i in zin.infolist()]

    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w") as zout:
        for info, data in items:
            name = info.filename
            if name == "Contents/section0.xml":
                data = _section(data.decode("utf-8"), title, body, attachments, quotes, png).encode("utf-8")
            elif name == "Contents/content.hpf" and png:
                item = (f'<opf:item id="{CHART_ID}" href="{CHART_PATH}" media-type="image/png" isEmbeded="1"/>')
                data = data.decode("utf-8").replace("<opf:manifest>", "<opf:manifest>" + item, 1).encode("utf-8")
            elif name == "Preview/PrvText.txt":
                prv = "\r\n".join([title] + body)[:1000]
                data = prv.encode("utf-16-le") if _is_utf16(data) else prv.encode("utf-8")
            # mimetype은 압축하지 않고 맨 앞에 (hwpx 규칙) - 원본 순서·압축 방식 유지
            zout.writestr(info, data, compress_type=info.compress_type)
        if png:
            zout.writestr(CHART_PATH, png, compress_type=zipfile.ZIP_STORED)
    return out


def _section(xml: str, title: str, body: list[str], attachments, quotes, chart: bytes | None = None) -> str:
    start = xml.index("<hp:p ")
    paras = re.findall(r"<hp:p [^>]*>.*?</hp:p>(?=<hp:p |</hs:sec>)", xml[start:], re.S)
    title_para = re.sub(r"<hp:t>[^<]*브리핑[^<]*</hp:t>", f"<hp:t>{escape(title)}</hp:t>", paras[0], count=1)
    attach_tpl = next(p for p in paras if "<hp:t>붙임</hp:t>" in p)
    attach_tpl = re.sub(r"<hp:linesegarray>.*?</hp:linesegarray>", "", attach_tpl, flags=re.S)

    parts = [title_para] + body_paragraphs(body, quotes, chart)
    many = len(attachments) > 1
    for n, (atitle, alines) in enumerate(attachments, 1):
        parts.append(_attach_header(attach_tpl, atitle, f"붙임 {n}" if many else "붙임"))
        parts.append(_attach_box(alines))
    return xml[:start] + "".join(parts) + "</hs:sec>"


def _is_utf16(data: bytes) -> bool:
    return len(data) > 1 and (data[:2] in (b"\xff\xfe", b"\xfe\xff") or data[1:2] == b"\x00")
