"""Allowlisted live product search for the configured Apple support workspace."""
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import re
from time import perf_counter

import httpx

FAMILIES = {"mac": "Mac", "ipad": "iPad", "iphone": "iPhone"}
SHOP = "https://www.apple.com.cn/shop/buy-"
INTENT = re.compile(r"最新|新款|新品|在售|价格|售价|价钱|报价|多少钱|多贵|几元|多少元|起价|卖多少|有哪些(?:型号|产品|机型)|产品线|price", re.I)
MODEL = re.compile(r"(?<![a-z])(?:imac|macbook(?:\s*(?:air|neo|pro))?|mac(?:\s*(?:mini|studio|pro))?|ipad(?:\s*(?:mini|air|pro))?|iphone(?:\s*(?:\d{1,2}(?:e|\s*pro(?:\s*max)?|\s*plus)?|air|duo))?)(?![a-z])", re.I)


class Shelf(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = None
        self.products = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.parts = [] if dict(attrs).get("data-slot-name") == "shelf-1" else None

    def handle_data(self, data):
        if self.parts is not None:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag != "a" or self.parts is None:
            return
        line = " ".join(" ".join(self.parts).split())
        self.parts = None
        match = re.fullmatch(r"(.{2,90}?)\s*深入探索\s+RMB\s+([1-9]\d{0,2}(?:,\d{3})+|[1-9]\d{2,5})\s*起(?:\s+购买)?", line)
        if match and "Studio Display" not in line:
            self.products.append(match.groups())


def fetch(family):
    if family not in FAMILIES:
        raise ValueError("unknown family")
    response = httpx.get(SHOP + family, timeout=8, follow_redirects=False)
    response.raise_for_status()
    shelf = Shelf()
    shelf.feed(response.content.decode("utf-8"))
    shelf.close()
    return shelf.products


def route(question, previous):
    if not INTENT.search(question) and not (INTENT.search(previous) and re.search("呢[？?]?$", question)):
        return None
    if not MODEL.search(question) and not re.search("它|这款|那个|那款|价格|售价|多少钱|多少元|多贵|最新款", question):
        return None
    matches = list(MODEL.finditer(question)) or list(MODEL.finditer(previous))
    if not matches:
        return None
    name = matches[0].group().lower().replace(" ", "")
    family = "mac" if "mac" in name else "iphone" if name.startswith("iphone") else "ipad"
    return family, name


def lookup(question, previous="", search=fetch):
    target = route(question, previous)
    if not target:
        return None
    family, name = target
    url = SHOP + family
    start = perf_counter()
    try:
        products = search(family)
    except (httpx.HTTPError, ValueError):
        products = []
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")
    rows = []
    for title, price in products:
        compact = title.lower().replace(" ", "")
        if name == "macpro" and "macbookpro" in compact:
            continue
        if name != family and name not in compact:
            continue
        if re.fullmatch(r"iphone\d+", name) and re.search(re.escape(name)+r"(?:\d|e|pro|plus)", compact):
            continue
        if name == "ipad" and "ipad" not in compact:
            continue
        rows.append((title, price))
    newest = bool(re.search("最新|新款|新品", question))
    marked = [row for row in rows if "新款" in row[0]]
    if newest and marked:
        rows = marked
    if not products:
        message = "暂时无法核实官网实时价格，请稍后再试。"
    elif not rows:
        message = "当前官网列表未找到对应机型的起售价，请核对型号。"
    else:
        label = "官网标注的新款" if newest and marked else "官网在售机型"
        lines = [f"Apple 中国大陆 · {label}（人民币起售价）"]
        for title, price in rows:
            lines.append(f"• {title.removeprefix('新款 ')}：¥{price} 起")
        if newest:
            lines.append("新款标识不代表发布时间排序。" if marked else "官网未标明新款，无法确认最近发布的机型。")
        lines.append("以上为系列起价，具体配置和单独机型价格以购买页为准。")
        message = "\n".join(lines)
    text = f"{message}\n北京时间 {now}\n{url}"
    return {"kind": "official_search", "mode": "lookup", "url": url, "status": "answered" if rows else "insufficient",
            "claims": [{"text": text, "sources": []}] if rows else [], "gaps": [] if rows else [text],
            "trace": [{"step": "official_search", "method": "apple_store", "matched": len(rows),
                       "ms": round((perf_counter()-start)*1000)}]}
