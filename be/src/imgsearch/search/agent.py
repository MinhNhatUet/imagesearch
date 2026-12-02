"""Agentic search (plan phase 6; user 28/11: GPT-6 Luna through their OpenAI-compatible proxy, under 5 s).

One LLM call per query, reasoning effort "none" (2.4 s measured; "low" took 4 s and invented a
pagoda's name): the model reads the Vietnamese query and calls the `search` tool once per intent,
rewritten as short search texts (1-4 calls, in parallel in one answer). Those texts run through the
basic search (graph plans included) at the same time and the pages are merged in turns. Any failure,
the time limit or the spending budget falls back to the basic search of the typed query.

Settings (project .env, never logged): OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL, OPENAI_BUDGET_USD.
Spending: data/agent_spend.json {"usd": total}, priced per million tokens with PRICE_IN / PRICE_OUT.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

from .. import config

PRICE_IN, PRICE_OUT = 0.10, 0.50  # USD per million tokens, GPT-6 Luna list price (third-party pages, 28/11)
TIMEOUT_S = 4.0                   # the LLM call; the whole request stays under 5 s with the searches
MAX_QUERIES = 4
WHOLE_FIRST = 3  # hits of the typed query that open a split page (as the basic multi-intent page does)
CACHE_SIZE = 2048
SPEND_FILE = config.DATA / "agent_spend.json"
SYSTEM = (
    "Bạn là bộ điều phối tìm ảnh địa điểm Việt Nam. Đọc câu người dùng và gọi tool `search` cho TỪNG ý tìm "
    "(1 đến 4 lần, gọi song song trong cùng một câu trả lời). Mỗi lần gọi là một câu tìm ngắn tiếng Việt có dấu, "
    "giữ nguyên tên riêng người dùng gõ. Không tự thêm tên địa điểm, người hay chi tiết mà câu không nói. "
    "Câu chỉ có một ý thì gọi một lần với chính câu đó (có thể sửa lỗi chính tả). Không trả lời bằng chữ."
)
TOOLS = [{"type": "function", "function": {
    "name": "search", "description": "Tìm ảnh địa điểm Việt Nam cho một ý tìm (tiếng Việt).",
    "parameters": {"type": "object", "properties": {"q": {"type": "string", "description": "câu tìm ngắn"}},
                   "required": ["q"], "additionalProperties": False}}}]


def settings() -> dict[str, str]:
    """OPENAI_* from the environment (containers, Heroku config vars), else the project .env (values never printed)."""
    out = {k: v for k, v in os.environ.items() if k.startswith("OPENAI_") and v}
    if out.get("OPENAI_API_KEY"):
        return out
    path = config.ENV_FILE
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("OPENAI_") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip("\"'")
    return out


class Agent:
    def __init__(self, service):
        from openai import OpenAI
        s = settings()
        if not s.get("OPENAI_API_KEY"):
            raise RuntimeError("OPENAI_API_KEY is empty in .env")
        self.service = service
        self.model = s.get("OPENAI_MODEL") or "gpt-6-luna"
        self.budget = float(s.get("OPENAI_BUDGET_USD") or 0)
        self.client = OpenAI(api_key=s["OPENAI_API_KEY"], base_url=s.get("OPENAI_BASE_URL") or None,
                             timeout=TIMEOUT_S, max_retries=0)
        self.lock = threading.Lock()
        self.spent = json.loads(SPEND_FILE.read_text())["usd"] if SPEND_FILE.exists() else 0.0
        self.cache: OrderedDict[str, list[str]] = OrderedDict()
        self.pool = ThreadPoolExecutor(MAX_QUERIES + 1)

    def plan(self, query: str) -> tuple[list[str], dict]:
        """Search texts for the query (LLM), with what it cost. Raises on failure or empty budget."""
        with self.lock:
            if query in self.cache:
                self.cache.move_to_end(query)
                return self.cache[query], {"cached": True}
            if self.budget and self.spent >= self.budget:
                raise RuntimeError("agent budget used up")
        r = self.client.chat.completions.create(
            model=self.model, reasoning_effort="none", max_completion_tokens=300, tools=TOOLS,
            messages=[{"role": "system", "content": SYSTEM}, {"role": "user", "content": query}])
        texts = []
        for call in r.choices[0].message.tool_calls or []:
            try:
                q = str(json.loads(call.function.arguments).get("q", "")).strip()
            except (ValueError, AttributeError):
                continue
            if q and q not in texts:
                texts.append(q[:200])
        cost = (r.usage.prompt_tokens * PRICE_IN + r.usage.completion_tokens * PRICE_OUT) / 1e6 if r.usage else 0.0
        with self.lock:
            self.spent += cost
            SPEND_FILE.write_text(json.dumps({"usd": round(self.spent, 6)}))
            if texts:
                self.cache[query] = texts[:MAX_QUERIES]
                if len(self.cache) > CACHE_SIZE:
                    self.cache.popitem(last=False)
        if not texts:
            raise RuntimeError("model called no search")
        return texts[:MAX_QUERIES], {"cost_usd": round(cost, 6)}

    def search(self, query: str, k: int = 10, **kw) -> dict:
        """The basic search of the typed query runs alongside the LLM. One search text back (nothing to
        split) -> the basic page as is: a rewrite only lost names and graph phrasings (testset_chot 28/11:
        agent 0.794 vs basic 0.852). Several -> the basic page's first WHOLE_FIRST hits, then the parts in turns."""
        t0 = time.perf_counter()
        basic_f = self.pool.submit(self.service.search_text, query, k, **kw)
        try:
            texts, info = self.plan(query)
        except Exception as e:  # timeout, HTTP error, budget: the basic search answers
            out = basic_f.result()
            out["agent"] = {"used": False, "reason": type(e).__name__ + ": " + str(e)[:120],
                            "ms": round((time.perf_counter() - t0) * 1000)}
            return out
        t1 = time.perf_counter()
        basic = basic_f.result()
        if len(texts) < 2 or len(basic.get("intents") or []) >= 2:
            # nothing to split, or the basic search already split the query itself (connectors): its page,
            # whose slot sharing is tuned, beats ours (testset_chot 28/11, run 2: multi 0.779 vs basic 0.812)
            out = basic
            out["agent"] = {"used": True, "searches": texts, "split": False, **info, "llm_ms": round((t1 - t0) * 1000),
                            "ms": round((time.perf_counter() - t0) * 1000), "spent_usd": round(self.spent, 4)}
            return out
        pages = [basic] + list(self.pool.map(lambda q: self.service.search_text(q, k, **kw), texts))
        hits, seen = [], set()
        for h in pages[0]["hits"][:WHOLE_FIRST]:
            seen.add(h["image_id"])
            hits.append(h)
        for depth in range(k):  # one turn per search text, in the model's order
            for page in pages[1:]:
                if depth < len(page["hits"]) and len(hits) < k:
                    h = page["hits"][depth]
                    if h["image_id"] not in seen:
                        seen.add(h["image_id"])
                        hits.append(h)
        return {"query": query, "intents": texts, "hits": hits, "degraded": any(p.get("degraded") for p in pages),
                "agent": {"used": True, "searches": texts, **info, "llm_ms": round((t1 - t0) * 1000),
                          "ms": round((time.perf_counter() - t0) * 1000), "spent_usd": round(self.spent, 4)},
                "timings_ms": {"total": round((time.perf_counter() - t0) * 1000, 1)}}
