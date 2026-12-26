"""Malayalam support shared by voice, chat and typing.

- detection of Malayalam script and Manglish (Malayalam typed in English letters)
- a short English rendering of a Malayalam request, so instant commands, web lookups and tool
  selection (all written for English) work for Malayalam as well
- Manglish → Malayalam transliteration for the "type in Malayalam" mode of the message box
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import OrderedDict

import structlog

from config import settings

logger = structlog.get_logger(__name__)

_SCRIPT = re.compile(r"[\u0D00-\u0D7F]")
_WORD = re.compile(r"[a-z]+")

# Words that are Malayalam whatever surrounds them
_STRONG = frozenset("""
entha enthaa enthanu enthaanu enthu enthokke enthinu engane enganeyaanu engane evide evideyaanu evidunnu eppol eppozha
eppozhaanu ethra ethrayaanu aaranu aaraanu aanu aano alla allallo njan njaan njangal enikku enikk enik ente ningal
ningalkku ningalude ninte ninakku avan aval avar ivide avide innu innathe innale naale nale ippol ippo pinne venam
venda vendaa vende undo undu und illa illaa illallo cheyyu cheyyoo cheyyuka cheyyamo cheyyanam cheyyumo cheytho parayu
parayoo parayamo paranju parayanam tharu tharumo tharaamo thurakku thurakkoo thurakkamo thurannu adakku adakkoo
vekkoo vekku kaanikku kaanikkoo kanikku ariyaamo ariyamo ariyilla sukhamano sukhamaano sugamano sugamaano vishesham
namaskaram namaskaaram nanni kollam kollaam kaalavastha kalavastha pattu paattu malayalathil malayalam malayalamil
chetta chettan chechi mone mole eda edi poda nokku nokkoo varu varumo pokam pokaam vilikku vilikkoo ormippikku
ormippikkanam onnu ethaanu ethanu entho kazhicho kazhichu veettil
""".split())
# …except these, which are also English words or names: they need a second Malayalam word next to them
_AMBIGUOUS = frozenset({"undo", "und", "alla", "mole", "mone", "nale", "poda", "eda", "edi", "ente", "malayalam",
                        "kollam", "pattu", "aval", "avar", "avan", "aano", "entho", "onnu", "varu"})


def is_script(text: str) -> bool:
    return bool(_SCRIPT.search(text or ""))


def is_manglish(text: str) -> bool:
    hits = [w for w in _WORD.findall((text or "").lower()) if w in _STRONG]
    return any(w not in _AMBIGUOUS for w in hits) or len(set(hits)) >= 2


def is_malayalam(text: str) -> bool:
    return is_script(text) or is_manglish(text)


_GLOSS_PROMPT = (
    "Translate the user's Malayalam or Manglish (often from speech recognition, so it may contain misheard words) "
    "into one natural English sentence: what they want from, or are telling, their computer assistant. Keep every "
    "detail, number, time, name and especially every negation. Do not answer it. Output only the English.\n"
    "Time words: ravile/രാവിലെ = in the morning (AM), uchakku/ഉച്ചയ്ക്ക് = at noon, vaikunneram/വൈകുന്നേരം = in the evening, "
    "rathri/രാത്രി = at night, innu = today, innale = yesterday, nale/naale = tomorrow, mattannal = the day after tomorrow. "
    "'enne vilikkanam' with a time = 'wake me up'. nalla before a pain or illness = severe. -anda/-aruthu/വേണ്ട = do not.")


async def to_english(text: str) -> str:
    """English rendering of a Malayalam message ('' when unavailable: callers then use the original)."""
    from core.local_llm_client import lm_client
    try:
        out = await asyncio.wait_for(lm_client.quick(
            [{"role": "system", "content": _GLOSS_PROMPT}, {"role": "user", "content": text[:1200]}]), timeout=5)
    except asyncio.TimeoutError:
        return ""
    out = (out or "").strip().strip('"')
    return "" if not out or is_script(out) or len(out) > 6 * len(text) + 80 else out


def localize_app_reply(reply: str) -> str:
    """The app launcher answers in English; say the same in Malayalam."""
    for rx, fmt in ((r"Opening (.+)\.$", "{} തുറക്കുന്നു."), (r"Asked (.+) to close\.$", "{} അടയ്ക്കുന്നു."),
                    (r"(.+) doesn't seem to be running\.$", "{} ഇപ്പോൾ തുറന്നിട്ടില്ല.")):
        m = re.fullmatch(rx, reply)
        if m:
            return fmt.format(m.group(1))
    return reply


# ── Typing: Manglish → Malayalam ───────────────────────────────────────────────
_cache: OrderedDict[str, list[str]] = OrderedDict()


async def transliterate(word: str) -> list[str]:
    """Malayalam spellings for one Manglish word, best first ([] when unavailable).

    Uses Google Input Tools; only words typed while Malayalam typing is switched on are sent.
    """
    word = (word or "").strip()
    if not settings.MALAYALAM_TYPING_ENABLED or not re.fullmatch(r"[A-Za-z]{1,40}", word):
        return []
    if word in _cache:
        _cache.move_to_end(word)
        return _cache[word]
    import aiohttp
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as session:
            async with session.get("https://inputtools.google.com/request", params={
                    "text": word, "itc": "ml-t-i0-und", "num": "5", "ie": "utf-8", "oe": "utf-8"}) as resp:
                data = json.loads(await resp.text())
        if data[0] != "SUCCESS":
            return []
        # Drop variants that only differ by an invisible joiner
        words = list(OrderedDict((w.rstrip("\u200c\u200d"), None) for w in data[1][0][1]))
    except Exception as e:
        logger.warning("transliterate_failed", error=str(e))
        return []
    _cache[word] = words
    if len(_cache) > 2000:
        _cache.popitem(last=False)
    return words
