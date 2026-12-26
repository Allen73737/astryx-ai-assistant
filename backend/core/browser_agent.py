"""Browser agent — Astryx operates a real browser: navigate, see, click, type, scroll.

  <WEBAGENT>open|https://www.amazon.in</WEBAGENT>   then it sees numbered elements:
  <WEBAGENT>type|12|wireless earbuds</WEBAGENT>  <WEBAGENT>press|Enter</WEBAGENT>  <WEBAGENT>click|31</WEBAGENT>
  <WEBAGENT>look</WEBAGENT>  <WEBAGENT>read</WEBAGENT>  <WEBAGENT>scroll|down</WEBAGENT>  <WEBAGENT>back</WEBAGENT>

Runs in a dedicated Astryx browser window (Chrome, or Edge) driven over the DevTools protocol. Chrome no
longer allows automation of the everyday profile, so the user signs in to sites once in the Astryx window
and it remembers them (data/browser_profile).

Safety: clicks on anything that buys, pays, sends, submits, posts or deletes, typing into password fields,
and pressing Enter in a form whose button does one of those, all wait for the user's approval.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

PORT = 9333
PROFILE = Path(__file__).resolve().parent.parent / "data" / "browser_profile"
_CANDIDATES = [
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
]

# Numbers every visible interactive element and describes it — the model "sees" the page through this
SNAPSHOT_JS = r"""
(() => {
  document.querySelectorAll('[data-astryx]').forEach(e => e.removeAttribute('data-astryx'));
  const sel = 'a[href], button, input:not([type=hidden]), textarea, select, [role=button], [role=link], [role=tab], ' +
              '[role=menuitem], [role=checkbox], [role=option], [contenteditable=true], [onclick], summary';
  const out = []; let n = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect(), st = getComputedStyle(el);
    if (r.width < 4 || r.height < 4 || st.visibility === 'hidden' || st.display === 'none' || st.opacity === '0') continue;
    if (r.bottom < -200 || r.top > innerHeight * 3) continue;
    n += 1; el.setAttribute('data-astryx', n);
    const label = (el.getAttribute('aria-label') || el.innerText || el.value || el.getAttribute('placeholder') ||
                   el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('name') || '').trim().replace(/\s+/g, ' ');
    const tag = el.tagName.toLowerCase(), type = el.getAttribute('type');
    out.push(`[${n}] ${tag}${type ? '(' + type + ')' : ''} ${label.slice(0, 80)}` + (r.top > innerHeight ? ' (below)' : ''));
    if (n >= 120) break;
  }
  const main = document.querySelector('main, article, [role=main]') || document.body;
  return JSON.stringify({title: document.title, url: location.href, elements: out,
                         text: (main.innerText || '').replace(/\n{3,}/g, '\n\n').slice(0, 1800)});
})()
"""


def _browser_exe() -> str | None:
    for c in _CANDIDATES:
        p = os.path.expandvars(c)
        if os.path.exists(p):
            return p
    return None


class BrowserAgent:
    def __init__(self) -> None:
        self._msg_id = 0
        self._lock = asyncio.Lock()

    # ─── Connection ───────────────────────────────────────────
    async def _json(self, path: str, method: str = "GET"):
        import httpx
        async with httpx.AsyncClient(timeout=3) as c:
            r = await c.request(method, f"http://127.0.0.1:{PORT}{path}")
            r.raise_for_status()
            return r.json()

    async def _ensure(self) -> None:
        try:
            await self._json("/json/version")
            return
        except Exception:
            pass
        exe = _browser_exe()
        if not exe:
            raise RuntimeError("Neither Chrome nor Edge is installed.")
        PROFILE.mkdir(parents=True, exist_ok=True)
        # The DevTools port listens on 127.0.0.1 only; the separate profile keeps the user's own browser untouched
        subprocess.Popen([exe, f"--remote-debugging-port={PORT}", f"--user-data-dir={PROFILE}",
                          "--no-first-run", "--no-default-browser-check", "--new-window", "about:blank"])
        for _ in range(40):
            await asyncio.sleep(0.25)
            try:
                await self._json("/json/version")
                return
            except Exception:
                continue
        raise RuntimeError("The Astryx browser window didn't start in time.")

    async def _page_ws(self) -> str:
        pages = [t for t in await self._json("/json/list") if t.get("type") == "page"]
        if not pages:
            pages = [await self._json("/json/new?about:blank", "PUT")]
        return pages[0]["webSocketDebuggerUrl"]

    async def _cdp(self, calls: list[tuple[str, dict]]) -> list[dict]:
        """Runs CDP commands in order on the current tab and returns their results."""
        import websockets
        url = await self._page_ws()
        results = []
        async with websockets.connect(url, max_size=16 * 2**20, open_timeout=5) as ws:
            for method, params in calls:
                self._msg_id += 1
                mid = self._msg_id
                await ws.send(json.dumps({"id": mid, "method": method, "params": params}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=20))
                    if msg.get("id") == mid:
                        if "error" in msg:
                            raise RuntimeError(msg["error"].get("message", "CDP error"))
                        results.append(msg.get("result", {}))
                        break
        return results

    async def _eval(self, js: str):
        res = (await self._cdp([("Runtime.evaluate", {"expression": js, "returnByValue": True, "awaitPromise": True})]))[0]
        if res.get("exceptionDetails"):
            raise RuntimeError(res["exceptionDetails"].get("text", "script error"))
        return res.get("result", {}).get("value")

    async def _wait_loaded(self, timeout: float = 15) -> None:
        for _ in range(int(timeout / 0.3)):
            try:
                if await self._eval("document.readyState") == "complete":
                    await asyncio.sleep(0.4)
                    return
            except Exception:
                pass
            await asyncio.sleep(0.3)

    # ─── Actions ──────────────────────────────────────────────
    async def look(self) -> str:
        snap = json.loads(await self._eval(SNAPSHOT_JS))
        return (f"Page: {snap['title']}\nURL: {snap['url']}\n\nInteractive elements (use the number to click/type):\n"
                + "\n".join(snap["elements"]) + f"\n\nVisible text:\n{snap['text']}")

    async def _element(self, n: str) -> dict | None:
        js = (f"(() => {{ const e = document.querySelector('[data-astryx=\"{int(n)}\"]'); if (!e) return null;"
              " const f = e.form; return {text: (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 120),"
              " type: e.getAttribute('type') || '', tag: e.tagName.toLowerCase(),"
              " formButtons: f ? Array.from(f.querySelectorAll('button, input[type=submit]')).map(b => (b.innerText || b.value || '').trim()).join(' | ') : ''}; })()")
        return await self._eval(js)

    async def _guard(self, what: str, detail: str) -> bool:
        from core.approvals import approvals
        return await approvals.request("WEBAGENT", detail, what)

    async def handle_command(self, data: str) -> str:
        from core.approvals import RISKY_CLICK
        parts = [p.strip() for p in (data or "look").split("|", 2)]
        action = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        async with self._lock:
            try:
                await self._ensure()
                if action in ("open", "go", "navigate") and arg:
                    from core.browser_bridge import site_url
                    url = site_url(arg) or (arg if re.match(r"https?://", arg) else
                                            f"https://www.google.com/search?q={arg.replace(' ', '+')}")
                    await self._cdp([("Page.navigate", {"url": url})])
                    await self._wait_loaded()
                    return await self.look()
                if action in ("look", "snapshot", "see"):
                    return await self.look()
                if action == "read":
                    return await self._eval("(document.querySelector('main, article, [role=main]') || document.body).innerText.slice(0, 8000)")
                if action == "click" and arg.isdigit():
                    el = await self._element(arg)
                    if not el:
                        return f"There's no element [{arg}] — call look to refresh the numbers."
                    if RISKY_CLICK.search(el["text"]) and not await self._guard(f"Click “{el['text'][:60]}” on a website", el["text"]):
                        return "The user declined that click. Do not retry it."
                    await self._eval(f"(() => {{ const e = document.querySelector('[data-astryx=\"{int(arg)}\"]');"
                                     " e.scrollIntoView({block: 'center'}); e.click(); return true; }})()")
                    await asyncio.sleep(1.2)
                    await self._wait_loaded(8)
                    return f"Clicked [{arg}] “{el['text'][:60]}”.\n\n" + await self.look()
                if action == "type" and arg.isdigit() and len(parts) > 2:
                    el = await self._element(arg)
                    if not el:
                        return f"There's no element [{arg}] — call look to refresh the numbers."
                    if el["type"] == "password" and not await self._guard("Type into a password field", "password field"):
                        return "The user declined typing into the password field."
                    await self._eval(f"(() => {{ const e = document.querySelector('[data-astryx=\"{int(arg)}\"]');"
                                     " e.scrollIntoView({block: 'center'}); e.focus();"
                                     " if ('value' in e) { e.value = ''; e.dispatchEvent(new Event('input', {bubbles: true})); }"
                                     " return true; })()")
                    await self._cdp([("Input.insertText", {"text": parts[2]})])
                    return f"Typed into [{arg}]. Use press|Enter to submit, or click a button."
                if action == "press":
                    key = (arg or "Enter").capitalize()
                    codes = {"Enter": 13, "Tab": 9, "Escape": 27, "Backspace": 8, "Arrowdown": 40, "Arrowup": 38}
                    if key == "Enter":
                        buttons = await self._eval("(() => { const f = document.activeElement && document.activeElement.form;"
                                                   " return f ? Array.from(f.querySelectorAll('button, input[type=submit]'))"
                                                   ".map(b => (b.innerText || b.value || '').trim()).join(' | ') : ''; })()") or ""
                        if RISKY_CLICK.search(buttons) and not await self._guard("Submit a form on a website", buttons):
                            return "The user declined submitting that form."
                    vk = codes.get(key, 0)
                    name = {"Arrowdown": "ArrowDown", "Arrowup": "ArrowUp"}.get(key, key)
                    await self._cdp([("Input.dispatchKeyEvent", {"type": "keyDown", "key": name, "code": name,
                                                                 "windowsVirtualKeyCode": vk, "text": "\r" if name == "Enter" else ""}),
                                     ("Input.dispatchKeyEvent", {"type": "keyUp", "key": name, "code": name,
                                                                 "windowsVirtualKeyCode": vk})])
                    await asyncio.sleep(1.2)
                    await self._wait_loaded(8)
                    return f"Pressed {name}.\n\n" + await self.look()
                if action == "scroll":
                    dy = -800 if arg.lower() == "up" else 800
                    await self._eval(f"window.scrollBy(0, {dy})")
                    await asyncio.sleep(0.5)
                    return await self.look()
                if action == "back":
                    await self._eval("history.back()")
                    await asyncio.sleep(1)
                    await self._wait_loaded(8)
                    return await self.look()
                return "WEBAGENT actions: open|url, look, read, click|n, type|n|text, press|Enter, scroll|down, back."
            except Exception as e:
                logger.warning("browser_agent_failed", action=action, error=str(e)[:200])
                return f"Browser agent error: {e}"


browser_agent = BrowserAgent()
