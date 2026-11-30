"""Article text from the raw HTML that loc_anh keeps (LOC_ANH_DATA/.pages_raw).

Independent copy (2026-11-29) of loc_anh/server.py's extract_excerpt, so imgsearch imports nothing from loc_anh.
The two can drift; the contract between the projects is only the files (raw HTML named sha1(url).html.gz)."""
from __future__ import annotations

import gzip
import hashlib
import html
import html.parser
import re
import unicodedata

from .. import config

RAW = config.LOC_ANH_DATA / ".pages_raw"
EXCERPT_LEN = 700
_SKIP_HARD = {"script", "style", "noscript", "template", "svg", "iframe", "figcaption", "button", "select", "textarea"}
_SKIP_SOFT = {"nav", "footer", "header", "aside", "form"}


_BOILER = re.compile(r"giấy phép|hotline|quảng cáo|t[òo][àa] soạn|bản quyền|copyright|©|all rights reserved|ghi rõ nguồn|tổng biên tập|chịu trách nhiệm|^báo điện tử|đăng nhập|đăng ký để|gửi bình luận", re.I)


class _Paras(html.parser.HTMLParser):
    def __init__(self, soft):
        super().__init__(convert_charrefs=True)
        self.skip_tags = _SKIP_HARD | (_SKIP_SOFT if soft else set())
        self.skip = 0
        self.art = 0
        self.buf = None
        self.paras = []          # (nằm trong <article>, nội dung)
        self.desc = ""
        self.title = ""          # tiêu đề bài (og:title, không có thì <title>)
        self.tbuf = None
        self.date = self.author = ""

    def handle_starttag(self, tag, attrs):
        if tag in self.skip_tags:
            self.skip += 1
        elif tag == "article":
            self.art += 1
        elif tag == "p" and not self.skip:
            self._end()
            self.buf = []
        elif tag == "meta":
            a = dict(attrs)
            k = (a.get("property") or a.get("name") or "").lower()
            v = " ".join(re.sub(r"<[^>]{0,300}>", " ", html.unescape(a.get("content") or "")).split())
            if k in ("og:description", "description") and not self.desc:
                self.desc = v
            elif k == "og:title" and v and not v.startswith("http"):     # baomoi đặt link vào og:title
                self.title = v
            elif k in ("article:published_time", "pubdate", "date") and v and not self.date:
                self.date = v[:10]
            elif k in ("author", "article:author") and v and not v.startswith("http") and not self.author:
                self.author = v
        elif tag == "title" and not self.title:
            self.tbuf = []
        elif tag == "br" and self.buf is not None:
            self.buf.append(" ")

    def handle_endtag(self, tag):
        if tag == "title" and self.tbuf is not None:
            self.title = self.title or " ".join("".join(self.tbuf).split())
            self.tbuf = None
        elif tag in self.skip_tags:
            self.skip = max(0, self.skip - 1)
        elif tag == "article":
            self.art = max(0, self.art - 1)
        elif tag in ("p", "div", "td", "li"):
            self._end()

    def handle_data(self, data):
        if self.tbuf is not None:
            self.tbuf.append(data)
        if self.buf is not None and not self.skip:
            self.buf.append(data)

    def _end(self):
        if self.buf is not None:
            t = " ".join("".join(self.buf).split())
            if len(t) >= 40:
                self.paras.append((self.art > 0, t))
            self.buf = None



def extract_excerpt(text):
    best = None
    for soft in (True, False):       # lần 2: trang đóng thẻ sai làm mất hết nội dung thì bớt lọc
        ps = _Paras(soft)
        try:
            ps.feed(text)
            ps._end()
        except Exception:
            pass
        best = ps
        if ps.paras:
            break
    inside = [t for a, t in best.paras if a]
    paras = inside if sum(map(len, inside)) >= 150 else [t for _, t in best.paras]
    out, n = [], 0
    # Header bài (tiêu đề · tác giả · ngày) đưa lên đầu: tiêu đề thường nêu thẳng tên entity
    ti = " · ".join(x for x in (best.title, best.author, best.date) if x)
    if ti:
        out.append(ti)
        n = len(ti)
    # Mô tả của trang (sapo) thường là câu mở đầu bài; đưa lên trước nếu phần thân chưa có
    d = best.desc
    if len(d) >= 60 and not any(d[:40] in t for t in paras):
        out.append(d)
        n += len(d)
    for t in paras:
        if t in out or _BOILER.search(t):
            continue
        out.append(t)
        n += len(t)
        if n >= EXCERPT_LEN:
            break
    res = "\n".join(out) or best.desc
    body = unicodedata.normalize("NFC", "\n".join(dict.fromkeys([ti, best.desc] + [t for t in paras if not _BOILER.search(t)])))[:40000]
    return (res if len(res) <= EXCERPT_LEN else res[:EXCERPT_LEN].rsplit(" ", 1)[0] + "…"), body



def raw_path(page: str):
    return RAW / (hashlib.sha1(page.encode("utf-8")).hexdigest() + ".html.gz")


def load_raw(page: str):
    try:
        with gzip.open(raw_path(page), "rt", encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None
