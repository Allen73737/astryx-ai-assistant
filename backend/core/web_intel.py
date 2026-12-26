"""Live web intelligence — keeps Astryx's answers current.

The language model's knowledge stops at its training cut-off, so anything that changes (news, prices,
scores, who holds a role, releases, versions, records) goes stale. Before such a question reaches the
model, this module searches the live web — dated news plus general results, in parallel — reads the
best pages, and hands the model numbered, dated sources it must prefer over its own memory.

Also provides the page reader used by <SEARCH>, <SCRAPE> and <BROWSE>read|url</BROWSE>:
article-focused text extraction (no menus, cookie banners or scripts) with the publish date.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlparse

import structlog

logger = structlog.get_logger(__name__)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0 Safari/537.36")
REGION = "in-en"
# Several providers, tried together: any single one gets rate-limited or blocked sooner or later
# (DuckDuckGo started refusing requests mid-session in testing, hanging ~8 s per call, while Bing and Yahoo kept answering).
WEB_BACKENDS = "yahoo, bing"
NEWS_BACKENDS = "bing, yahoo"

# ── When does a question need the live web? ─────────────────────────────────────
_FRESH = re.compile(
    r"\b(latest|newest|current(?:ly)?|today'?s?|tonight|yesterday|tomorrow'?s? (?:match|game|release)|"
    r"this (?:week|month|year|season)|right now|nowadays|recent(?:ly)?|breaking|news|headlines?|updates?|"
    r"live|score|scores|scored|result|results|won|wins?|winner|beat|lost|final|match|fixture|standings|"
    r"table|ranking|ranked|election|poll|price|prices|cost|rate|rates|stock|shares?|market|sensex|nifty|"
    r"bitcoin|crypto|inflation|released?|launch(?:ed|es)?|announced?|upcoming|new|trending|happening|"
    r"record|records|stats?|statistics|net worth|age of|how old is|version|leaked?|rumou?rs?|"
    r"20(?:2[4-9]|3\d))\b", re.IGNORECASE)
# Roles change hands: "who is the CEO of…", "who is India's captain"
_WHO_HOLDS = re.compile(
    r"\bwho(?:'s| is| are| was)\b.*\b(president|prime minister|pm|ceo|chairman|founder|owner|captain|coach|"
    r"manager|minister|governor|chief|head|leader|king|queen|champion|richest|best|top|greatest)\b",
    re.IGNORECASE)
_MALAYALAM_FRESH = re.compile(r"വാർത്ത|ഇന്ന്|ഇപ്പോൾ|പുതിയ|വില|സ്കോർ")
# Commands and creative/coding work don't need a web lookup
_NOT_A_QUESTION = re.compile(
    r"^\s*(?:hey\s+|ok\s+)?(?:astryx[,\s]+)?(?:please\s+)?(open|launch|start|close|quit|run|engage|activate|"
    r"remind|set|schedule|add|delete|remove|play|pause|stop|mute|unmute|lock|create|make|write|draft|"
    r"generate|build|code|translate|summari[sz]e (?:this|my)|look at|take a|send|call|text|type|copy|paste)\b",
    re.IGNORECASE)
_CODE_HINT = re.compile(r"```|\b(def|function|class|import|const|let|var|stack ?trace|traceback|error:)\b")


def needs_live(message: str) -> bool:
    msg = message.strip()
    if len(msg) < 6 or _CODE_HINT.search(msg) or _NOT_A_QUESTION.search(msg):
        return False
    return bool(_FRESH.search(msg) or _WHO_HOLDS.search(msg) or _MALAYALAM_FRESH.search(msg))


def _query_from(message: str) -> str:
    q = re.sub(r"^\s*(?:hey\s+|ok\s+)?(?:astryx[,\s]+)?", "", message, flags=re.IGNORECASE)
    q = re.sub(r"^(?:can|could|would) you (?:please )?(?:tell me|find out|check|look up|search)\s*(?:about|for|if|whether)?\s*",
               "", q, flags=re.IGNORECASE)
    q = re.sub(r"^(?:please\s+)?(?:tell me|search for|look up|find|check)\s+(?:about\s+)?", "", q, flags=re.IGNORECASE)
    return q.strip(" ?.!")[:200] or message[:200]


# ── Page reading ────────────────────────────────────────────────────────────────
@dataclass
class Page:
    url: str
    title: str = ""
    site: str = ""
    published: str = ""          # ISO date when the page declares one
    text: str = ""
    error: str = ""
    links: list[tuple[str, str]] = field(default_factory=list)


_DATE_META = ("article:published_time", "article:modified_time", "og:updated_time", "datePublished",
              "dateModified", "date", "pubdate", "publishdate", "dc.date", "sailthru.date", "parsely-pub-date")


def _iso_date(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        m = re.search(r"(20\d\d)[-/](\d\d)[-/](\d\d)", raw)
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else ""


def human_date(iso: str) -> str:
    try:
        d = datetime.fromisoformat(iso)
        return f"{d.day} {d:%b %Y}"
    except (ValueError, TypeError):
        return iso or ""


def extract(html: str, url: str, max_chars: int = 6000) -> Page:
    """Readable article text, title and publish date from raw HTML."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    page = Page(url=url, site=urlparse(url).netloc.removeprefix("www."))

    og = soup.find("meta", property="og:title")
    page.title = (og.get("content") if og else "") or (soup.title.get_text(strip=True) if soup.title else "")

    for key in _DATE_META:
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key}) \
            or soup.find("meta", attrs={"itemprop": key})
        if tag and (d := _iso_date(tag.get("content", ""))):
            page.published = d
            break
    if not page.published:
        for script in soup.find_all("script", type="application/ld+json"):
            m = re.search(r'"date(?:Published|Modified)"\s*:\s*"([^"]+)"', script.string or "")
            if m and (d := _iso_date(m.group(1))):
                page.published = d
                break
    if not page.published and (t := soup.find("time", datetime=True)):
        page.published = _iso_date(t["datetime"])

    for junk in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg",
                      "iframe", "button", "figure", "template"]):
        junk.decompose()
    for junk in soup.select('[class*="cookie"], [class*="consent"], [class*="subscribe"], [class*="newsletter"], '
                            '[class*="related"], [class*="advert"], [id*="cookie"], [aria-hidden="true"]'):
        junk.decompose()

    root = soup.find("article") or soup.find("main") or soup.find(attrs={"role": "main"}) or soup.body or soup
    blocks, seen = [], set()
    for el in root.find_all(["h1", "h2", "h3", "p", "li", "td", "blockquote"]):
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        min_len = 3 if el.name in ("h1", "h2", "h3") else 40
        if len(txt) < min_len or txt in seen:
            continue
        seen.add(txt)
        blocks.append(f"## {txt}" if el.name in ("h1", "h2", "h3") else txt)
    page.text = "\n".join(blocks)
    if len(page.text) < 200:   # unusual markup: fall back to all visible text
        page.text = re.sub(r"\s+", " ", root.get_text(" ", strip=True))
    page.text = page.text[:max_chars]
    page.links = [(a.get_text(strip=True)[:80], a["href"]) for a in root.find_all("a", href=True)
                  if a["href"].startswith("http") and len(a.get_text(strip=True)) > 15][:15]
    return page


async def fetch_page(url: str, max_chars: int = 6000, timeout: float = 8.0) -> Page:
    import httpx
    if not re.match(r"https?://", url):
        url = "https://" + url.lstrip("/")
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True,
                                     headers={"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.9"}) as client:
            r = await client.get(url)
            r.raise_for_status()
        if "html" not in r.headers.get("content-type", "html"):
            return Page(url=url, error=f"not a web page ({r.headers.get('content-type')})")
        return await asyncio.to_thread(extract, r.text, str(r.url), max_chars)
    except Exception as e:
        return Page(url=url, site=urlparse(url).netloc, error=str(e)[:200])


def format_page(p: Page) -> str:
    if p.error:
        return (f"Could not read {p.url}: {p.error}. The site may block automated reading or need a login — "
                "answer from search results instead, or use <SCREEN> if the page is open on the user's screen.")
    head = f"{p.title} — {p.site}" + (f" · published {human_date(p.published)}" if p.published else "")
    return f"{head}\n{p.url}\n\n{p.text}"


# ── Search ──────────────────────────────────────────────────────────────────────
@dataclass
class Hit:
    title: str
    url: str
    snippet: str
    source: str = ""
    date: str = ""     # ISO
    kind: str = "web"


def _ddgs():
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    return DDGS()


def _news(query: str, timelimit: str, n: int) -> list[Hit]:
    out = []
    for r in _ddgs().news(query, region=REGION, timelimit=timelimit, max_results=n, backend=NEWS_BACKENDS) or []:
        out.append(Hit(r.get("title", ""), r.get("url", ""), r.get("body", ""), r.get("source", ""),
                       _iso_date(r.get("date", "")), "news"))
    return out


def _web(query: str, n: int) -> list[Hit]:
    return [Hit(r.get("title", ""), r.get("href", ""), r.get("body", ""), urlparse(r.get("href", "")).netloc.removeprefix("www."))
            for r in _ddgs().text(query, region=REGION, max_results=n, backend=WEB_BACKENDS) or []]


async def search(query: str, news: bool = True, n: int = 6, timeout: float = 8.0) -> list[Hit]:
    """News from the past week (widening to a month if thin) merged with web results, newest first."""
    async def safe(fn, *a):
        try:
            return await asyncio.wait_for(asyncio.to_thread(fn, *a), timeout=timeout)
        except Exception as e:
            logger.warning("web_intel_search_failed", fn=fn.__name__, error=str(e)[:120])
            return []

    jobs = [safe(_web, query, n)]
    if news:
        jobs.append(safe(_news, query, "w", n))
    results = await asyncio.gather(*jobs)
    web_hits, news_hits = results[0], (results[1] if news else [])
    if news and len(news_hits) < 2:
        news_hits += await safe(_news, query, "m", n)

    # Keep each engine's relevance order and alternate news / web: sorting by date alone lets a fresh
    # but off-topic story outrank the article that actually answers the question
    seen, merged = set(), []
    for i in range(max(len(news_hits), len(web_hits))):
        for h in (news_hits[i:i + 1] + web_hits[i:i + 1]):
            if h.url and h.url not in seen:
                seen.add(h.url)
                merged.append(h)
    # Off-topic hits (news engines pad results with whatever is trending) invite made-up answers: keep only
    # results that mention the question's key terms, best matches first (stable, so engine order breaks ties)
    terms = _key_terms(query)
    if terms:
        scored = [(sum(t in f"{h.title} {h.snippet}".lower() for t in terms), i, h) for i, h in enumerate(merged)]
        merged = [h for s, _, h in sorted(scored, key=lambda x: (-x[0], x[1])) if s > 0]
    return merged[: n + 3]


_STOP = set("""the a an of in on at to for and or is are was were be been what whats what's who whos who's how when where
which why this that these those latest current currently today todays today's news new recent recently update updates
week month year now right please tell me about give show find search check stable version""".split())


def _key_terms(query: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9][a-z0-9.+#-]{2,}", query.lower()) if w not in _STOP]


def format_hits(hits: list[Hit]) -> str:
    if not hits:
        return "No search results found."
    lines = []
    for i, h in enumerate(hits, 1):
        meta = " · ".join(x for x in (h.source, human_date(h.date)) if x)
        lines.append(f"[{i}] {h.title}" + (f" — {meta}" if meta else "") + f"\n{h.url}\n{h.snippet}")
    return "\n\n".join(lines)


async def search_formatted(query: str) -> str:
    stamp = datetime.now().strftime("%d %b %Y %H:%M")
    return f"Live search results (retrieved {stamp}):\n\n" + format_hits(await search(query))


# ── Pre-answer grounding ────────────────────────────────────────────────────────
async def live_context(message: str, spoken: bool = False) -> str:
    """Searches before the model answers. Returns a system-prompt block, or '' when nothing useful came back."""
    from api.websockets import ws_manager
    query = _query_from(message)
    step_id, started = uuid.uuid4().hex[:8], time.perf_counter()
    await ws_manager.broadcast_typed("agent_step", {"id": step_id, "tool": "LIVEWEB", "input": query, "status": "running"})

    # Hard budget: a slow site or a throttled search must never stall the answer
    budget = 5.0 if spoken else 9.0
    deadline = time.perf_counter() + budget
    try:
        hits = await asyncio.wait_for(search(query, n=6, timeout=budget - 1), timeout=budget)
    except asyncio.TimeoutError:
        hits = []
    pages: list[tuple[int, Page]] = []   # (source number, page) — paired by position: redirects change the URL
    remaining = deadline - time.perf_counter()
    if hits and not spoken and remaining > 1.5:   # full pages cost a few seconds — worth it for typed questions
        # The best web result (reference / results pages) plus the best news story
        picks = [i for i in ([next((i for i, h in enumerate(hits) if h.kind == "web"), None),
                              next((i for i, h in enumerate(hits) if h.kind == "news"), None)]) if i is not None]
        jobs = [fetch_page(hits[i].url, 2500, remaining) for i in picks]
        try:
            fetched = await asyncio.wait_for(asyncio.gather(*jobs), timeout=remaining)
            pages = sorted((i + 1, p) for i, p in zip(picks, fetched) if not p.error)
        except asyncio.TimeoutError:
            pass

    await ws_manager.broadcast_typed("agent_step", {
        "id": step_id, "tool": "LIVEWEB", "status": "done" if hits else "error",
        "output": f"{len(hits)} sources, {len(pages)} pages read" if hits else "no live results",
        "ms": int((time.perf_counter() - started) * 1000)})
    if not hits:
        # Saying nothing let the model answer a "latest news" question from memory — in testing it produced a
        # confident, invented table. Make the gap explicit instead.
        return (f"\n\nLIVE SEARCH FAILED for “{query}” — you have NO current sources for this question. Do not state "
                "recent news, prices, scores, dates or figures from memory, and do not reuse facts from your own earlier "
                "replies in this conversation. Tell the user you couldn't check live sources right now, share only "
                "well-established background if useful (clearly labelled as possibly out of date), and offer to try again.")

    body = format_hits(hits)
    for idx, p in pages:
        if p.published and not hits[idx - 1].date:
            body = body.replace(f"[{idx}] ", f"[{idx}] (published {human_date(p.published)}) ", 1)
        body += f"\n\n--- Full text of [{idx}] {p.title} ---\n{p.text}"
    cite = ("Do not read out URLs or source numbers." if spoken else
            "Cite the sources you use inline as [1], [2], and finish with a line 'Sources:' listing them as "
            "markdown links [Title](url).")
    return (f"\n\nLIVE WEB CONTEXT — retrieved {datetime.now():%A %d %B %Y, %H:%M} for: “{query}”.\n"
            "This is newer than your training data. GROUNDING RULES: use ONLY facts stated in the sources below (your own earlier replies in this conversation are NOT sources) — "
            "never add names, numbers, dates, missions or events from memory, and never invent details to fill a "
            "table. If the sources only partly answer, give what they say and state plainly what you couldn't "
            "confirm. Prefer a short accurate answer over a long one. State dates for time-sensitive facts. "
            f"{cite}\n\n{body}")
