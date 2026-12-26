"""Deck Renderer — turns a normalized slide plan into a polished 16:9 .pptx (python-pptx).

Every slide is composed from a small set of themed primitives (cards, faded hero images,
tracked kicker labels, glow blobs) so all 40+ LAYOUT_STYLES look intentional.
Decorative shapes and titles carry stable "!!" names so PowerPoint's Morph transition
animates them smoothly from slide to slide.
"""

import io
import math
import re
from dataclasses import dataclass
from functools import lru_cache

import structlog
from lxml import etree
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

logger = structlog.get_logger(__name__)

SW, SH = 13.333, 7.5          # slide size (inches)
M = 0.75                       # outer margin
CONTENT_BOTTOM = 6.75          # content must end above the footer


# ═══════════════════════════════════════════════
# Color math
# ═══════════════════════════════════════════════

def _hex(h: str) -> str:
    h = (h or "").lstrip("#")
    return h.lower() if len(h) == 6 else "000000"


def _rgb_t(h: str) -> tuple[int, int, int]:
    h = _hex(h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb_t(a), _rgb_t(b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ra, rb))


def _rel_lum(h: str) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = _rgb_t(h)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = _rel_lum(a), _rel_lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def ensure_contrast(fg: str, bg: str, ratio: float) -> str:
    """Push fg toward black/white until it reads on bg."""
    target = "#000000" if _rel_lum(bg) > 0.4 else "#ffffff"
    t, out = 0.0, fg
    while contrast(out, bg) < ratio and t < 1.0:
        t += 0.08
        out = mix(fg, target, t)
    return out


def _rgb(h: str) -> RGBColor:
    return RGBColor.from_string(_hex(h).upper())


# ═══════════════════════════════════════════════
# Theme
# ═══════════════════════════════════════════════

_CARD_STYLES = {
    "glass":      dict(radius=0.22, alpha=0.55, border_alpha=0.22, border_w=1.0, shadow="soft", blobs=True),
    "holo":       dict(radius=0.26, alpha=0.60, border_alpha=0.25, border_w=1.0, shadow="soft", blobs=True),
    "aurora":     dict(radius=0.24, alpha=0.50, border_alpha=0.20, border_w=1.0, shadow="soft", blobs=True),
    "standard":   dict(radius=0.18, alpha=0.85, border_alpha=0.10, border_w=0.75, shadow="none", blobs=True),
    "matte":      dict(radius=0.14, alpha=1.00, border_alpha=0.00, border_w=0.0, shadow="none", blobs=False),
    "clay":       dict(radius=0.38, alpha=1.00, border_alpha=0.00, border_w=0.0, shadow="soft", blobs=True),
    "neu":        dict(radius=0.30, alpha=1.00, border_alpha=0.00, border_w=0.0, shadow="soft", blobs=False),
    "y2k":        dict(radius=0.40, alpha=0.70, border_alpha=0.30, border_w=1.25, shadow="soft", blobs=True),
    "glitch":     dict(radius=0.04, alpha=0.60, border_alpha=0.70, border_w=1.0, shadow="none", blobs=True),
    "brutal":     dict(radius=0.03, alpha=1.00, border_alpha=1.00, border_w=2.5, shadow="hard", blobs=False),
    "bauhaus":    dict(radius=0.02, alpha=1.00, border_alpha=1.00, border_w=2.5, shadow="hard", blobs=False),
    "memphis":    dict(radius=0.10, alpha=1.00, border_alpha=1.00, border_w=2.0, shadow="hard", blobs=True),
    "minimalist": dict(radius=0.00, alpha=0.00, border_alpha=0.20, border_w=0.75, shadow="none", blobs=False),
    "academia":   dict(radius=0.04, alpha=0.35, border_alpha=0.25, border_w=0.75, shadow="none", blobs=False),
    # Art-direction card treatments (see DIRECTIONS)
    "hud":        dict(radius=0.00, alpha=0.30, border_alpha=0.30, border_w=0.75, shadow="none", blobs=False),
    "editorial":  dict(radius=0.00, alpha=0.00, border_alpha=0.00, border_w=0.0, shadow="none", blobs=False),
    "swiss":      dict(radius=0.00, alpha=1.00, border_alpha=0.00, border_w=0.0, shadow="none", blobs=False),
    "cinema":     dict(radius=0.10, alpha=0.45, border_alpha=0.14, border_w=0.75, shadow="soft", blobs=False),
    "mesh":       dict(radius=0.30, alpha=0.38, border_alpha=0.35, border_w=1.0, shadow="soft", blobs=False),
}


# ═══════════════════════════════════════════════
# Art directions — each one changes composition, typography and ornament,
# not just colour. "palette"/"fonts" are used when the user leaves them on auto.
# ═══════════════════════════════════════════════

DIRECTIONS = {
    "aurora": {
        "label": "Aurora Glass", "card_mode": None, "title_bold": True,
        "desc": "Frosted glass cards over soft glowing light pools",
        "palette": None, "fonts": None,
    },
    "hud": {
        "label": "Stark HUD", "card_mode": "hud", "title_bold": True,
        "desc": "Holographic heads-up display: grids, reticles, bracket frames, telemetry",
        "palette": {"bg": "#03070d", "grad_start": "#03070d", "grad_end": "#071a2c", "accent": "#29e6ff",
                    "secondary": "#ffaa2b", "text": "#e6faff"},
        "fonts": {"title": "Bahnschrift", "body": "Segoe UI", "mono": "Consolas"},
    },
    "editorial": {
        "label": "Editorial Magazine", "card_mode": "editorial", "title_bold": False,
        "desc": "Magazine layout: serif headlines, hairline rules, page numbers, cover-style opener",
        "palette": {"bg": "#f4efe6", "grad_start": "#f4efe6", "grad_end": "#f4efe6", "accent": "#c2410c",
                    "secondary": "#1f2937", "text": "#1c1917"},
        "fonts": {"title": "Georgia", "body": "Segoe UI"},
    },
    "swiss": {
        "label": "Swiss Grid", "card_mode": "swiss", "title_bold": True,
        "desc": "International typographic style: hard grid, colour band, giant section numerals",
        "palette": {"bg": "#ffffff", "grad_start": "#ffffff", "grad_end": "#ffffff", "accent": "#e10600",
                    "secondary": "#111111", "text": "#111111"},
        "fonts": {"title": "Arial Black", "body": "Arial"},
    },
    "cinematic": {
        "label": "Cinematic", "card_mode": "cinema", "title_bold": False,
        "desc": "Film-title look: letterbox bars, full-bleed photography, light wide-tracked type",
        "palette": {"bg": "#07070a", "grad_start": "#07070a", "grad_end": "#17120c", "accent": "#f5b041",
                    "secondary": "#d35400", "text": "#f5f1ea"},
        "fonts": {"title": "Segoe UI Light", "body": "Segoe UI"},
    },
    "brutal": {
        "label": "Neo Brutalism", "card_mode": "brutal", "title_bold": True,
        "desc": "Loud and graphic: thick outlines, offset hard shadows, rotated stickers",
        "palette": {"bg": "#fff3c4", "grad_start": "#fff3c4", "grad_end": "#fff3c4", "accent": "#ff5a1f",
                    "secondary": "#3a5bff", "text": "#111111"},
        "fonts": {"title": "Arial Black", "body": "Arial"},
    },
    "mesh": {
        "label": "Gradient Mesh", "card_mode": "mesh", "title_bold": True,
        "desc": "Keynote-style vivid gradient mesh with luminous glass panels",
        "palette": {"bg": "#120724", "grad_start": "#120724", "grad_end": "#2a0b4d", "accent": "#ff3d81",
                    "secondary": "#5b5bff", "tertiary": "#00d4ff", "text": "#ffffff"},
        "fonts": {"title": "Segoe UI Black", "body": "Segoe UI"},
    },
}


@dataclass
class Theme:
    bg: str
    grad_start: str
    grad_end: str
    accent: str
    secondary: str
    accent_ink: str     # accent tuned for legible text on bg
    text: str
    muted: str
    surface: str
    border: str
    on_accent: str
    is_light: bool
    mode: str
    font_title: str
    font_body: str
    card: dict
    direction: str = "aurora"
    font_mono: str = "Consolas"
    tertiary: str = ""
    title_bold: bool = True
    title_cw: float = 0.56     # average glyph width (em) of the title font, for text fitting


# Fonts much wider or narrower than the 0.56em default would overflow / under-fill their boxes
_TITLE_CHAR_W = {"arial black": 0.66, "segoe ui black": 0.62, "impact": 0.48, "bahnschrift": 0.53,
                 "segoe ui light": 0.5, "georgia": 0.54, "bebas neue": 0.42, "oswald": 0.46}


def build_theme(style: dict, fonts: dict, layout_key: str = "", direction: str = "aurora") -> Theme:
    bg = style.get("bg", "#0a0a14")
    is_light = _rel_lum(bg) > 0.4
    text = "#0f172a" if is_light else "#f8fafc"
    if contrast(style.get("text", text), bg) >= 9:
        text = style["text"]  # keep the theme's own tinted text when it is readable
    accent = style.get("accent", "#00e5ff")
    secondary = style.get("secondary", "#6366f1")

    d = DIRECTIONS.get(direction) or DIRECTIONS["aurora"]
    mode = style.get("style_mode", "standard")
    if layout_key == "neo-brutalism":
        mode = "brutal"
    if d["card_mode"]:
        mode = d["card_mode"]
    card = _CARD_STYLES.get(mode, _CARD_STYLES["standard"])

    if mode == "hud":
        surface = mix(bg, accent, 0.07)
        border = accent
    elif mode == "swiss":
        surface = mix(bg, text, 0.05)
        border = text
    elif mode == "mesh":
        surface = mix(bg, "#ffffff", 0.18)
        border = "#ffffff"
    elif mode in ("brutal", "bauhaus", "memphis"):
        surface = "#ffffff" if is_light else mix(bg, text, 0.10)
        border = text
    elif mode == "neu":
        surface = bg
        border = text
    elif mode == "glitch":
        surface = mix(bg, text, 0.06)
        border = accent
    else:
        surface = mix(bg, "#ffffff", 0.75) if is_light else mix(bg, text, 0.09)
        border = text

    return Theme(
        bg=bg,
        grad_start=style.get("grad_start", bg),
        grad_end=style.get("grad_end", bg),
        accent=accent,
        secondary=secondary,
        accent_ink=ensure_contrast(accent, bg, 3.4),
        text=text,
        muted=mix(text, bg, 0.36),
        surface=surface,
        border=border,
        on_accent="#0b0b0f" if _rel_lum(accent) > 0.45 else "#ffffff",
        is_light=is_light,
        mode=mode,
        font_title=fonts.get("title", "Segoe UI"),
        font_body=fonts.get("body", "Segoe UI"),
        card=card,
        direction=direction if direction in DIRECTIONS else "aurora",
        font_mono=fonts.get("mono", "Consolas"),
        tertiary=style.get("tertiary") or mix(accent, secondary, 0.5),
        title_bold=d["title_bold"],
        title_cw=_TITLE_CHAR_W.get(fonts.get("title", "").lower(), 0.56),
    )


# ═══════════════════════════════════════════════
# Low-level XML helpers
# ═══════════════════════════════════════════════

def _set_clr_alpha(clr_el, alpha: float):
    if clr_el is None or alpha >= 1.0:
        return
    for old in clr_el.findall(qn("a:alpha")):
        clr_el.remove(old)
    etree.SubElement(clr_el, qn("a:alpha")).set("val", str(int(max(0.0, alpha) * 100000)))


def _strip_style(shape):
    """Drop the theme style reference so autoshapes don't inherit theme lines/shadows/fonts."""
    st = shape._element.find(qn("p:style"))
    if st is not None:
        shape._element.remove(st)


def _effects(shape, shadow: str | None = None, soft_edge: float = 0.0, theme: Theme | None = None):
    if not shadow and not soft_edge:
        return
    spPr = shape._element.spPr
    old = spPr.find(qn("a:effectLst"))
    if old is not None:
        spPr.remove(old)
    eff = etree.SubElement(spPr, qn("a:effectLst"))
    if shadow == "soft":
        sh = etree.SubElement(eff, qn("a:outerShdw"), blurRad="381000", dist="114300", dir="5400000",
                              algn="t", rotWithShape="0")
        clr = etree.SubElement(sh, qn("a:srgbClr"), val="000000")
        _set_clr_alpha(clr, 0.16 if (theme and theme.is_light) else 0.40)
    elif shadow == "hard" and theme:
        sh = etree.SubElement(eff, qn("a:outerShdw"), blurRad="0", dist="76200", dir="2700000",
                              algn="tl", rotWithShape="0")
        etree.SubElement(sh, qn("a:srgbClr"), val=_hex(theme.text))
    if soft_edge:
        etree.SubElement(eff, qn("a:softEdge"), rad=str(int(Inches(soft_edge))))


def _gradient(shape, stops: list[tuple[float, str, float]], angle: float):
    """stops: [(position 0..1, hex, alpha)]"""
    shape.fill.gradient()
    shape.fill.gradient_angle = angle
    gsLst = shape._element.spPr.find(qn("a:gradFill")).find(qn("a:gsLst"))
    for gs in list(gsLst):
        gsLst.remove(gs)
    for pos, color, alpha in stops:
        gs = etree.SubElement(gsLst, qn("a:gs"), pos=str(int(pos * 100000)))
        clr = etree.SubElement(gs, qn("a:srgbClr"), val=_hex(color))
        _set_clr_alpha(clr, alpha)


_MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_P14_NS = "http://schemas.microsoft.com/office/powerpoint/2010/main"
_P159_NS = "http://schemas.microsoft.com/office/powerpoint/2015/09/main"


def _add_morph_transition(slide):
    """Morph (PowerPoint 2019/365) with a Fade fallback for older viewers."""
    xml = (
        f'<mc:AlternateContent xmlns:mc="{_MC_NS}" xmlns:p="{_P_NS}">'
        f'<mc:Choice xmlns:p159="{_P159_NS}" xmlns:p14="{_P14_NS}" Requires="p159">'
        '<p:transition spd="slow" p14:dur="1100"><p159:morph option="byObject"/></p:transition>'
        '</mc:Choice>'
        '<mc:Fallback><p:transition spd="slow"><p:fade/></p:transition></mc:Fallback>'
        '</mc:AlternateContent>'
    )
    el = etree.fromstring(xml)
    sld = slide._element
    anchor = sld.find(qn("p:timing"))
    if anchor is None:
        anchor = sld.find(qn("p:extLst"))
    if anchor is not None:
        anchor.addprevious(el)
    else:
        sld.append(el)


# ═══════════════════════════════════════════════
# Primitives
# ═══════════════════════════════════════════════

def box(slide, x, y, w, h, *, fill=None, alpha=1.0, line=None, line_alpha=1.0, line_w=1.0,
        shape=MSO_SHAPE.RECTANGLE, radius=None, name=None, shadow=None, soft_edge=0.0,
        grad=None, grad_angle=0.0, theme=None):
    if radius:
        shape = MSO_SHAPE.ROUNDED_RECTANGLE
    sp = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    _strip_style(sp)
    if grad:
        _gradient(sp, grad, grad_angle)
    elif fill:
        sp.fill.solid()
        sp.fill.fore_color.rgb = _rgb(fill)
        _set_clr_alpha(sp._element.spPr.find(qn("a:solidFill")).find(qn("a:srgbClr")), alpha)
    else:
        sp.fill.background()
    if line and line_w > 0 and line_alpha > 0:
        sp.line.color.rgb = _rgb(line)
        sp.line.width = Pt(line_w)
        ln = sp._element.spPr.find(qn("a:ln"))
        _set_clr_alpha(ln.find(qn("a:solidFill")).find(qn("a:srgbClr")), line_alpha)
    else:
        sp.line.fill.background()
    if radius and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        sp.adjustments[0] = min(0.5, radius / max(0.01, min(w, h)))
    _effects(sp, shadow, soft_edge, theme)
    if name:
        sp.name = name
    return sp


def brackets(slide, t: Theme, x, y, w, h, *, arm=0.22, th=0.025, color=None, alpha=0.9, prefix=None):
    """Four HUD corner brackets framing a region."""
    color = color or t.accent
    arm = min(arm, w / 3, h / 3)
    corners = [(x, y, 1, 1), (x + w, y, -1, 1), (x, y + h, 1, -1), (x + w, y + h, -1, -1)]
    for i, (cx, cy, sx, sy) in enumerate(corners):
        hx = cx if sx > 0 else cx - arm
        vy = cy if sy > 0 else cy - arm
        box(slide, hx, cy if sy > 0 else cy - th, arm, th, fill=color, alpha=alpha,
            name=f"{prefix}-h{i}" if prefix else None)
        box(slide, cx if sx > 0 else cx - th, vy, th, arm, fill=color, alpha=alpha,
            name=f"{prefix}-v{i}" if prefix else None)


def card(slide, t: Theme, x, y, w, h, *, tint=None, name=None, emphasis=False):
    c = t.card
    fill = tint or t.surface
    alpha = c["alpha"] if not emphasis else min(1.0, c["alpha"] + 0.15)
    if alpha <= 0:
        fill = None
    sp = box(slide, x, y, w, h, fill=fill, alpha=alpha,
             line=t.border, line_alpha=c["border_alpha"], line_w=c["border_w"],
             radius=c["radius"] or None, shadow=c["shadow"] if c["shadow"] != "none" else None,
             name=name, theme=t)
    if t.direction == "hud":
        brackets(slide, t, x, y, w, h, arm=0.2 if emphasis else 0.16, alpha=1.0 if emphasis else 0.8)
    elif t.direction == "editorial":
        box(slide, x, y, w, 0.018, fill=t.text, alpha=0.85)
    elif t.direction == "swiss" and emphasis:
        box(slide, x, y, 0.08, h, fill=t.accent)
    return sp


def marker(slide, t: Theme, x, y, color=None):
    """Bullet marker drawn in the deck's own idiom. (x, y) is the top-left of a ~0.14in cell."""
    color = color or t.accent
    if t.direction == "hud":
        return box(slide, x, y - 0.01, 0.15, 0.15, shape=MSO_SHAPE.DIAMOND, fill=color)
    if t.direction == "editorial":
        return box(slide, x - 0.04, y + 0.05, 0.24, 0.025, fill=color)
    if t.direction in ("swiss", "brutal"):
        return box(slide, x, y, 0.14, 0.14, fill=color,
                   line=t.text if t.direction == "brutal" else None, line_w=1.25)
    return box(slide, x, y, 0.13, 0.13, fill=color, radius=0.035)


def _wrapped_lines(seg: str, cpl: int) -> int:
    """Greedy word-wrap line count — PowerPoint breaks at spaces, not mid-word."""
    lines, cur = 1, 0
    for word in seg.split():
        n = len(word)
        if cur == 0:
            lines += (n - 1) // cpl
            cur = n % cpl or cpl
        elif cur + 1 + n <= cpl:
            cur += 1 + n
        else:
            lines += 1 + (n - 1) // cpl
            cur = n % cpl or cpl
    return lines


def fit_size(value: str, w: float, h: float, size: float, min_size: float, line_h: float = 1.2,
             char_w: float = 0.52) -> float:
    s = size
    while s > min_size:
        cpl = max(1, int(w * 72 / (s * char_w)))
        lines = sum(_wrapped_lines(seg, cpl) for seg in value.split("\n"))
        if lines * s * line_h / 72 <= h:
            break
        s -= 1
    return max(s, min_size)


_ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
_ANCHOR = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}


def _style_run(run, *, size, color, font, bold=False, italic=False, tracking=0.0, alpha=1.0):
    f = run.font
    f.size = Pt(size)
    f.bold = bold
    f.italic = italic
    f.name = font
    f.color.rgb = _rgb(color)
    rPr = run._r.get_or_add_rPr()
    if tracking:
        rPr.set("spc", str(int(tracking * 100)))
    if alpha < 1.0:
        _set_clr_alpha(rPr.find(qn("a:solidFill")).find(qn("a:srgbClr")), alpha)


def text(slide, x, y, w, h, value, *, size, color, font, bold=False, italic=False, align="l",
         anchor="t", tracking=0.0, line_spacing=None, min_size=None, alpha=1.0, name=None, caps=False):
    value = str(value or "")
    if caps:
        value = value.upper()
    if min_size:
        size = fit_size(value, w, h, size, min_size, line_h=(line_spacing or 1.0) * 1.2,
                        char_w=0.56 if bold else 0.52)
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = _ANCHOR[anchor]
    for i, line in enumerate(value.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = _ALIGN[align]
        if line_spacing:
            p.line_spacing = line_spacing
        r = p.add_run()
        r.text = line
        _style_run(r, size=size, color=color, font=font, bold=bold, italic=italic,
                   tracking=tracking, alpha=alpha)
    if name:
        tb.name = name
    return tb


def split_point(s: str) -> tuple[str, str]:
    """'Label: detail' → ('Label', 'detail'); otherwise ('', s)."""
    m = re.match(r"^\s*([^:—–]{2,48}?)\s*[:—–]\s+(.+)$", s or "")
    if m and len(m.group(1).split()) <= 7:
        return m.group(1).strip(), m.group(2).strip()
    return "", (s or "").strip()


def rich_point(slide, t: Theme, x, y, w, h, point: str, *, size=17, head_color=None, align="l",
               anchor="t", stacked=True):
    """Bold head + regular detail, either stacked on two lines or inline."""
    head, detail = split_point(point)
    full = f"{head}\n{detail}" if head and stacked else (f"{head}: {detail}" if head else detail)
    size = fit_size(full, w, h, size, 11, line_h=1.3)
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = _ANCHOR[anchor]
    p = tf.paragraphs[0]
    p.alignment = _ALIGN[align]
    p.line_spacing = 1.1
    if head:
        r = p.add_run()
        r.text = head
        _style_run(r, size=size + 1, color=head_color or t.text, font=t.font_title, bold=True)
        if stacked:
            p = tf.add_paragraph()
            p.alignment = _ALIGN[align]
            p.line_spacing = 1.1
            p.space_before = Pt(4)
        else:
            r = p.add_run()
            r.text = "  "
            _style_run(r, size=size, color=t.text, font=t.font_body)
    r = p.add_run()
    r.text = detail
    _style_run(r, size=size, color=t.muted if head else t.text, font=t.font_body)
    return tb


def kicker(slide, t: Theme, x, y, label, *, w=6.0, align="l", name="!!kicker"):
    if not label:
        return None
    if t.direction == "hud":
        return text(slide, x, y, w, 0.3, f"// {label}", size=11, color=t.accent_ink, font=t.font_mono,
                    bold=True, tracking=2.0, caps=True, align=align, name=name)
    if t.direction == "brutal" and align == "l":
        label = str(label).upper()
        pw = min(w, 0.45 + len(label) * 0.125)
        box(slide, x, y - 0.07, pw, 0.42, fill=t.text, name="!!kicker-pill")
        return text(slide, x + 0.18, y, pw - 0.2, 0.3, label, size=11, color=t.bg, font=t.font_body,
                    bold=True, tracking=2.0, name=name)
    if t.direction == "cinematic":
        return text(slide, x, y, w, 0.3, label, size=11, color=t.accent_ink, font=t.font_body,
                    tracking=7.0, caps=True, align=align, name=name)
    return text(slide, x, y, w, 0.3, label, size=11, color=t.accent_ink, font=t.font_body, bold=True,
                tracking=3.0, caps=True, align=align, name=name)


def accent_bar(slide, t: Theme, x, y, w=1.0, h=0.07, name="!!accent-bar"):
    if t.direction == "hud":
        box(slide, x, y + h / 2 - 0.006, w * 2.6, 0.012, fill=t.accent, alpha=0.35)
        return box(slide, x, y, w, h * 0.7, fill=t.accent, name=name)
    if t.direction == "editorial":
        return box(slide, x, y, w * 1.4, 0.02, fill=t.text, alpha=0.9, name=name)
    if t.direction == "swiss":
        return box(slide, x, y, w, h * 1.3, fill=t.accent, name=name)
    if t.direction == "brutal":
        return box(slide, x, y, w * 1.3, h * 2.2, fill=t.accent, line=t.text, line_w=2.0,
                   shadow="hard", theme=t, name=name)
    return box(slide, x, y, w, h, grad=[(0, t.accent, 1.0), (1, t.secondary, 1.0)], radius=h / 2,
               name=name)


# ═══════════════════════════════════════════════
# Images
# ═══════════════════════════════════════════════

@lru_cache(maxsize=64)
def _prep_image_bytes(path: str, w: float, h: float, fade: str | None, darken: float,
                      darken_to: str) -> bytes | None:
    try:
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    except Exception as e:
        logger.warning("deck_image_open_failed", path=path, error=str(e))
        return None

    # Crop to the frame's aspect ratio (biased slightly upward — keeps faces/skylines)
    ratio = w / h
    iw, ih = im.size
    if iw / ih > ratio:
        nw = int(ih * ratio)
        left = (iw - nw) // 2
        im = im.crop((left, 0, left + nw, ih))
    else:
        nh = int(iw / ratio)
        top = int((ih - nh) * 0.35)
        im = im.crop((0, top, iw, top + nh))

    px_w = min(int(w * 150), im.width)
    im = im.resize((px_w, max(1, int(px_w / ratio))), Image.LANCZOS)

    if darken > 0:
        im = Image.blend(im, Image.new("RGB", im.size, "#" + _hex(darken_to)), darken)

    buf = io.BytesIO()
    if fade:
        grad = Image.linear_gradient("L")              # 0 at top → 255 at bottom
        if fade == "left":                              # dissolves toward its left edge
            grad = grad.rotate(90, expand=True)
        elif fade == "right":
            grad = grad.rotate(90, expand=True).transpose(Image.FLIP_LEFT_RIGHT)
        elif fade == "bottom":
            grad = grad.transpose(Image.FLIP_TOP_BOTTOM)
        mask = grad.resize(im.size).point(lambda v: min(255, int(v * 1.8)))
        im = im.convert("RGBA")
        im.putalpha(mask)
        im.save(buf, "PNG", optimize=False, compress_level=3)
    else:
        im.save(buf, "JPEG", quality=86, optimize=True, progressive=True)
    return buf.getvalue()


def picture(slide, path, x, y, w, h, *, radius=0.0, fade=None, darken=0.0, darken_to="#000000",
            name=None, theme=None, shadow=None):
    if not path:
        return None
    data = _prep_image_bytes(path, round(w, 3), round(h, 3), fade, darken, darken_to)
    if not data:
        return None
    pic = slide.shapes.add_picture(io.BytesIO(data), Inches(x), Inches(y), Inches(w), Inches(h))
    if radius:
        geom = pic._element.spPr.find(qn("a:prstGeom"))
        geom.set("prst", "roundRect")
        av = geom.find(qn("a:avLst"))
        if av is None:
            av = etree.SubElement(geom, qn("a:avLst"))
        for gd in list(av):
            av.remove(gd)
        adj = min(0.5, radius / min(w, h))
        etree.SubElement(av, qn("a:gd"), name="adj", fmla=f"val {int(adj * 100000)}")
    if shadow:
        _effects(pic, shadow, 0, theme)
    if name:
        pic.name = name
    return pic


# ═══════════════════════════════════════════════
# Slide chrome
# ═══════════════════════════════════════════════

_BLOB_POSITIONS = [
    ((7.6, -2.6, 7.5), (-2.4, 4.4, 5.2)),
    ((-2.8, -3.0, 7.0), (9.4, 4.0, 5.0)),
    ((8.8, 2.6, 6.4), (-1.8, -2.2, 4.6)),
    ((3.2, -4.4, 7.8), (-2.6, 4.8, 4.4)),
    ((9.6, -1.4, 5.6), (2.0, 5.2, 4.8)),
]


def background(slide, t: Theme, idx: int):
    special = _BACKGROUNDS.get(t.direction)
    if special:
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = _rgb(t.grad_start)
        special(slide, t, idx)
        return
    # Solid base + a huge soft-edged light pool. (PowerPoint bands linear gradients between
    # near-black stops into visible hard seams; soft edges render smoothly.)
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = _rgb(t.grad_start)
    if t.grad_end.lower() != t.grad_start.lower():
        box(slide, -4.0, -5.0, 15.0, 12.0, shape=MSO_SHAPE.OVAL, fill=t.grad_end, alpha=0.9,
            soft_edge=3.2, name="!!bg-pool")

    if t.card["blobs"]:
        (ax, ay, ad), (bx, by, bd) = _BLOB_POSITIONS[idx % len(_BLOB_POSITIONS)]
        a = 0.20 if not t.is_light else 0.16
        box(slide, ax, ay, ad, ad, shape=MSO_SHAPE.OVAL, fill=t.accent, alpha=a,
            soft_edge=ad * 0.22, name="!!glow-a")
        box(slide, bx, by, bd, bd, shape=MSO_SHAPE.OVAL, fill=t.secondary, alpha=a * 0.8,
            soft_edge=bd * 0.22, name="!!glow-b")
    elif t.mode in ("bauhaus", "memphis"):
        # Bold geometric motif instead of soft glows
        # Kept to the right edge / corners so they never collide with titles or body text
        circles = [(11.3, -1.1), (11.9, 5.95), (11.9, 2.2), (10.9, -1.3)]
        squares = [(12.75, 4.6), (12.75, 1.2), (12.75, 6.3), (12.75, 3.4)]
        gx, gy = circles[idx % len(circles)]
        sx, sy = squares[idx % len(squares)]
        box(slide, gx, gy, 2.6, 2.6, shape=MSO_SHAPE.OVAL, fill=t.accent, name="!!geo-a")
        box(slide, sx, sy, 0.9, 0.9, fill=t.secondary, name="!!geo-b")


def footer(slide, t: Theme, idx: int, total: int, deck_title: str, x0: float = M, x1: float = SW - M):
    w = min(8.0, x1 - x0 - 2.2)
    max_chars = int(w * 72 / (9 * 0.62 + 1.5))  # 9pt caps + 1.5pt tracking per char
    label = deck_title if len(deck_title) <= max_chars else deck_title[:max_chars - 1].rstrip() + "…"
    font = t.font_mono if t.direction == "hud" else t.font_body
    page = f"[ {idx + 1:02d} / {total:02d} ]" if t.direction == "hud" else f"{idx + 1:02d} / {total:02d}"
    if t.direction == "editorial":
        box(slide, x0, 6.92, x1 - x0, 0.01, fill=t.text, alpha=0.4)
    text(slide, x0, 7.02, w, 0.25, label, size=9, color=t.muted, font=font,
         tracking=1.5, caps=True)
    text(slide, x1 - 2.0, 7.02, 2.0, 0.25, page, size=9,
         color=t.muted, font=font, align="r", tracking=1.5)


def header(slide, t: Theme, sd: dict, *, x=M, w=SW - 2 * M, title_size=34) -> float:
    """Kicker + title + optional subtitle. Returns the y where content can start."""
    special = _HEADERS.get(t.direction)
    if special:
        return special(slide, t, sd, x=x, w=w, title_size=title_size)
    kicker(slide, t, x, 0.62, sd.get("kicker"), w=w)
    title = sd.get("title", "")
    tsize = fit_size(title, w, 1.0, title_size, 24, char_w=t.title_cw)
    text(slide, x, 0.92, w, 1.0, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="t", line_spacing=0.95, name="!!title")
    lines = max(1, math.ceil(len(title) / max(1, int(w * 72 / (tsize * t.title_cw)))))
    y = 0.92 + lines * tsize * 1.18 / 72 + 0.12
    sub = sd.get("subtitle", "")
    if sub:
        text(slide, x, y, w, 0.5, sub, size=16, color=t.muted, font=t.font_body, min_size=12)
        y += 0.5
    return max(y + 0.25, 2.05)


# ═══════════════════════════════════════════════
# Layouts
# ═══════════════════════════════════════════════

def layout_title(s, t, sd, ctx):
    img = ctx["image"]
    hero_x = 5.8
    if img and picture(s, img, hero_x, 0, SW - hero_x, SH, fade="left", name="!!hero"):
        text_w = 6.4
    else:
        # Abstract art panel: layered gradient orbs
        box(s, 7.2, 0.9, 5.6, 5.6, shape=MSO_SHAPE.OVAL,
            grad=[(0, t.accent, 0.95), (1, t.secondary, 0.85)], grad_angle=45, soft_edge=0.25,
            name="!!hero")
        box(s, 6.5, 0.3, 6.8, 6.8, shape=MSO_SHAPE.OVAL, line=t.text, line_alpha=0.18, line_w=1.0)
        box(s, 6.0, -0.2, 7.8, 7.8, shape=MSO_SHAPE.OVAL, line=t.text, line_alpha=0.08, line_w=0.75)
        text_w = 6.2

    kicker(s, t, M, 1.75, sd.get("kicker") or ctx["date"], w=text_w)
    title = sd.get("title", "")
    tsize = fit_size(title, text_w, 2.5, 58, 34, line_h=1.05, char_w=t.title_cw)
    text(s, M, 2.15, text_w, 2.55, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="b", line_spacing=0.92, name="!!title")
    accent_bar(s, t, M, 4.95, 1.3, 0.08)
    if sd.get("subtitle"):
        text(s, M, 5.2, text_w - 0.4, 0.9, sd["subtitle"], size=20, color=t.muted,
             font=t.font_body, min_size=14, line_spacing=1.1)
    text(s, M, 6.85, 6.0, 0.3, f"ASTRYX  ·  {ctx['date']}  ·  {ctx['total']} SLIDES", size=9,
         color=t.muted, font=t.font_body, tracking=2.0)


def layout_agenda(s, t, sd, ctx):
    kicker(s, t, M, 0.62, sd.get("kicker") or "AGENDA")
    text(s, M, 0.95, 4.2, 2.6, sd.get("title") or "What we'll cover", size=40, min_size=28,
         color=t.text, font=t.font_title, bold=True, line_spacing=0.95, name="!!title")
    accent_bar(s, t, M, 3.75, 1.0)
    items = ctx["agenda"][:7]
    top, bottom = 0.85, CONTENT_BOTTOM
    row_h = min(0.85, (bottom - top) / max(1, len(items)))
    x0 = 5.6
    for i, item in enumerate(items):
        y = top + i * row_h
        text(s, x0, y, 0.9, row_h, f"{i + 1:02d}", size=22, color=t.accent_ink, font=t.font_title,
             bold=True, anchor="m")
        text(s, x0 + 1.0, y, SW - M - x0 - 1.0, row_h, item, size=19, min_size=13, color=t.text,
             font=t.font_body, anchor="m")
        if i < len(items) - 1:
            box(s, x0, y + row_h - 0.01, SW - M - x0, 0.012, fill=t.border, alpha=0.15)


def _bullet_list(s, t, x, y, w, h, bullets, *, numbered=False):
    bullets = bullets[:6]
    n = max(1, len(bullets))
    gap = 0.18
    row_h = min(1.35, (h - gap * (n - 1)) / n)
    for i, b in enumerate(bullets):
        by = y + i * (row_h + gap)
        if numbered:
            text(s, x, by, 0.6, 0.4, f"{i + 1:02d}", size=15, color=t.accent_ink, font=t.font_title,
                 bold=True)
        else:
            marker(s, t, x + 0.02, by + 0.1)
        rich_point(s, t, x + 0.55, by, w - 0.55, row_h, b, size=17)


def layout_split(s, t, sd, ctx):
    img = ctx["image"]
    right = ctx["idx"] % 2 == 1
    img_w = 5.5
    if not img:
        return layout_content(s, t, sd, ctx)
    inset = t.mode in ("glass", "holo", "aurora", "clay", "y2k", "neu", "mesh")
    if inset:
        ix = SW - img_w - 0.5 if right else 0.5
        picture(s, img, ix, 0.5, img_w, SH - 1.0, radius=t.card["radius"] + 0.08,
                shadow=t.card["shadow"] if t.card["shadow"] != "none" else None, theme=t,
                name="!!media")
    else:
        ix = SW - img_w if right else 0
        picture(s, img, ix, 0, img_w, SH, name="!!media")
        if t.direction == "hud":
            brackets(s, t, ix + 0.3, 0.45, img_w - 0.6, SH - 0.9, arm=0.35, th=0.03, prefix="!!media-frame")
    tx = M if right else img_w + 0.7
    tw = SW - img_w - M - 0.7
    ctx["footer_span"] = (tx, tx + tw)
    top = header(s, t, sd, x=tx, w=tw, title_size=32)
    _bullet_list(s, t, tx, top, tw, CONTENT_BOTTOM - top, sd.get("bullets", []))


def layout_content(s, t, sd, ctx):
    top = header(s, t, sd)
    bullets = sd.get("bullets", [])[:6]
    if len(bullets) <= 3:
        _bullet_list(s, t, M, top, SW - 2 * M, CONTENT_BOTTOM - top, bullets, numbered=True)
        return
    cols = 2
    rows = math.ceil(len(bullets) / cols)
    col_w = (SW - 2 * M - 0.6) / cols
    row_h = (CONTENT_BOTTOM - top) / rows
    for i, b in enumerate(bullets):
        cx = M + (i % cols) * (col_w + 0.6)
        cy = top + (i // cols) * row_h
        box(s, cx, cy, col_w, 0.012, fill=t.border, alpha=0.18)
        text(s, cx, cy + 0.15, 0.7, 0.45, f"{i + 1:02d}", size=20, color=t.accent_ink,
             font=t.font_title, bold=True)
        rich_point(s, t, cx + 0.8, cy + 0.17, col_w - 0.8, row_h - 0.3, b, size=16)


def layout_bento(s, t, sd, ctx):
    top = header(s, t, sd)
    bullets = sd.get("bullets", []) or [sd.get("subtitle", "")]
    gap = 0.25
    full_w = SW - 2 * M
    hero_w = full_w * 0.52
    h = CONTENT_BOTTOM - top
    img = ctx["image"]

    hero = card(s, t, M, top, hero_w, h, emphasis=True, name="!!bento-hero")
    _ = hero
    box(s, M, top, hero_w, h, grad=[(0, t.accent, 0.22), (1, t.secondary, 0.0)], grad_angle=135,
        radius=t.card["radius"] or None)
    pad = 0.35
    text(s, M + pad, top + pad, 2.0, 0.3, "01", size=12, color=t.accent_ink, font=t.font_body,
         bold=True, tracking=2.5)
    if img:
        img_h = h * 0.45
        rich_point(s, t, M + pad, top + pad + 0.4, hero_w - 2 * pad, h - img_h - pad * 2 - 0.5,
                   bullets[0], size=22)
        picture(s, img, M + pad, top + h - img_h - pad, hero_w - 2 * pad, img_h,
                radius=max(0.0, t.card["radius"] - 0.06))
    else:
        rich_point(s, t, M + pad, top + pad + 0.4, hero_w - 2 * pad, h - pad * 2 - 0.4,
                   bullets[0], size=26)

    rest = bullets[1:4] or [sd.get("subtitle") or ""]
    rx = M + hero_w + gap
    rw = full_w - hero_w - gap
    ch = (h - gap * (len(rest) - 1)) / len(rest)
    for i, b in enumerate(rest):
        cy = top + i * (ch + gap)
        card(s, t, rx, cy, rw, ch, name=f"!!bento-{i}")
        text(s, rx + pad, cy + 0.28, 1.0, 0.3, f"{i + 2:02d}", size=12, color=t.accent_ink,
             font=t.font_body, bold=True, tracking=2.5)
        rich_point(s, t, rx + pad, cy + 0.62, rw - 2 * pad, ch - 0.85, b, size=16)


def layout_cards(s, t, sd, ctx):
    top = header(s, t, sd)
    bullets = sd.get("bullets", [])[:6]
    n = len(bullets)
    cols = n if n <= 4 else 3
    rows = math.ceil(n / cols)
    gap = 0.3
    cw = (SW - 2 * M - gap * (cols - 1)) / cols
    avail = CONTENT_BOTTOM - top
    ch = min(3.6 if rows == 1 else 2.3, (avail - gap * (rows - 1)) / rows)
    top += (avail - (ch * rows + gap * (rows - 1))) / 2
    for i, b in enumerate(bullets):
        cx = M + (i % cols) * (cw + gap)
        cy = top + (i // cols) * (ch + gap)
        card(s, t, cx, cy, cw, ch, name=f"!!card-{i}")
        color = t.accent if i % 2 == 0 else t.secondary
        badge = box(s, cx + 0.3, cy + 0.3, 0.5, 0.5, shape=MSO_SHAPE.OVAL, fill=color)
        tf = badge.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = str(i + 1)
        _style_run(r, size=14, color="#0b0b0f" if _rel_lum(color) > 0.45 else "#ffffff",
                   font=t.font_title, bold=True)
        rich_point(s, t, cx + 0.3, cy + 1.05, cw - 0.6, ch - 1.3, b, size=18 if rows == 1 else 15)


def layout_process(s, t, sd, ctx):
    top = header(s, t, sd)
    steps = sd.get("bullets", [])[:5]
    n = max(1, len(steps))
    col_w = (SW - 2 * M) / n
    step_h = min(2.9, CONTENT_BOTTOM - top - 1.25)
    line_y = top + max(0.55, (CONTENT_BOTTOM - top - step_h - 1.25) / 2 + 0.55)
    box(s, M + col_w / 2, line_y - 0.02, col_w * (n - 1), 0.04,
        grad=[(0, t.accent, 1.0), (1, t.secondary, 1.0)], name="!!process-line")
    for i, st in enumerate(steps):
        cx = M + i * col_w + col_w / 2
        node = box(s, cx - 0.42, line_y - 0.42, 0.84, 0.84, shape=MSO_SHAPE.OVAL,
                   fill=t.bg, line=t.accent if i % 2 == 0 else t.secondary, line_w=2.5)
        tf = node.text_frame
        tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        p = tf.paragraphs[0]
        p.alignment = PP_ALIGN.CENTER
        r = p.add_run()
        r.text = f"{i + 1:02d}"
        _style_run(r, size=16, color=t.accent_ink, font=t.font_title, bold=True)
        card(s, t, M + i * col_w + 0.12, line_y + 0.7, col_w - 0.24, step_h, name=f"!!step-{i}")
        rich_point(s, t, M + i * col_w + 0.35, line_y + 0.95, col_w - 0.7, step_h - 0.45, st,
                   size=17, align="l")


def layout_timeline(s, t, sd, ctx):
    top = header(s, t, sd)
    events = sd.get("bullets", [])[:6]
    n = max(1, len(events))
    col_w = (SW - 2 * M) / n
    mid = top + (CONTENT_BOTTOM - top) / 2
    box(s, M, mid - 0.015, SW - 2 * M, 0.03, grad=[(0, t.accent, 1.0), (1, t.secondary, 0.6)],
        name="!!timeline-axis")
    half = (CONTENT_BOTTOM - top) / 2 - 0.35
    for i, ev in enumerate(events):
        head, detail = split_point(ev)
        cx = M + i * col_w + col_w / 2
        box(s, cx - 0.12, mid - 0.12, 0.24, 0.24, shape=MSO_SHAPE.OVAL,
            fill=t.accent if i % 2 == 0 else t.secondary, line=t.bg, line_w=3)
        up = i % 2 == 0
        box(s, cx - 0.006, mid - 0.3 if up else mid + 0.12, 0.012, 0.18, fill=t.border, alpha=0.3)
        y = top if up else mid + 0.35
        anchor = "b" if up else "t"
        head = head or f"{i + 1:02d}"
        hs = fit_size(head, col_w - 0.2, 0.5, 22, 13, char_w=t.title_cw)
        if up:
            text(s, cx - col_w / 2 + 0.1, y, col_w - 0.2, half - 0.5, detail, size=14, min_size=10,
                 color=t.muted, font=t.font_body, align="c", anchor=anchor)
            text(s, cx - col_w / 2 + 0.1, y + half - 0.5, col_w - 0.2, 0.5, head, size=hs,
                 color=t.accent_ink, font=t.font_title, bold=True, align="c", anchor="b")
        else:
            text(s, cx - col_w / 2 + 0.1, y, col_w - 0.2, 0.5, head, size=hs, color=t.accent_ink,
                 font=t.font_title, bold=True, align="c")
            text(s, cx - col_w / 2 + 0.1, y + 0.55, col_w - 0.2, half - 0.55, detail, size=14,
                 min_size=10, color=t.muted, font=t.font_body, align="c")


def layout_bigstat(s, t, sd, ctx):
    stat = sd.get("stat") or {}
    value, label = str(stat.get("value", "")), str(stat.get("label", ""))
    kicker(s, t, M, 0.62, sd.get("kicker") or "BY THE NUMBERS")
    box(s, M - 0.6, 1.2, 6.4, 6.4, shape=MSO_SHAPE.OVAL, fill=t.accent, alpha=0.12,
        soft_edge=1.4, name="!!stat-glow")
    vsize = fit_size(value, 6.4, 2.6, 150, 40, line_h=1.05, char_w=0.68)
    text(s, M, 1.35, 6.4, 2.6, value, size=vsize, color=t.accent_ink, font=t.font_title,
         bold=True, anchor="b", line_spacing=0.85, name="!!stat")
    text(s, M, 4.15, 6.0, 0.9, label, size=16, min_size=11, color=t.muted, font=t.font_body,
         bold=True, tracking=1.5, caps=True)
    text(s, M, 5.15, 5.8, 1.5, sd.get("title", ""), size=24, min_size=16, color=t.text,
         font=t.font_title, bold=True, name="!!title")

    rx, rw = 7.6, SW - 7.6 - M
    pts = sd.get("bullets", [])[:3]
    if pts:
        rh = min(1.7, (CONTENT_BOTTOM - 1.3) / len(pts))
        for i, b in enumerate(pts):
            y = 1.3 + i * rh
            box(s, rx, y, rw, 0.012, fill=t.border, alpha=0.2)
            rich_point(s, t, rx, y + 0.22, rw, rh - 0.35, b, size=17)


def layout_kpi(s, t, sd, ctx):
    top = header(s, t, sd)
    stats = (sd.get("stats") or [])[:4]
    n = max(1, len(stats))
    gap = 0.3
    tw = (SW - 2 * M - gap * (n - 1)) / n
    th = 2.35
    for i, st in enumerate(stats):
        x = M + i * (tw + gap)
        card(s, t, x, top, tw, th, name=f"!!kpi-{i}", emphasis=(i == 0))
        box(s, x, top + 0.0, tw, 0.06, fill=t.accent if i % 2 == 0 else t.secondary,
            radius=0.03)
        val = str(st.get("value", ""))
        vsize = fit_size(val, tw - 0.7, 0.95, 54, 20, line_h=1.0, char_w=0.64)  # stays on one line
        text(s, x + 0.35, top + 0.35, tw - 0.7, 1.15, val, size=vsize,
             color=t.accent_ink, font=t.font_title, bold=True, anchor="b", line_spacing=0.9)
        text(s, x + 0.35, top + 1.6, tw - 0.7, 0.55, str(st.get("label", "")), size=13, min_size=9,
             color=t.muted, font=t.font_body, bold=True, tracking=1.0, caps=True)
    bullets = sd.get("bullets", [])[:4]
    by = top + th + 0.45
    if bullets:
        cols = 2 if len(bullets) > 1 else 1
        cw = (SW - 2 * M - 0.6 * (cols - 1)) / cols
        rows = math.ceil(len(bullets) / cols)
        rh = (CONTENT_BOTTOM - by) / rows
        for i, b in enumerate(bullets):
            cx = M + (i % cols) * (cw + 0.6)
            cy = by + (i // cols) * rh
            box(s, cx, cy, 0.035, min(rh - 0.15, 1.1), fill=t.accent)
            rich_point(s, t, cx + 0.3, cy, cw - 0.3, rh - 0.1, b, size=16)


def layout_quote(s, t, sd, ctx):
    q = sd.get("quote") or {}
    quote = str(q.get("text") or sd.get("title", ""))
    author = str(q.get("author", ""))
    text(s, M - 0.1, 0.1, 3, 2.6, "“", size=240, color=t.accent, font="Georgia", bold=True,
         alpha=0.55, name="!!quote-mark")
    qsize = fit_size(quote, SW - 2 * M - 1.0, 3.4, 40, 22, line_h=1.25)
    text(s, M + 0.5, 1.9, SW - 2 * M - 1.0, 3.4, quote, size=qsize, color=t.text,
         font=t.font_title, bold=True, anchor="m", line_spacing=1.1, name="!!title")
    accent_bar(s, t, M + 0.5, 5.6, 0.9)
    if author:
        text(s, M + 0.5, 5.8, 9, 0.4, author, size=13, color=t.accent_ink, font=t.font_body,
             bold=True, tracking=2.5, caps=True)
    if sd.get("kicker"):
        text(s, M + 0.5, 6.25, 9, 0.35, sd.get("kicker"), size=11, color=t.muted,
             font=t.font_body, tracking=2.0, caps=True)


def layout_comparison(s, t, sd, ctx):
    top = header(s, t, sd)
    left, right = sd.get("left") or {}, sd.get("right") or {}
    gap = 0.9
    cw = (SW - 2 * M - gap) / 2
    h = CONTENT_BOTTOM - top
    for i, side in enumerate((left, right)):
        x = M + i * (cw + gap)
        color = t.accent if i == 0 else t.secondary
        card(s, t, x, top, cw, h, name=f"!!compare-{i}")
        box(s, x, top, cw, 0.08, fill=color, radius=0.04)
        text(s, x + 0.4, top + 0.3, cw - 0.8, 0.6, side.get("title", ""), size=24, min_size=16,
             color=ensure_contrast(color, t.bg, 3.4), font=t.font_title, bold=True)
        pts = list(side.get("points") or [])[:4]
        ph = (h - 1.2) / max(1, len(pts))
        for j, pt in enumerate(pts):
            py = top + 1.05 + j * ph
            marker(s, t, x + 0.42, py + 0.08, color)
            rich_point(s, t, x + 0.75, py, cw - 1.15, ph - 0.1, pt, size=16)
    vs = box(s, SW / 2 - 0.42, top + h / 2 - 0.42, 0.84, 0.84, shape=MSO_SHAPE.OVAL,
             grad=[(0, t.accent, 1.0), (1, t.secondary, 1.0)], grad_angle=45, name="!!vs")
    tf = vs.text_frame
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = "VS"
    _style_run(r, size=14, color=t.on_accent, font=t.font_title, bold=True)


def layout_matrix(s, t, sd, ctx):
    top = header(s, t, sd)
    pts = sd.get("bullets", [])[:4]
    gap = 0.25
    cw = (SW - 2 * M - gap) / 2
    ch = (CONTENT_BOTTOM - top - gap) / 2
    tints = [(t.accent, 0.28), (t.secondary, 0.20), (t.secondary, 0.10), (t.accent, 0.06)]
    for i, pt in enumerate(pts):
        x = M + (i % 2) * (cw + gap)
        y = top + (i // 2) * (ch + gap)
        card(s, t, x, y, cw, ch, name=f"!!quad-{i}")
        color, a = tints[i]
        box(s, x, y, cw, ch, fill=color, alpha=a, radius=t.card["radius"] or None)
        rich_point(s, t, x + 0.4, y + 0.3, cw - 0.8, ch - 0.6, pt, size=17)


def _num(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else None


def layout_chart(s, t, sd, ctx):
    top = header(s, t, sd)
    ch_spec = sd.get("chart") or {}
    data = [(str(d.get("label", "")), _num(d.get("value"))) for d in ch_spec.get("data", [])]
    data = [(l, v) for l, v in data if v is not None][:8]
    kind = str(ch_spec.get("type", "column")).lower()
    xl = {
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
        "doughnut": XL_CHART_TYPE.DOUGHNUT,
        "pie": XL_CHART_TYPE.DOUGHNUT,
    }.get(kind, XL_CHART_TYPE.COLUMN_CLUSTERED)
    is_donut = xl == XL_CHART_TYPE.DOUGHNUT

    cd = CategoryChartData()
    cd.categories = [l for l, _ in data]
    cd.add_series(ch_spec.get("title") or sd.get("title", "Series"), [v for _, v in data])

    chart_w = 7.6 if sd.get("bullets") else SW - 2 * M
    h = CONTENT_BOTTOM - top
    card(s, t, M, top, chart_w, h, name="!!chart-card")
    gf = s.shapes.add_chart(xl, Inches(M + 0.25), Inches(top + 0.2), Inches(chart_w - 0.5),
                            Inches(h - 0.4), cd)
    chart = gf.chart
    chart.font.size = Pt(12)
    chart.font.name = t.font_body
    chart.font.color.rgb = _rgb(t.muted)
    chart.has_title = False
    plot = chart.plots[0]
    values = [v for _, v in data]
    peak = values.index(max(values)) if values else -1
    palette = [t.accent, t.secondary, mix(t.accent, t.secondary, 0.5), mix(t.accent, t.bg, 0.45),
               mix(t.secondary, t.bg, 0.45), mix(t.accent, t.text, 0.4), mix(t.secondary, t.text, 0.4),
               mix(t.accent, t.bg, 0.7)]

    if is_donut:
        chart.has_legend = True
        chart.legend.position = XL_LEGEND_POSITION.RIGHT
        chart.legend.include_in_layout = False
        chart.legend.font.color.rgb = _rgb(t.text)
        chart.legend.font.size = Pt(13)
        for i, pt in enumerate(plot.series[0].points):
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = _rgb(palette[i % len(palette)])
            pt.format.line.color.rgb = _rgb(t.bg)
        hole = chart._chartSpace.find(".//" + qn("c:holeSize"))
        if hole is not None:
            hole.set("val", "62")
        plot.has_data_labels = True
        plot.data_labels.show_percentage = False
        plot.data_labels.show_value = True
        plot.data_labels.font.color.rgb = _rgb(t.on_accent)
        plot.data_labels.font.bold = True
    else:
        chart.has_legend = False
        ser = plot.series[0]
        plot.has_data_labels = True
        dl = plot.data_labels
        dl.font.color.rgb = _rgb(t.text)
        dl.font.bold = True
        dl.font.size = Pt(13)
        if xl == XL_CHART_TYPE.LINE_MARKERS:
            ser.format.line.color.rgb = _rgb(t.accent)
            ser.format.line.width = Pt(3.5)
            ser.smooth = True
            ser.marker.size = 10
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = _rgb(t.accent)
            ser.marker.format.line.color.rgb = _rgb(t.bg)
            dl.position = XL_LABEL_POSITION.ABOVE
        else:
            plot.gap_width = 55
            dl.position = XL_LABEL_POSITION.OUTSIDE_END
            for i, pt in enumerate(ser.points):
                pt.format.fill.solid()
                pt.format.fill.fore_color.rgb = _rgb(t.accent if i == peak else mix(t.accent, t.bg, 0.5))
        va = chart.value_axis
        va.visible = False
        va.has_major_gridlines = False
        ca = chart.category_axis
        ca.has_major_gridlines = False
        ca.format.line.color.rgb = _rgb(mix(t.text, t.bg, 0.7))
        ca.tick_labels.font.color.rgb = _rgb(t.text)
        ca.tick_labels.font.size = Pt(12)
        if xl == XL_CHART_TYPE.BAR_CLUSTERED:
            try:
                ca.reverse_order = True
            except Exception:
                pass

    pts = sd.get("bullets", [])[:3]
    if pts:
        rx = M + chart_w + 0.5
        rw = SW - M - rx
        kicker(s, t, rx, top + 0.05, "KEY TAKEAWAYS", w=rw, name=None)
        rh = (CONTENT_BOTTOM - top - 0.55) / len(pts)
        for i, b in enumerate(pts):
            y = top + 0.55 + i * rh
            box(s, rx, y, rw, 0.012, fill=t.border, alpha=0.2)
            rich_point(s, t, rx, y + 0.18, rw, rh - 0.3, b, size=15)


def layout_statement(s, t, sd, ctx):
    img = ctx["image"]
    if img:
        picture(s, img, 0, 0, SW, SH, darken=0.58, darken_to=t.bg, name="!!media")
        box(s, 0, 0, SW, SH, grad=[(0, t.bg, 0.85), (0.6, t.bg, 0.2), (1, t.bg, 0.0)])
    kicker(s, t, M, 2.0, sd.get("kicker"), w=10)
    title = sd.get("title", "")
    tsize = fit_size(title, 10.5, 2.8, 60, 32, line_h=1.05, char_w=t.title_cw)
    text(s, M, 2.4, 10.5, 2.8, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         line_spacing=0.95, name="!!title")
    accent_bar(s, t, M, 5.35, 1.3, 0.08)
    if sd.get("subtitle"):
        text(s, M, 5.6, 9.5, 0.9, sd["subtitle"], size=19, min_size=13, color=t.muted,
             font=t.font_body)


def layout_closing(s, t, sd, ctx):
    box(s, SW / 2 - 3.5, SH / 2 - 3.5, 7, 7, shape=MSO_SHAPE.OVAL, line=t.text, line_alpha=0.10,
        line_w=1.0)
    box(s, SW / 2 - 2.6, SH / 2 - 2.6, 5.2, 5.2, shape=MSO_SHAPE.OVAL, line=t.accent,
        line_alpha=0.25, line_w=1.0)
    kicker(s, t, M, 1.35, sd.get("kicker") or "THANK YOU", w=SW - 2 * M, align="c")
    title = sd.get("title", "Thank you")
    tsize = fit_size(title, SW - 3.0, 1.9, 60, 32, line_h=1.05, char_w=t.title_cw)
    text(s, 1.5, 1.75, SW - 3.0, 1.9, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         align="c", anchor="m", line_spacing=0.95, name="!!title")
    accent_bar(s, t, SW / 2 - 0.65, 3.85, 1.3, 0.08)
    if sd.get("subtitle"):
        text(s, 2.0, 4.1, SW - 4.0, 0.8, sd["subtitle"], size=19, min_size=13, color=t.muted,
             font=t.font_body, align="c")
    chips = [split_point(b)[0] or split_point(b)[1] for b in sd.get("bullets", [])[:3]]
    chips = [c if len(c) <= 34 else c[:32].rstrip() + "…" for c in chips if c]
    if chips:
        widths = [min(3.8, 0.6 + len(c) * 0.11) for c in chips]
        gap = 0.25
        x = (SW - sum(widths) - gap * (len(widths) - 1)) / 2
        for c, w in zip(chips, widths):
            pill = box(s, x, 5.2, w, 0.55, fill=t.surface, alpha=max(0.5, t.card["alpha"]),
                       line=t.accent, line_alpha=0.6, line_w=1.0, radius=0.275)
            tf = pill.text_frame
            tf.margin_left = tf.margin_right = Inches(0.1)
            tf.margin_top = tf.margin_bottom = 0
            tf.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf.word_wrap = False
            p = tf.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER
            r = p.add_run()
            r.text = c
            _style_run(r, size=13, color=t.text, font=t.font_body, bold=True)
            x += w + gap


# ═══════════════════════════════════════════════
# Art-direction chrome: backgrounds, headers and signature slides
# ═══════════════════════════════════════════════

def _title_lines(title: str, w: float, tsize: float, char_w: float) -> int:
    cpl = max(1, int(w * 72 / (tsize * char_w)))
    return sum(_wrapped_lines(seg, cpl) for seg in title.split("\n"))


# idx 0 sits on the title-slide hero ring so Morph flows from the cover into slide 2
_RETICLE_POS = [(9.7, 3.75), (10.4, 4.2), (2.2, 5.6), (11.0, 1.5), (6.8, 6.4), (9.2, 6.0)]
_MESH_POS = [
    ((-3.0, -3.6, 9.5), (7.2, 1.6, 8.2), (2.4, 4.4, 6.0)),
    ((6.8, -4.0, 9.0), (-3.2, 2.2, 8.0), (8.4, 4.6, 5.6)),
    ((1.0, 2.8, 9.2), (8.6, -3.4, 7.8), (-2.6, -2.8, 5.8)),
    ((8.0, 2.4, 9.4), (-2.2, -3.8, 8.4), (3.4, -1.0, 5.2)),
]


def _bg_hud(s, t: Theme, idx: int):
    box(s, -4.0, -5.0, 15.0, 12.0, shape=MSO_SHAPE.OVAL, fill=t.grad_end, alpha=0.9, soft_edge=3.2,
        name="!!bg-pool")
    for i in range(1, 16):
        box(s, i * SW / 16, 0, 0.006, SH, fill=t.accent, alpha=0.05)
    for j in range(1, 9):
        box(s, 0, j * SH / 9, SW, 0.006, fill=t.accent, alpha=0.05)
    cx, cy = _RETICLE_POS[idx % len(_RETICLE_POS)]
    for k, (r, a, dashed) in enumerate(((3.1, 0.10, False), (2.55, 0.16, True), (1.6, 0.08, False))):
        ring = box(s, cx - r, cy - r, 2 * r, 2 * r, shape=MSO_SHAPE.OVAL, line=t.accent, line_alpha=a,
                   line_w=1.0, name=f"!!reticle-{k}")
        if dashed:
            ring.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    box(s, cx - 3.4, cy - 0.003, 6.8, 0.006, fill=t.accent, alpha=0.08, name="!!reticle-x")
    box(s, cx - 0.003, cy - 3.4, 0.006, 6.8, fill=t.accent, alpha=0.08, name="!!reticle-y")
    brackets(s, t, 0.28, 0.28, SW - 0.56, SH - 0.56, arm=0.4, th=0.03, alpha=0.55, prefix="!!frame")
    text(s, SW - 4.4, 0.36, 3.8, 0.22, f"ASTRYX // SYS-{idx + 1:02d}   ●  LINK STABLE", size=8,
         color=t.muted, font=t.font_mono, align="r", tracking=1.5, name="!!telemetry")


def _bg_editorial(s, t: Theme, idx: int):
    box(s, M, 0.42, SW - 2 * M, 0.012, fill=t.text, alpha=0.55, name="!!rule-top")
    text(s, SW - M - 3.0, 0.18, 3.0, 0.2, f"P. {idx + 1:02d}", size=8, color=t.muted, font=t.font_body,
         align="r", tracking=2.0, name="!!page")


def _bg_swiss(s, t: Theme, idx: int):
    text(s, SW - 6.6, 1.6, 6.3, 5.9, f"{idx + 1:02d}", size=320, color=t.text, font=t.font_title,
         bold=True, align="r", anchor="b", alpha=0.035, line_spacing=0.8, name="!!ghost-num")
    box(s, 0, 0, 0.22, SH, fill=t.accent, name="!!swiss-band")


def _bg_cinematic(s, t: Theme, idx: int):
    box(s, -4.0, -5.0, 15.0, 12.0, shape=MSO_SHAPE.OVAL, fill=t.grad_end, alpha=0.9, soft_edge=3.2,
        name="!!bg-pool")
    (ax, ay, ad), _ = _BLOB_POSITIONS[idx % len(_BLOB_POSITIONS)]
    box(s, ax, ay, ad, ad, shape=MSO_SHAPE.OVAL, fill=t.accent, alpha=0.09, soft_edge=ad * 0.25,
        name="!!glow-a")


def _bg_brutal(s, t: Theme, idx: int):
    circles = [(11.3, -1.3), (12.3, 2.4), (11.7, -1.7), (12.4, 3.6)]   # clear of footer + titles
    gx, gy = circles[idx % len(circles)]
    box(s, gx, gy, 2.6, 2.6, shape=MSO_SHAPE.OVAL, fill=t.secondary, line=t.text, line_w=2.5,
        name="!!geo-a")
    for i in range(2):
        for j in range(8):
            box(s, 0.18 + i * 0.2, 2.4 + j * 0.2, 0.07, 0.07, shape=MSO_SHAPE.OVAL, fill=t.text, alpha=0.5)


def _bg_mesh(s, t: Theme, idx: int):
    for (x, y, d), color, a, nm in zip(_MESH_POS[idx % len(_MESH_POS)],
                                        (t.accent, t.secondary, t.tertiary), (0.55, 0.5, 0.42), "abc"):
        box(s, x, y, d, d, shape=MSO_SHAPE.OVAL, fill=color, alpha=a, soft_edge=d * 0.3,
            name=f"!!mesh-{nm}")


_BACKGROUNDS = {
    "hud": _bg_hud, "editorial": _bg_editorial, "swiss": _bg_swiss,
    "cinematic": _bg_cinematic, "brutal": _bg_brutal, "mesh": _bg_mesh,
}


def _header_hud(slide, t: Theme, sd: dict, *, x, w, title_size) -> float:
    idx = sd.get("_idx", 0)
    kicker(slide, t, x, 0.62, sd.get("kicker") or f"SECTION {idx:02d}", w=w)
    title = sd.get("title", "")
    tw = w - 0.2
    tsize = fit_size(title, tw, 1.0, title_size, 24, char_w=t.title_cw)
    text(slide, x, 0.92, tw, 1.0, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="t", line_spacing=0.95, name="!!title")
    y = 0.92 + _title_lines(title, tw, tsize, t.title_cw) * tsize * 1.18 / 72 + 0.12
    if sd.get("subtitle"):
        text(slide, x, y, w, 0.5, sd["subtitle"], size=16, color=t.muted, font=t.font_body, min_size=12)
        y += 0.5
    box(slide, x, y + 0.08, w, 0.008, fill=t.accent, alpha=0.3, name="!!hud-rule")
    box(slide, x, y + 0.064, 0.55, 0.04, fill=t.accent, name="!!hud-tick")
    return max(y + 0.35, 2.05)


def _header_editorial(slide, t: Theme, sd: dict, *, x, w, title_size) -> float:
    idx = sd.get("_idx", 0)
    text(slide, x, 0.6, 1.1, 0.32, f"No. {idx:02d}", size=13, color=t.accent_ink, font=t.font_title,
         italic=True, name="!!folio")
    if sd.get("kicker"):
        text(slide, x + 1.15, 0.64, w - 1.15, 0.28, sd["kicker"], size=10, color=t.muted,
             font=t.font_body, tracking=3.0, caps=True, name="!!kicker")
    title = sd.get("title", "")
    tsize = fit_size(title, w, 1.1, title_size + 4, 26, char_w=t.title_cw)
    text(slide, x, 0.98, w, 1.1, title, size=tsize, color=t.text, font=t.font_title, anchor="t",
         line_spacing=0.95, name="!!title")
    y = 0.98 + _title_lines(title, w, tsize, t.title_cw) * tsize * 1.18 / 72 + 0.1
    if sd.get("subtitle"):
        text(slide, x, y, w, 0.5, sd["subtitle"], size=16, color=t.muted, font=t.font_title,
             italic=True, min_size=12)
        y += 0.5
    box(slide, x, y + 0.08, w, 0.012, fill=t.text, alpha=0.5, name="!!rule")
    return max(y + 0.35, 2.1)


def _header_swiss(slide, t: Theme, sd: dict, *, x, w, title_size) -> float:
    idx = sd.get("_idx", 0)
    num_w = 1.55
    text(slide, x, 0.5, num_w, 1.0, f"{idx:02d}", size=54, color=t.accent, font=t.font_title, bold=True,
         line_spacing=0.85, name="!!section-num")
    tx, tw = x + num_w, w - num_w
    kicker(slide, t, tx, 0.55, sd.get("kicker"), w=tw)
    title = sd.get("title", "")
    tsize = fit_size(title, tw, 1.0, title_size, 22, char_w=t.title_cw)
    text(slide, tx, 0.85, tw, 1.0, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="t", line_spacing=0.95, name="!!title")
    y = max(1.5, 0.85 + _title_lines(title, tw, tsize, t.title_cw) * tsize * 1.18 / 72 + 0.1)
    if sd.get("subtitle"):
        text(slide, tx, y, tw, 0.5, sd["subtitle"], size=15, color=t.muted, font=t.font_body, min_size=11)
        y += 0.5
    box(slide, x, y + 0.1, w, 0.05, fill=t.text, name="!!swiss-rule")
    return max(y + 0.4, 2.05)


_HEADERS = {"hud": _header_hud, "editorial": _header_editorial, "swiss": _header_swiss}


def _sticker_text(sp, value, *, size, color, font):
    tf = sp.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.25)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = value
    _style_run(r, size=size, color=color, font=font, bold=True)


def _title_hud(s, t, sd, ctx):
    img = ctx["image"]
    cx, cy, R = 9.7, 3.75, 2.6
    box(s, cx - R - 0.4, cy - R - 0.4, 2 * (R + 0.4), 2 * (R + 0.4), shape=MSO_SHAPE.OVAL, line=t.accent,
        line_alpha=0.18, line_w=0.75, name="!!hero-ring-o")
    box(s, cx - R, cy - R, 2 * R, 2 * R, shape=MSO_SHAPE.OVAL, line=t.accent, line_alpha=0.65, line_w=1.5,
        name="!!hero-ring")
    for k in range(36):
        ang = k * 10
        major = k % 3 == 0
        tl = 0.22 if major else 0.11
        rr = R + 0.12 + tl / 2
        tx = cx + rr * math.sin(math.radians(ang))
        ty = cy - rr * math.cos(math.radians(ang))
        tick = box(s, tx - 0.012, ty - tl / 2, 0.024, tl, fill=t.accent, alpha=0.8 if major else 0.4)
        tick.rotation = ang
    d = 2 * (R - 0.35)
    if not (img and picture(s, img, cx - d / 2, cy - d / 2, d, d, radius=d / 2, darken=0.2, darken_to=t.bg,
                            name="!!hero")):
        box(s, cx - d / 2, cy - d / 2, d, d, shape=MSO_SHAPE.OVAL,
            grad=[(0, t.accent, 0.85), (1, t.secondary, 0.6)], grad_angle=45, soft_edge=0.3, name="!!hero")
    box(s, cx + R * 0.707 - 0.09, cy - R * 0.707 - 0.09, 0.18, 0.18, shape=MSO_SHAPE.OVAL, fill=t.secondary,
        name="!!orbit-dot")

    text_w = 5.6
    text(s, M, 1.2, text_w, 0.25, "ASTRYX // BRIEFING PROTOCOL INITIALISED", size=9, color=t.muted,
         font=t.font_mono, tracking=1.5)
    kicker(s, t, M, 1.75, sd.get("kicker") or ctx["date"], w=text_w)
    title = sd.get("title", "")
    tsize = fit_size(title, text_w, 2.5, 54, 30, line_h=1.05, char_w=t.title_cw)
    text(s, M, 2.15, text_w, 2.55, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="b", line_spacing=0.92, name="!!title")
    accent_bar(s, t, M, 4.95, 1.3, 0.08)
    if sd.get("subtitle"):
        text(s, M, 5.2, text_w, 0.9, sd["subtitle"], size=18, color=t.muted, font=t.font_body,
             min_size=13, line_spacing=1.1)
    text(s, M, 6.55, 7.0, 0.25, f"STATUS ▲ ONLINE    SLIDES {ctx['total']:02d}    {ctx['date']}", size=9,
         color=t.muted, font=t.font_mono, tracking=1.5)


def _title_editorial(s, t, sd, ctx):
    img = ctx["image"]
    top_h = 4.0
    title = sd.get("title", "")
    if not (img and picture(s, img, 0, 0, SW, top_h, name="!!hero")):
        box(s, 0, 0, SW, top_h, fill=t.secondary, name="!!hero")
        text(s, M, 0.2, SW - 2 * M, top_h - 0.4, title[:1], size=280, color=t.bg, font=t.font_title,
             italic=True, alpha=0.14, anchor="m", align="r")
    text(s, M, top_h + 0.2, 7.0, 0.25, f"{sd.get('kicker') or 'Special edition'}  ·  {ctx['date']}", size=10,
         color=t.muted, font=t.font_body, tracking=3.0, caps=True, name="!!kicker")
    text(s, SW - M - 4.0, top_h + 0.2, 4.0, 0.25, f"{ctx['total']} pages", size=10, color=t.muted,
         font=t.font_body, tracking=3.0, caps=True, align="r")
    box(s, M, top_h + 0.55, SW - 2 * M, 0.014, fill=t.text, alpha=0.8, name="!!rule")
    tsize = fit_size(title, SW - 2 * M, 1.6, 64, 32, line_h=1.05, char_w=t.title_cw)
    text(s, M, top_h + 0.68, SW - 2 * M, 1.6, title, size=tsize, color=t.text, font=t.font_title,
         anchor="t", line_spacing=0.92, name="!!title")
    if sd.get("subtitle"):
        text(s, M, 6.45, SW - 2 * M - 2.0, 0.7, sd["subtitle"], size=16, min_size=12, color=t.muted,
             font=t.font_title, italic=True)


def _title_swiss(s, t, sd, ctx):
    bw = 4.7
    img = ctx["image"]
    box(s, 0, 0, bw, SH, fill=t.accent, name="!!hero")
    if img:
        picture(s, img, 0, SH * 0.52, bw, SH * 0.48, name="!!hero-img")
    text(s, 0.55, 0.55, bw - 1.0, 0.3, sd.get("kicker") or ctx["date"], size=11, color=t.on_accent,
         font=t.font_body, bold=True, tracking=3.0, caps=True)
    year = ctx["date"][-4:]
    ysize = fit_size(year, bw - 0.8, 1.2, 140, 48, line_h=0.9, char_w=0.8)  # digits: keep on one line
    text(s, 0.45, 0.95, bw - 0.8, 2.4, year, size=ysize, color=t.on_accent, font=t.font_title, bold=True,
         line_spacing=0.8, name="!!year")
    if not img:
        text(s, 0.55, SH - 1.1, bw - 1.0, 0.4, f"{ctx['total']} slides", size=12, color=t.on_accent,
             font=t.font_body, bold=True, tracking=3.0, caps=True)
    tx = bw + 0.6
    tw = SW - tx - M
    title = sd.get("title", "")
    tsize = fit_size(title, tw, 3.6, 56, 28, line_h=1.05, char_w=t.title_cw)
    text(s, tx, 0.9, tw, 3.9, title, size=tsize, color=t.text, font=t.font_title, bold=True, anchor="b",
         line_spacing=0.92, name="!!title")
    box(s, tx, 5.0, tw, 0.06, fill=t.text, name="!!swiss-rule")
    if sd.get("subtitle"):
        text(s, tx, 5.25, tw, 1.0, sd["subtitle"], size=18, min_size=12, color=t.muted, font=t.font_body)
    text(s, tx, 6.85, tw, 0.3, f"ASTRYX  ·  {ctx['date']}", size=9, color=t.muted, font=t.font_body,
         tracking=2.0)


def _title_cinematic(s, t, sd, ctx):
    img = ctx["image"]
    if img and picture(s, img, 0, 0, SW, SH, darken=0.5, darken_to=t.bg, name="!!hero"):
        box(s, 0, 0, SW, SH, grad=[(0, t.bg, 0.0), (0.55, t.bg, 0.35), (1, t.bg, 0.9)], grad_angle=90)
    else:
        box(s, SW / 2 - 4, SH / 2 - 3.2, 8, 6.4, shape=MSO_SHAPE.OVAL, fill=t.accent, alpha=0.16,
            soft_edge=2.0, name="!!hero")
    kicker(s, t, M, 2.25, sd.get("kicker") or ctx["date"], w=SW - 2 * M, align="c")
    title = sd.get("title", "")
    tsize = fit_size(title, SW - 2.4, 2.2, 66, 34, line_h=1.05, char_w=t.title_cw)
    text(s, 1.2, 2.6, SW - 2.4, 2.2, title, size=tsize, color=t.text, font=t.font_title, align="c",
         anchor="m", line_spacing=0.95, tracking=1.0, name="!!title")
    box(s, SW / 2 - 0.7, 5.0, 1.4, 0.014, fill=t.accent, name="!!accent-bar")
    if sd.get("subtitle"):
        text(s, 2.0, 5.2, SW - 4.0, 0.8, sd["subtitle"], size=18, min_size=13, color=t.muted,
             font=t.font_body, align="c")
    text(s, M, 6.55, SW - 2 * M, 0.25, f"An Astryx presentation  ·  {ctx['date']}", size=9, color=t.muted,
         font=t.font_body, tracking=5.0, caps=True, align="c")


def _title_brutal(s, t, sd, ctx):
    img = ctx["image"]
    if img:
        picture(s, img, 8.7, 2.9, 3.9, 3.6, name="!!hero-img", shadow="hard", theme=t)
    box(s, M, 1.25, 8.3, 4.5, fill=t.surface, line=t.text, line_w=3.0, shadow="hard", theme=t,
        name="!!hero-card")
    title = sd.get("title", "")
    tsize = fit_size(title, 7.4, 3.0, 58, 28, line_h=1.05, char_w=t.title_cw)
    text(s, M + 0.45, 1.55, 7.4, 3.0, title, size=tsize, color=t.text, font=t.font_title, bold=True,
         anchor="m", line_spacing=0.92, name="!!title")
    if sd.get("subtitle"):
        text(s, M + 0.45, 4.65, 7.4, 0.9, sd["subtitle"], size=17, min_size=12, color=t.muted,
             font=t.font_body)
    sticker = box(s, 9.55, 0.75, 2.6, 2.6, shape=MSO_SHAPE.OVAL, fill=t.accent, line=t.text, line_w=3.0,
                  shadow="hard", theme=t, name="!!sticker")
    sticker.rotation = -12
    _sticker_text(sticker, str(sd.get("kicker") or ctx["date"]).upper(), size=15, color=t.on_accent,
                  font=t.font_title)
    text(s, M, 6.3, 8.0, 0.3, f"ASTRYX  ·  {ctx['date']}  ·  {ctx['total']} SLIDES", size=10, color=t.text,
         font=t.font_body, bold=True, tracking=2.0)


def _statement_hud(s, t, sd, ctx):
    layout_statement(s, t, sd, ctx)
    brackets(s, t, M - 0.3, 1.65, SW - 2 * M + 0.6, 4.95, arm=0.35, th=0.03, prefix="!!stmt")


def _statement_editorial(s, t, sd, ctx):
    img = ctx["image"]
    w = SW - 2 * M
    if img and picture(s, img, SW - 4.6, 0, 4.6, SH, name="!!media"):
        w = SW - 4.6 - M - 0.6
    text(s, M, 1.3, w, 0.3, sd.get("kicker") or "In focus", size=10, color=t.accent_ink, font=t.font_body,
         tracking=3.0, caps=True, name="!!kicker")
    box(s, M, 1.7, w, 0.014, fill=t.text, alpha=0.8)
    title = sd.get("title", "")
    tsize = fit_size(title, w, 3.4, 54, 28, line_h=1.1, char_w=t.title_cw)
    text(s, M, 1.95, w, 3.4, title, size=tsize, color=t.text, font=t.font_title, italic=True, anchor="m",
         line_spacing=1.0, name="!!title")
    box(s, M, 5.55, w, 0.014, fill=t.text, alpha=0.8)
    if sd.get("subtitle"):
        text(s, M, 5.75, w, 0.8, sd["subtitle"], size=15, min_size=11, color=t.muted, font=t.font_body)


def _statement_swiss(s, t, sd, ctx):
    box(s, 0, 0, SW, SH, fill=t.accent, name="!!hero")
    if sd.get("kicker"):
        text(s, M, 1.6, 10, 0.3, sd["kicker"], size=11, color=t.on_accent, font=t.font_body, bold=True,
             tracking=3.0, caps=True, name="!!kicker")
    title = sd.get("title", "")
    tsize = fit_size(title, SW - 2 * M, 3.6, 66, 30, line_h=1.05, char_w=t.title_cw)
    text(s, M, 2.0, SW - 2 * M, 3.6, title, size=tsize, color=t.on_accent, font=t.font_title, bold=True,
         line_spacing=0.92, name="!!title")
    box(s, M, 5.75, 2.0, 0.08, fill=t.on_accent, name="!!accent-bar")
    if sd.get("subtitle"):
        text(s, M, 5.95, 10.5, 0.8, sd["subtitle"], size=18, min_size=12, color=t.on_accent,
             font=t.font_body, alpha=0.85)


def _closing_swiss(s, t, sd, ctx):
    sd = {**sd, "kicker": sd.get("kicker") or "Thank you"}
    _statement_swiss(s, t, {**sd, "subtitle": ""}, ctx)
    chips = [split_point(b)[0] or split_point(b)[1] for b in sd.get("bullets", [])[:3]]
    line = "   /   ".join(c for c in chips if c) or sd.get("subtitle", "")
    if line:
        text(s, M, 5.95, SW - 2 * M, 0.8, line, size=16, min_size=11, color=t.on_accent, font=t.font_body,
             bold=True)


_LAYOUT_OVERRIDES = {
    "hud": {"title": _title_hud, "statement": _statement_hud},
    "editorial": {"title": _title_editorial, "statement": _statement_editorial},
    "swiss": {"title": _title_swiss, "statement": _statement_swiss, "closing": _closing_swiss},
    "cinematic": {"title": _title_cinematic},
    "brutal": {"title": _title_brutal},
}


def _decor(s, t: Theme):
    """Overlay drawn above the slide content."""
    if t.direction == "cinematic":
        box(s, 0, 0, SW, 0.24, fill="#000000", name="!!letterbox-t")
        box(s, 0, SH - 0.24, SW, 0.24, fill="#000000", name="!!letterbox-b")


def _apply_title_weight(s, t: Theme):
    if t.title_bold:
        return
    for shp in s.shapes:
        if shp.name == "!!title" and shp.has_text_frame:
            for p in shp.text_frame.paragraphs:
                for r in p.runs:
                    r.font.bold = False


LAYOUTS = {
    "title": layout_title,
    "agenda": layout_agenda,
    "content_image": layout_split,
    "content": layout_content,
    "bento": layout_bento,
    "cards": layout_cards,
    "process": layout_process,
    "timeline": layout_timeline,
    "bigstat": layout_bigstat,
    "kpi": layout_kpi,
    "quote": layout_quote,
    "comparison": layout_comparison,
    "matrix": layout_matrix,
    "chart": layout_chart,
    "statement": layout_statement,
    "closing": layout_closing,
}

_NO_FOOTER = {"title", "statement", "closing"}


# ═══════════════════════════════════════════════
# Public entry
# ═══════════════════════════════════════════════

def render_deck(slides: list[dict], *, deck_title: str, style: dict, fonts: dict, layout_key: str,
                images: dict[str, str], output_path: str, date_label: str, direction: str = "aurora") -> str:
    """Render a normalized slide plan to output_path. Returns output_path."""
    t = build_theme(style, fonts, layout_key, direction)
    overrides = _LAYOUT_OVERRIDES.get(t.direction, {})
    prs = Presentation()
    prs.slide_width = Inches(SW)
    prs.slide_height = Inches(SH)
    blank = prs.slide_layouts[6]
    total = len(slides)
    agenda = [sd.get("title", "") for sd in slides[1:] if sd.get("layout") not in ("agenda", "closing")]

    for idx, sd in enumerate(slides):
        sd = {**sd, "_idx": idx}
        s = prs.slides.add_slide(blank)
        layout = sd.get("layout", "content")
        background(s, t, idx)
        ctx = {
            "idx": idx, "total": total, "date": date_label, "agenda": agenda,
            "image": images.get(sd.get("image_keyword", "")) or None,
        }
        chrome_count = len(s.shapes)
        try:
            (overrides.get(layout) or LAYOUTS.get(layout, layout_content))(s, t, sd, ctx)
        except Exception as e:
            # Never lose a slide to one bad field — rebuild it as a clean content slide
            logger.warning("deck_layout_failed", layout=layout, error=str(e))
            for shp in list(s.shapes)[chrome_count:]:
                shp._element.getparent().remove(shp._element)
            layout_content(s, t, sd, ctx)
        _apply_title_weight(s, t)
        _decor(s, t)
        if layout not in _NO_FOOTER:
            footer(s, t, idx, total, deck_title, *ctx.get("footer_span", (M, SW - M)))
        if idx > 0:
            _add_morph_transition(s)
        notes = sd.get("notes")
        if notes:
            s.notes_slide.notes_text_frame.text = str(notes)

    prs.core_properties.title = deck_title
    prs.core_properties.author = "Astryx"
    prs.save(output_path)
    return output_path
