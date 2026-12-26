"""Browser bridge — lets Astryx see and use the user's web browser.

  <BROWSE>current</BROWSE>          read the page in the browser tab the user is looking at
  <BROWSE>read|url</BROWSE>         read any page (article text + publish date)
  <BROWSE>open|url-or-site</BROWSE> open a page in the user's browser ("youtube", "github.com/x", full URLs)
  <BROWSE>search|query</BROWSE>     open a web search in the user's browser
  <BROWSE>tabs</BROWSE>             list open browser windows (the active tab of each)
  <BROWSE>history|query|days</BROWSE> search local browsing history (Chrome, Edge, Brave)

The active tab's address is read from the browser's own address bar through Windows UI Automation,
then the page is fetched and extracted. Pages behind a login can't be fetched that way, so the
result says to fall back to <SCREEN>. History stays on this machine except for the matches the user
asked about, which go to the model like any other tool result.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sqlite3
import tempfile
import webbrowser
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

import structlog

logger = structlog.get_logger(__name__)

BROWSERS = {
    "chrome.exe": "Google Chrome", "msedge.exe": "Microsoft Edge", "brave.exe": "Brave",
    "opera.exe": "Opera", "vivaldi.exe": "Vivaldi", "firefox.exe": "Firefox", "arc.exe": "Arc",
}
_TITLE_SUFFIX = re.compile(r"\s+[-—]\s+(?:Google Chrome|Microsoft\s*Edge|Brave|Opera|Vivaldi|Mozilla Firefox|Firefox)$")

SITES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "github": "https://github.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "whatsapp": "https://web.whatsapp.com", "whatsapp web": "https://web.whatsapp.com",
    "instagram": "https://www.instagram.com", "facebook": "https://www.facebook.com", "x": "https://x.com",
    "twitter": "https://x.com", "linkedin": "https://www.linkedin.com", "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in", "flipkart": "https://www.flipkart.com", "reddit": "https://www.reddit.com",
    "stackoverflow": "https://stackoverflow.com", "stack overflow": "https://stackoverflow.com",
    "wikipedia": "https://www.wikipedia.org", "google maps": "https://maps.google.com", "maps": "https://maps.google.com",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google calendar": "https://calendar.google.com", "google docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com", "spotify web": "https://open.spotify.com",
    "spotify": "https://open.spotify.com",   # only reached when the desktop app isn't installed
    "hotstar": "https://www.hotstar.com", "jiohotstar": "https://www.hotstar.com", "prime video": "https://www.primevideo.com",
    "cricbuzz": "https://www.cricbuzz.com", "espn": "https://www.espn.in", "news": "https://news.google.com",
    "google news": "https://news.google.com", "translate": "https://translate.google.com",
    "outlook web": "https://outlook.live.com", "canva": "https://www.canva.com", "figma": "https://www.figma.com",
    "notion": "https://www.notion.so", "leetcode": "https://leetcode.com", "kaggle": "https://www.kaggle.com",
    "hugging face": "https://huggingface.co", "huggingface": "https://huggingface.co",
}


def site_url(target: str) -> str | None:
    """A URL for a site name, domain or URL — or None if it isn't one."""
    t = target.strip().strip("\"'").lower().removesuffix(" website").removesuffix(" site")
    if t in SITES:
        return SITES[t]
    if re.match(r"^https?://", t):
        return target.strip()
    # Bare domains only with a real web TLD, so "notes.txt" or "setup.exe" never become URLs
    if re.match(r"^[\w-]+(\.[\w-]+)*\.(com|org|net|io|ai|dev|in|co|app|gov|edu|me|tv|gg|xyz|info|uk|us|so|ly|to)(/\S*)?$", t):
        return "https://" + target.strip()
    return None


# ── Active tab via UI Automation ───────────────────────────────────────────────
def _browser_windows() -> list[dict]:
    """Visible top-level browser windows, most recently active first (EnumWindows walks the z-order)."""
    import psutil
    import win32gui
    import win32process
    found = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
            return True
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            exe = psutil.Process(pid).name().lower()
        except Exception:
            return True
        if exe in BROWSERS:
            title = win32gui.GetWindowText(hwnd)
            if title.strip() and not title.startswith(("Picture in picture", "Picture-in-Picture")):
                found.append({"hwnd": hwnd, "exe": exe, "browser": BROWSERS[exe],
                              "title": _TITLE_SUFFIX.sub("", title)})
        return True

    win32gui.EnumWindows(cb, None)
    return found


def _address_of(hwnd: int) -> str:
    from pywinauto import Desktop
    win = Desktop(backend="uia").window(handle=hwnd)
    for edit in win.descendants(control_type="Edit")[:6]:
        try:
            value = edit.iface_value.CurrentValue.strip()
        except Exception:
            continue
        if value and " " not in value and ("." in value or value.startswith(("http", "chrome", "edge", "about"))):
            return value if re.match(r"^[a-z]+://", value) else "https://" + value
    return ""


def active_tab() -> dict | None:
    wins = _browser_windows()
    if not wins:
        return None
    w = wins[0]
    try:
        w["url"] = _address_of(w["hwnd"])
    except Exception as e:
        logger.warning("browser_address_read_failed", error=str(e)[:120])
        w["url"] = ""
    return w


# ── History ────────────────────────────────────────────────────────────────────
_HISTORY_DBS = {
    "Chrome": r"Google\Chrome\User Data\Default\History",
    "Edge": r"Microsoft\Edge\User Data\Default\History",
    "Brave": r"BraveSoftware\Brave-Browser\User Data\Default\History",
}


def search_history(query: str, days: int = 30, limit: int = 10) -> list[dict]:
    base = os.environ.get("LOCALAPPDATA", "")
    epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)   # Chromium stores microseconds since 1601, UTC
    since = (datetime.now(timezone.utc) - timedelta(days=days) - epoch).total_seconds() * 1e6
    like = f"%{query.strip()}%"
    rows: list[dict] = []
    for name, rel in _HISTORY_DBS.items():
        src = os.path.join(base, rel)
        if not os.path.exists(src):
            continue
        # The browser keeps the database locked while running: query a copy
        tmp = os.path.join(tempfile.gettempdir(), f"astryx_hist_{name}.db")
        try:
            shutil.copy2(src, tmp)
            con = sqlite3.connect(f"file:{tmp}?mode=ro", uri=True)
            for url, title, t in con.execute(
                    "SELECT url, title, last_visit_time FROM urls WHERE last_visit_time > ? AND "
                    "(title LIKE ? OR url LIKE ?) ORDER BY last_visit_time DESC LIMIT ?",
                    (since, like, like, limit)):
                visited_utc = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=t)
                rows.append({"browser": name, "url": url, "title": title or url,
                             "visited": visited_utc.astimezone()})
            con.close()
        except Exception as e:
            logger.warning("history_read_failed", browser=name, error=str(e)[:120])
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    rows.sort(key=lambda r: r["visited"], reverse=True)
    return rows[:limit]


# ── Tool ───────────────────────────────────────────────────────────────────────
class BrowserBridge:
    async def handle_command(self, data: str) -> str:
        from core import web_intel
        parts = [p.strip() for p in (data or "current").split("|")]
        action = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        if action in ("current", "active", "this", "page", "tab"):
            tab = await asyncio.to_thread(active_tab)
            if not tab:
                return "No browser window is open. Use <SCREEN> if the user means something else on screen."
            if not tab["url"] or not tab["url"].startswith("http"):
                return (f"The active {tab['browser']} tab is “{tab['title']}”, but its address couldn't be read "
                        "(internal or blank page). Use <SCREEN> to look at it.")
            page = await web_intel.fetch_page(tab["url"], max_chars=8000)
            return f"Active tab in {tab['browser']}:\n" + web_intel.format_page(page)

        if action in ("read", "fetch", "scrape") and arg:
            return web_intel.format_page(await web_intel.fetch_page(arg, max_chars=8000))

        if action in ("open", "go", "visit") and arg:
            url = site_url(arg) or f"https://www.google.com/search?q={quote_plus(arg)}"
            webbrowser.open(url)
            return f"Opened {url} in the browser."

        if action in ("search", "google") and arg:
            engine = (parts[2].lower() if len(parts) > 2 else "google")
            urls = {"youtube": "https://www.youtube.com/results?search_query=",
                    "amazon": "https://www.amazon.in/s?k=", "github": "https://github.com/search?q=",
                    "maps": "https://www.google.com/maps/search/", "images": "https://www.google.com/search?tbm=isch&q="}
            webbrowser.open(urls.get(engine, "https://www.google.com/search?q=") + quote_plus(arg))
            return f"Searching {engine} for “{arg}” in the browser."

        if action == "tabs":
            wins = await asyncio.to_thread(_browser_windows)
            if not wins:
                return "No browser windows are open."
            return "Open browser windows (active tab of each, most recent first):\n" + \
                "\n".join(f"- {w['browser']}: {w['title']}" for w in wins[:12])

        if action == "history" and arg:
            days = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 30
            rows = await asyncio.to_thread(search_history, arg, days)
            if not rows:
                return f"Nothing matching “{arg}” in the last {days} days of browsing history."
            return f"Browsing history matching “{arg}”:\n" + "\n".join(
                f"- {r['visited']:%d %b %H:%M} · {r['title'][:90]} — {r['url'][:120]}" for r in rows)

        return "BROWSE actions: current, read|url, open|site, search|query|engine, tabs, history|query|days."


browser_bridge = BrowserBridge()
