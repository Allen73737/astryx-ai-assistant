"""PowerPoint Generation Core — Ultra Premium Desktop Automation via COM.

Pipeline:
1. Silently fetches data and images in the background (invisible to user).
2. Launches Microsoft PowerPoint on the desktop with intelligent fallback.
3. Builds every slide LIVE so the user watches each element appear in real-time.
4. Runs a slideshow preview for the user to review before saving manually.
"""

import os
import re
import random
import logging
import json
import time
import glob
import subprocess
import httpx
import urllib.parse
import structlog
import win32com.client
import win32gui
import win32con
import pythoncom
import threading
import asyncio
from datetime import datetime

from core.local_llm_client import lm_client
from config import settings

logger = structlog.get_logger(__name__)

# ═══════════════════════════════════════════════
# Design System Constants
# ═══════════════════════════════════════════════

TRENDY_FONTS = {
    "segoe-ui":       {"title": "Segoe UI",         "body": "Segoe UI"},
    "inter":          {"title": "Inter",             "body": "Inter"},
    "poppins":        {"title": "Poppins",           "body": "Poppins"},
    "montserrat":     {"title": "Montserrat",        "body": "Montserrat"},
    "raleway":        {"title": "Raleway",           "body": "Raleway"},
    "playfair":       {"title": "Playfair Display",  "body": "Lato"},
    "roboto":         {"title": "Roboto",            "body": "Roboto"},
    "oswald":         {"title": "Oswald",            "body": "Open Sans"},
    "bebas-garamond": {"title": "Bebas Neue",        "body": "EB Garamond"},
    "outfit":         {"title": "Outfit",            "body": "Outfit"},
    "impact-modern":  {"title": "Impact",            "body": "Arial"},
    "georgia-elegant":{"title": "Georgia",           "body": "Palatino Linotype"},
    "trebuchet-clean":{"title": "Trebuchet MS",      "body": "Century Gothic"},
    "arial-black":    {"title": "Arial Black",       "body": "Calibri"},
}

LAYOUT_STYLES = {
    "neon-dark": {
        "label": "Neon Dark",
        "bg": "#060b16", "accent": "#00e5ff", "secondary": "#6366f1",
        "text": "#e8eaed", "grad_start": "#060b16", "grad_end": "#0d1a30",
    },
    "midnight-purple": {
        "label": "Midnight Purple",
        "bg": "#0b0014", "accent": "#a855f7", "secondary": "#ec4899",
        "text": "#f0e6ff", "grad_start": "#0b0014", "grad_end": "#1a0040",
    },
    "arctic-frost": {
        "label": "Arctic Frost",
        "bg": "#0a1628", "accent": "#38bdf8", "secondary": "#67e8f9",
        "text": "#e0f2fe", "grad_start": "#0a1628", "grad_end": "#0c2342",
    },
    "ember-gold": {
        "label": "Ember Gold",
        "bg": "#140c00", "accent": "#f59e0b", "secondary": "#ef4444",
        "text": "#fef3c7", "grad_start": "#140c00", "grad_end": "#2d1a00",
    },
    "emerald-depth": {
        "label": "Emerald Depth",
        "bg": "#001a0e", "accent": "#10b981", "secondary": "#34d399",
        "text": "#d1fae5", "grad_start": "#001a0e", "grad_end": "#003320",
    },
    "coral-sunset": {
        "label": "Coral Sunset",
        "bg": "#1a0a0a", "accent": "#fb7185", "secondary": "#fda4af",
        "text": "#ffe4e6", "grad_start": "#1a0a0a", "grad_end": "#2d1218",
    },
    "clean-white": {
        "label": "Clean White",
        "bg": "#f8fafc", "accent": "#1e40af", "secondary": "#3b82f6",
        "text": "#1e293b", "grad_start": "#f8fafc", "grad_end": "#e2e8f0",
    },
    "graphite-steel": {
        "label": "Graphite Steel",
        "bg": "#111827", "accent": "#9ca3af", "secondary": "#6b7280",
        "text": "#d1d5db", "grad_start": "#111827", "grad_end": "#1f2937",
    },
    "rose-elegance": {
        "label": "Rose Elegance",
        "bg": "#1a0012", "accent": "#f472b6", "secondary": "#e879f9",
        "text": "#fce7f3", "grad_start": "#1a0012", "grad_end": "#2d0024",
    },
    "ocean-breeze": {
        "label": "Ocean Breeze",
        "bg": "#001220", "accent": "#06b6d4", "secondary": "#0891b2",
        "text": "#cffafe", "grad_start": "#001220", "grad_end": "#002438",
    },
    # ── New Ultra-Premium Themes ──
    "crystal-clear": {
        "label": "Crystal Clear",
        "bg": "#f0f4ff", "accent": "#4f46e5", "secondary": "#7c3aed",
        "text": "#1e1b4b", "grad_start": "#eef2ff", "grad_end": "#e0e7ff",
    },
    "royal-velvet": {
        "label": "Royal Velvet",
        "bg": "#0f0520", "accent": "#d4af37", "secondary": "#a855f7",
        "text": "#faf5ff", "grad_start": "#0f0520", "grad_end": "#1a0a30",
    },
    "neon-cyber": {
        "label": "Neon Cyber",
        "bg": "#0a0a0f", "accent": "#ff00ff", "secondary": "#00ffff",
        "text": "#f0f0ff", "grad_start": "#0a0a0f", "grad_end": "#1a0a2e",
    },
    "forest-canopy": {
        "label": "Forest Canopy",
        "bg": "#061a0e", "accent": "#4ade80", "secondary": "#fbbf24",
        "text": "#ecfdf5", "grad_start": "#061a0e", "grad_end": "#0a2a18",
    },
    "sunset-blaze": {
        "label": "Sunset Blaze",
        "bg": "#1a0600", "accent": "#ff6b35", "secondary": "#f72585",
        "text": "#fff5f0", "grad_start": "#1a0600", "grad_end": "#2d0a04",
    },
    # ── Ultra-Diverse Glass & Matte Styles ──
    "glass-ocean": {
        "label": "Glass Ocean",
        "bg": "#0f172a", "accent": "#0ea5e9", "secondary": "#38bdf8",
        "text": "#f8fafc", "grad_start": "#0f172a", "grad_end": "#1e293b",
        "style_mode": "glass"
    },
    "glass-ruby": {
        "label": "Glass Ruby",
        "bg": "#2a0f15", "accent": "#e11d48", "secondary": "#fb7185",
        "text": "#fff1f2", "grad_start": "#2a0f15", "grad_end": "#4c1d2e",
        "style_mode": "glass"
    },
    "glass-emerald": {
        "label": "Glass Emerald",
        "bg": "#062a1a", "accent": "#10b981", "secondary": "#34d399",
        "text": "#ecfdf5", "grad_start": "#062a1a", "grad_end": "#0a452a",
        "style_mode": "glass"
    },
    "glass-amethyst": {
        "label": "Glass Amethyst",
        "bg": "#1e1335", "accent": "#8b5cf6", "secondary": "#a78bfa",
        "text": "#f5f3ff", "grad_start": "#1e1335", "grad_end": "#322055",
        "style_mode": "glass"
    },
    "matte-charcoal": {
        "label": "Matte Charcoal",
        "bg": "#121212", "accent": "#e5e5e5", "secondary": "#a3a3a3",
        "text": "#ffffff", "grad_start": "#121212", "grad_end": "#1f1f1f",
        "style_mode": "matte"
    },
    "matte-cream": {
        "label": "Matte Cream",
        "bg": "#faf9f6", "accent": "#1c1917", "secondary": "#44403c",
        "text": "#0c0a09", "grad_start": "#faf9f6", "grad_end": "#f5f5f4",
        "style_mode": "matte"
    },
    "holographic-pearl": {
        "label": "Holographic Pearl",
        "bg": "#fdfcff", "accent": "#ff9ecd", "secondary": "#8debf5",
        "text": "#1a1625", "grad_start": "#fdfcff", "grad_end": "#f3efff",
        "style_mode": "glass"
    },
    "cyber-punk": {
        "label": "Cyber Punk",
        "bg": "#0a0a0f", "accent": "#fde047", "secondary": "#06b6d4",
        "text": "#ffffff", "grad_start": "#0a0a0f", "grad_end": "#1c1917",
        "style_mode": "matte"
    },
    "neo-brutalism": {
        "label": "Neo Brutalism",
        "bg": "#ffffff", "accent": "#ef4444", "secondary": "#3b82f6",
        "text": "#000000", "grad_start": "#ffffff", "grad_end": "#f3f4f6",
        "style_mode": "matte"
    },
    "luxury-gold": {
        "label": "Luxury Gold",
        "bg": "#050505", "accent": "#d4af37", "secondary": "#bf953f",
        "text": "#ffffff", "grad_start": "#050505", "grad_end": "#171717",
        "style_mode": "glass"
    },
    # ── Ultra-Advanced Morphisms ──
    "claymorphism": {
        "label": "Claymorphism",
        "bg": "#f3f4f6", "accent": "#f472b6", "secondary": "#38bdf8",
        "text": "#1f2937", "grad_start": "#f3f4f6", "grad_end": "#e5e7eb",
        "style_mode": "clay"
    },
    "neumorphism": {
        "label": "Neumorphism",
        "bg": "#e0e5ec", "accent": "#3b82f6", "secondary": "#8b5cf6",
        "text": "#374151", "grad_start": "#e0e5ec", "grad_end": "#e0e5ec",
        "style_mode": "neu"
    },
    "bauhaus": {
        "label": "Bauhaus",
        "bg": "#facc15", "accent": "#ef4444", "secondary": "#2563eb",
        "text": "#000000", "grad_start": "#facc15", "grad_end": "#facc15",
        "style_mode": "bauhaus"
    },
    "aurora-mesh": {
        "label": "Aurora Mesh",
        "bg": "#0f172a", "accent": "#c084fc", "secondary": "#38bdf8",
        "text": "#f8fafc", "grad_start": "#0f172a", "grad_end": "#312e81",
        "style_mode": "aurora"
    },
    "memphis": {
        "label": "Memphis Design",
        "bg": "#fbcfe8", "accent": "#34d399", "secondary": "#fbbf24",
        "text": "#111827", "grad_start": "#fbcfe8", "grad_end": "#fce7f3",
        "style_mode": "memphis"
    },
    "glitch-cyber": {
        "label": "Glitch Cyberpunk",
        "bg": "#000000", "accent": "#00ffff", "secondary": "#ff00ff",
        "text": "#ffffff", "grad_start": "#000000", "grad_end": "#1a1a1a",
        "style_mode": "glitch"
    },
    "dark-academia": {
        "label": "Dark Academia",
        "bg": "#27272a", "accent": "#d4af37", "secondary": "#78716c",
        "text": "#f5f5f4", "grad_start": "#27272a", "grad_end": "#1c1917",
        "style_mode": "academia"
    },
    "y2k-retro": {
        "label": "Y2K Retro",
        "bg": "#fdf4ff", "accent": "#d946ef", "secondary": "#0ea5e9",
        "text": "#4a044e", "grad_start": "#fdf4ff", "grad_end": "#fce7f3",
        "style_mode": "y2k"
    },
    "minimalist-editorial": {
        "label": "Minimalist Editorial",
        "bg": "#ffffff", "accent": "#000000", "secondary": "#525252",
        "text": "#000000", "grad_start": "#ffffff", "grad_end": "#fafafa",
        "style_mode": "minimalist"
    },
    "holo-glass": {
        "label": "Holographic Glass",
        "bg": "#eef2ff", "accent": "#818cf8", "secondary": "#c084fc",
        "text": "#1e1b4b", "grad_start": "#eef2ff", "grad_end": "#f3e8ff",
        "style_mode": "holo"
    },
    "quantum-flux": {
        "label": "Quantum Flux",
        "bg": "#02161a", "accent": "#00f5d4", "secondary": "#d90429",
        "text": "#e0fbf7", "grad_start": "#02161a", "grad_end": "#05343c",
        "style_mode": "glass"
    },
    "cyber-hologram": {
        "label": "Cyber Hologram",
        "bg": "#05051e", "accent": "#bd00ff", "secondary": "#00ffcc",
        "text": "#f5e6ff", "grad_start": "#05051e", "grad_end": "#10103a",
        "style_mode": "glass"
    },
    "liquid-amber": {
        "label": "Liquid Amber",
        "bg": "#120800", "accent": "#ff9f1c", "secondary": "#ffd166",
        "text": "#fffcf5", "grad_start": "#120800", "grad_end": "#291500",
        "style_mode": "matte"
    },
    "stealth-obsidian": {
        "label": "Stealth Obsidian",
        "bg": "#050505", "accent": "#ff003c", "secondary": "#404040",
        "text": "#ffe6eb", "grad_start": "#050505", "grad_end": "#151515",
        "style_mode": "matte"
    },
    "monochrome-editorial": {
        "label": "Monochrome Editorial",
        "bg": "#ffffff", "accent": "#1a1a1a", "secondary": "#e5e5e5",
        "text": "#1a1a1a", "grad_start": "#ffffff", "grad_end": "#f5f5f5",
        "style_mode": "minimalist"
    },
    # ── Ultra-Creative 2026 Flagship Themes ──
    "bento-dark": {
        "label": "Bento Dark (Ultra)",
        "bg": "#050508", "accent": "#00f0ff", "secondary": "#7928ca",
        "text": "#f8fafc", "grad_start": "#050508", "grad_end": "#110e20",
        "style_mode": "glass"
    },
    "titanium-minimal": {
        "label": "Titanium Minimal (Ultra)",
        "bg": "#0a0b0d", "accent": "#00e5ff", "secondary": "#64748b",
        "text": "#f1f5f9", "grad_start": "#0a0b0d", "grad_end": "#181a20",
        "style_mode": "matte"
    },
    "emerald-executive": {
        "label": "Emerald Executive (Ultra)",
        "bg": "#021c14", "accent": "#10b981", "secondary": "#d4af37",
        "text": "#ecfdf5", "grad_start": "#021c14", "grad_end": "#083325",
        "style_mode": "glass"
    },
    "aurora-borealis": {
        "label": "Aurora Borealis (Ultra)",
        "bg": "#070b19", "accent": "#a855f7", "secondary": "#06b6d4",
        "text": "#f8fafc", "grad_start": "#070b19", "grad_end": "#1e1338",
        "style_mode": "aurora"
    },
    "cosmic-cyberpunk": {
        "label": "Cosmic Cyberpunk (Ultra)",
        "bg": "#0d0221", "accent": "#ff007f", "secondary": "#00f5d4",
        "text": "#ffffff", "grad_start": "#0d0221", "grad_end": "#260a4f",
        "style_mode": "glass"
    },
}


# ═══════════════════════════════════════════════
# Art direction — picks a whole visual language (composition, type, ornament),
# not just a colour, so decks on different topics look genuinely different.
# ═══════════════════════════════════════════════

# Words in the topic / instructions that suit each direction. Explicit style words count triple.
_DIRECTION_HINTS = {
    "hud": ("hud", "iron man", "jarvis", "friday", "stark", "hologram", "sci-fi", "scifi", "futuristic",
            "ai", "artificial intelligence", "machine learning", "robot", "robotics", "cyber", "security",
            "hacking", "space", "nasa", "rocket", "quantum", "software", "data", "cloud", "tech", "chip",
            "semiconductor"),
    "editorial": ("editorial", "magazine", "vogue", "serif", "elegant", "history", "art", "culture",
                  "literature", "poetry", "fashion", "philosophy", "biography", "architecture", "museum",
                  "book", "journalism", "food", "cuisine", "wine", "heritage"),
    "swiss": ("swiss", "corporate", "minimal", "business", "strategy", "finance", "quarterly", "report",
              "economics", "economy", "management", "sales", "revenue", "investor", "budget", "plan",
              "consulting", "operations", "kpi"),
    "cinematic": ("cinematic", "movie", "film", "dramatic", "documentary", "travel", "nature", "wildlife",
                  "ocean", "mountain", "climate", "photography", "adventure", "sport", "sports", "football",
                  "cricket", "car", "cars", "f1", "war", "story"),
    "brutal": ("brutal", "brutalist", "neo brutalism", "bold", "loud", "playful", "marketing", "social media",
               "instagram", "tiktok", "youth", "gen z", "meme", "brand", "gaming", "esports", "startup pitch",
               "creator"),
    "mesh": ("gradient", "keynote", "apple", "vibrant", "launch", "product", "app", "music", "crypto",
             "web3", "blockchain", "innovation", "festival", "design"),
}
_last_direction: str | None = None


def choose_direction(topic: str, custom_instructions: str = "", requested: str = "auto") -> str:
    """Return a deck_renderer art direction for this deck."""
    global _last_direction
    from core.deck_renderer import DIRECTIONS

    requested = (requested or "auto").strip().lower()
    if requested in DIRECTIONS:
        _last_direction = requested
        return requested

    custom = (custom_instructions or "").lower()
    haystack = f" {custom} {topic.lower()} "
    scores = {}
    for name, words in _DIRECTION_HINTS.items():
        score = sum(3 if w in custom else 1
                    for w in words if re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", haystack))
        if score:
            scores[name] = score
    if scores:
        best = max(scores.values())
        pool = [n for n, sc in scores.items() if sc == best]
    else:
        pool = list(DIRECTIONS)
    # Back-to-back decks shouldn't look alike when the topic doesn't force a style
    if len(pool) > 1 and _last_direction in pool:
        pool.remove(_last_direction)
    choice = random.choice(pool)
    _last_direction = choice
    return choice


def resolve_design(topic: str, custom_instructions: str, design_key: str, layout_key: str,
                   font_key: str) -> tuple[str, dict, dict]:
    """(direction, palette, fonts). An 'auto' palette/font takes the direction's own choice."""
    from core.deck_renderer import DIRECTIONS

    direction = choose_direction(topic, custom_instructions, design_key)
    d = DIRECTIONS[direction]
    if layout_key in LAYOUT_STYLES:
        style = LAYOUT_STYLES[layout_key]
    else:
        style = d["palette"] or LAYOUT_STYLES[random.choice(list(LAYOUT_STYLES))]
    if font_key in TRENDY_FONTS:
        fonts = {**(d["fonts"] or {}), **TRENDY_FONTS[font_key]}
    else:
        fonts = d["fonts"] or TRENDY_FONTS[random.choice(list(TRENDY_FONTS))]
    return direction, style, fonts


# ═══════════════════════════════════════════════
# Phase 1 — Silent Data Preparation
# ═══════════════════════════════════════════════

UNSPLASH_API_BASE = "https://api.unsplash.com"

# Maximum number of API search calls allowed per batch
# After this threshold, we skip the official API entirely and rely on cache/html/picsum
MAX_API_CALLS_PER_SESSION = 5


async def _download_to_file(url: str, path: str, headers: dict, timeout: int = 15) -> bool:
    """Download a URL to a file. Returns True on success (>5KB)."""
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=timeout) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 200 and len(resp.content) > 5000:
                with open(path, "wb") as f:
                    f.write(resp.content)
                return True
    except Exception:
        pass
    return False


async def download_unsplash_image(keyword: str) -> str:
    """Search Unsplash for keyword, download the first image, and return its local path.

    Strategy order (optimized to avoid API rate limits):
    1. File cache (already downloaded this session)
    2. Persistent SQLite cache + pre-seeded photo IDs → direct CDN URL (zero API cost)
    3. Pexels API (fast, relevant)
    4. HTML scrape unsplash.com directly (no API key needed, no rate limit)
    5. Official API search (only if rate-limit budget allows, max 5 per batch)
    Random stock (picsum) is deliberately not used — an unrelated photo looks worse than
    the renderer's designed no-image fallback.
    """
    from core.unsplash_cache import unsplash_cache

    # Use consistent paths relative to backend directory
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    temp_dir = os.path.join(base_dir, "data", "temp_images")
    os.makedirs(temp_dir, exist_ok=True)
    safe_name = re.sub(r'[^\w\-]', '_', keyword.lower())
    temp_path = os.path.join(temp_dir, f"{safe_name}.jpg")

    # ── Strategy 0: File cache — already downloaded ──
    if os.path.exists(temp_path) and os.path.getsize(temp_path) > 5000:
        logger.debug("unsplash_file_cache_hit", keyword=keyword)
        return temp_path

    generic_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    }
    dload_headers = {
        **generic_headers,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
        "Referer": "https://unsplash.com/",
    }

    # ── Strategy 1: SQLite cache + pre-seeded photo IDs (zero API cost) ──
    cached_url = unsplash_cache.get_cached(keyword)
    if cached_url:
        logger.debug("unsplash_cache_hit", keyword=keyword)
        success = await _download_to_file(cached_url, temp_path, dload_headers)
        if success:
            logger.info("unsplash_cache_success", keyword=keyword)
            return temp_path
        else:
            logger.warning("unsplash_cache_url_failed", keyword=keyword)

    # ── Strategy 2: Pexels API (fast JSON, relevant results, no watermarks) ──
    try:
        pexels_key = settings.PEXELS_API_KEY or "j5dmASAvZiOdcqMnPdigSr7AAfGMdB6OGrFEYwsmCXZGq9fOGwZpVbH2"
        pexels_headers = {
            "Authorization": pexels_key,
            "User-Agent": generic_headers["User-Agent"],
        }
        search_query = urllib.parse.quote(keyword)
        pexels_url = f"https://api.pexels.com/v1/search?query={search_query}&per_page=3&orientation=landscape"
        async with httpx.AsyncClient(follow_redirects=True, timeout=6) as client:
            resp = await client.get(pexels_url, headers=pexels_headers)
            if resp.status_code == 200:
                data = resp.json()
                photos = data.get("photos", [])
                if photos:
                    # Try large2x first, then large
                    for size_key in ["large2x", "large"]:
                        img_url = photos[0].get("src", {}).get(size_key)
                        if img_url:
                            success = await _download_to_file(img_url, temp_path, dload_headers, timeout=8)
                            if success:
                                logger.info("pexels_api_success", keyword=keyword, size=size_key)
                                return temp_path
    except Exception as e:
        logger.warning("pexels_api_failed", keyword=keyword, error=str(e))

    # ── Strategy 3: HTML scrape unsplash.com (no API key, no rate limit) ──
    try:
        search_url = f"https://unsplash.com/s/photos/{urllib.parse.quote(keyword)}"
        async with httpx.AsyncClient(follow_redirects=True, timeout=4.0) as client:
            resp = await client.get(search_url, headers=generic_headers)
            if resp.status_code == 200:
                matches = re.findall(
                    r'https://images\.unsplash\.com/photo-[a-zA-Z0-9\-\?\&=\.\/]+',
                    resp.text
                )
                if matches:
                    first_url = matches[0]
                    photo_id_match = re.search(r'photo-([a-zA-Z0-9\-]+)', first_url)
                    photo_id = photo_id_match.group(1) if photo_id_match else ""
                    base_url = first_url.split("?")[0]
                    download_url = f"{base_url}?auto=format&fit=crop&w=1600&q=80"
                    success = await _download_to_file(download_url, temp_path, dload_headers, timeout=3.5)
                    if success:
                        if photo_id:
                            unsplash_cache.store(keyword, photo_id)
                        logger.info("unsplash_html_scrape_success", keyword=keyword)
                        return temp_path
    except Exception as e:
        logger.warning("unsplash_html_scrape_failed", keyword=keyword, error=str(e))

    # ── Strategy 4: Official API search (only if rate-limit budget allows) ──
    if unsplash_cache.can_use_api and unsplash_cache.calls_this_session < MAX_API_CALLS_PER_SESSION:
        api_headers = {
            "Authorization": f"Client-ID {settings.UNSPLASH_ACCESS_KEY}",
            "Accept-Version": "v1",
        }
        try:
            search_query = urllib.parse.quote(keyword)
            api_url = f"{UNSPLASH_API_BASE}/search/photos?query={search_query}&per_page=3&orientation=landscape"
            async with httpx.AsyncClient(follow_redirects=True, timeout=10) as client:
                resp = await client.get(api_url, headers=api_headers)

                # Track rate limits from response headers
                remaining = resp.headers.get("X-Ratelimit-Remaining")
                limit_val = resp.headers.get("X-Ratelimit-Limit")
                unsplash_cache.update_rate_limit(
                    int(remaining) if remaining else None,
                    int(limit_val) if limit_val else None,
                )

                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", [])
                    if results:
                        photo = results[0]
                        # Extract photo ID for caching
                        photo_id = photo.get("id", "")

                        for size_key in ["regular", "full"]:  # "raw" is multi-MB and slow
                            img_url = photo.get("urls", {}).get(size_key)
                            if img_url:
                                success = await _download_to_file(img_url, temp_path, dload_headers, timeout=15)
                                if success:
                                    if photo_id:
                                        unsplash_cache.store(keyword, photo_id)
                                    logger.info("unsplash_api_success", keyword=keyword, size_key=size_key)
                                    return temp_path
        except Exception as e:
            logger.warning("unsplash_api_failed", keyword=keyword, error=str(e))
    else:
        logger.info(
            "unsplash_api_skipped_rate_limit",
            keyword=keyword,
            remaining=unsplash_cache.remaining,
            calls_this_session=unsplash_cache.calls_this_session,
        )

    logger.warning("all_image_strategies_exhausted", keyword=keyword)
    return ""


_LAYOUT_ALIASES = {
    "title": "title", "titleslide": "title", "cover": "title",
    "agenda": "agenda", "overview": "agenda",
    "split": "content_image", "contentimage": "content_image", "imagecontent": "content_image",
    "content": "content", "fullcontent": "content", "bullets": "content",
    "bento": "bento", "bentogrid": "bento",
    "cards": "cards", "grid": "cards", "gridgrid": "cards", "teamorpersona": "cards", "features": "cards",
    "process": "process", "infographicprocess": "process", "steps": "process",
    "timeline": "timeline", "roadmap": "timeline", "roadmapgantt": "timeline",
    "bigstat": "bigstat", "stat": "bigstat",
    "kpi": "kpi", "executivesummary": "kpi", "stats": "kpi", "metrics": "kpi",
    "quote": "quote", "quotehero": "quote",
    "comparison": "comparison", "versus": "comparison", "vs": "comparison",
    "matrix": "matrix", "matrixquadrant": "matrix",
    "chart": "chart", "chartslide": "chart",
    "statement": "statement", "imagestatement": "statement", "section": "statement",
    "closing": "closing", "conclusion": "closing", "cta": "closing", "thankyou": "closing",
}

# Layouts that show a photo — only these slides trigger an image download
IMAGE_LAYOUTS = {"title", "content_image", "bento", "statement"}

# Bullet-only layouts the variety pass can rotate between
_ROTATION = ["content_image", "cards", "bento", "process", "content"]

_LLM_FAILURE_PREFIXES = ("System Offline", "Error: All")

_STAT_RE = re.compile(r"(?:[$€£₹]\s?)?\d[\d,.]*\s?(?:%|x\b|×|[KMB]\b|bn\b|million\b|billion\b|trillion\b)?", re.I)


def _extract_slide_objects(raw: str) -> list[dict]:
    """Pull every complete {...} slide object out of the LLM reply.

    Tolerates markdown fences, prose around the JSON, a bare array or {"slides": [...]},
    and — crucially — truncated output: complete slides before the cut are kept.
    """
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL)
    try:
        data = json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip()))
        if isinstance(data, dict):
            data = data.get("slides", [])
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    except Exception:
        pass

    key = raw.find('"slides"')
    start = raw.find("[", key if key >= 0 else 0)
    if start < 0:
        return []
    objs, depth, obj_start, in_str, esc = [], 0, -1, False, False
    for i in range(start + 1, len(raw)):
        ch = raw[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                obj_start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and obj_start >= 0:
                chunk = raw[obj_start:i + 1]
                try:
                    objs.append(json.loads(chunk))
                except json.JSONDecodeError:
                    try:
                        objs.append(json.loads(re.sub(r",\s*([}\]])", r"\1", chunk)))
                    except json.JSONDecodeError:
                        pass
                obj_start = -1
        elif ch == "]" and depth == 0:
            break
    return [o for o in objs if isinstance(o, dict)]


def _clean_text(v, limit: int = 220) -> str:
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    v = re.sub(r"^[\-•▸▪*]+\s*", "", v)  # leading bullet glyphs (digits kept: "2019: ...")
    return v if len(v) <= limit else v[:limit - 1].rstrip() + "…"


def _normalize_slides(raw_slides: list[dict], topic: str) -> list[dict]:
    """Canonicalize layouts, validate layout-specific data, enforce story structure and variety."""
    slides = []
    for r in raw_slides:
        if not r.get("title"):
            continue
        key = re.sub(r"[^a-z]", "", str(r.get("layout", "")).lower())
        bullets = [_clean_text(b, 200) for b in (r.get("bullets") or []) if str(b).strip()][:6]
        sd = {
            "layout": _LAYOUT_ALIASES.get(key, "content_image"),
            "kicker": _clean_text(r.get("kicker"), 32),
            "title": _clean_text(r.get("title"), 120),
            "subtitle": _clean_text(r.get("subtitle"), 180),
            "bullets": bullets,
            "image_keyword": _clean_text(r.get("image_keyword"), 60),
            "notes": _clean_text(r.get("notes"), 600),
        }
        for extra in ("stat", "stats", "quote", "chart", "left", "right"):
            if r.get(extra):
                sd[extra] = r[extra]
        slides.append(sd)
    if not slides:
        return []

    n = len(slides)
    for i, sd in enumerate(slides):
        lay = sd["layout"]
        b = sd["bullets"]
        if i == 0:
            lay = "title"
        elif i == n - 1 and n >= 4:
            lay = "closing"
        elif lay in ("title", "closing"):
            lay = "content_image"

        if lay == "bigstat":
            stat = sd.get("stat") if isinstance(sd.get("stat"), dict) else {}
            if not str(stat.get("value", "")).strip():
                m = next((( _STAT_RE.search(x), x) for x in b if _STAT_RE.search(x)), None)
                if m:
                    sd["stat"] = {"value": m[0].group(0).strip(), "label": m[1]}
                    sd["bullets"] = [x for x in b if x != m[1]]
                else:
                    lay = "content_image"
        elif lay == "kpi":
            stats = [s for s in (sd.get("stats") or []) if isinstance(s, dict) and str(s.get("value", "")).strip()]
            if len(stats) >= 2:
                sd["stats"] = stats[:4]
            elif isinstance(sd.get("stat"), dict):
                lay = "bigstat"
            else:
                lay = "cards"
        elif lay == "chart":
            ch = sd.get("chart") if isinstance(sd.get("chart"), dict) else {}
            pts = [d for d in (ch.get("data") or []) if isinstance(d, dict)
                   and re.search(r"\d", str(d.get("value", "")))]
            if len(pts) >= 2:
                ch["data"] = pts
                sd["chart"] = ch
            else:
                lay = "cards"
        elif lay == "quote":
            q = sd.get("quote") if isinstance(sd.get("quote"), dict) else {}
            if not q.get("text"):
                if b:
                    head, _, rest = b[0].partition(" — ")
                    q = {"text": head.strip('"“” '), "author": rest or (b[1] if len(b) > 1 else "")}
                else:
                    q = {"text": sd["title"], "author": ""}
            sd["quote"] = {"text": _clean_text(q.get("text"), 260), "author": _clean_text(q.get("author"), 60)}
        elif lay == "comparison":
            l, rt = sd.get("left"), sd.get("right")
            if not (isinstance(l, dict) and isinstance(rt, dict) and l.get("points") and rt.get("points")):
                if len(b) >= 4:
                    half = len(b) // 2
                    sd["left"] = {"title": "Today", "points": b[:half]}
                    sd["right"] = {"title": "Tomorrow", "points": b[half:]}
                else:
                    lay = "cards"
            else:
                sd["bullets"] = []
        elif lay == "matrix" and len(b) < 4:
            lay = "cards"

        if lay in ("cards", "process", "timeline", "bento", "content", "content_image") and len(sd["bullets"]) < 2:
            if lay not in ("content", "content_image"):
                lay = "content_image"
        sd["layout"] = lay

    # Variety pass — never the same layout twice in a row
    for i in range(1, n):
        if slides[i]["layout"] == slides[i - 1]["layout"]:
            nxt = slides[i + 1]["layout"] if i + 1 < n else ""
            for alt in _ROTATION:
                if alt not in (slides[i - 1]["layout"], nxt):
                    slides[i]["layout"] = alt
                    break

    for sd in slides:
        if sd["layout"] in IMAGE_LAYOUTS and not sd["image_keyword"]:
            sd["image_keyword"] = f"{topic} {sd['title']}"[:60]
        if sd["layout"] not in IMAGE_LAYOUTS:
            sd["image_keyword"] = ""
    return slides


def _fallback_outline(topic: str, slide_count: int) -> list[dict]:
    """Offline outline used only when every LLM layer is down."""
    beats = [
        ("title", topic, f"A clear, practical briefing on {topic}"),
        ("agenda", "What we'll cover", ""),
        ("content_image", f"Why {topic} matters now", ""),
        ("cards", f"The core ideas behind {topic}", ""),
        ("process", f"How {topic} works", ""),
        ("bento", f"Where {topic} creates value", ""),
        ("comparison", f"Opportunities and risks", ""),
        ("timeline", f"How {topic} has evolved", ""),
        ("statement", f"What comes next for {topic}", ""),
        ("closing", "Key takeaways", f"Thank you"),
    ]
    out = []
    for i in range(slide_count):
        lay, title, sub = beats[min(i, len(beats) - 2)] if i < slide_count - 1 else beats[-1]
        out.append({
            "layout": lay, "title": title, "subtitle": sub, "kicker": "",
            "bullets": [
                f"Context: what {topic} is and who it affects",
                f"Drivers: the forces accelerating {topic}",
                f"Impact: where {topic} changes outcomes",
                f"Next step: how to act on {topic}",
            ],
            "image_keyword": topic if lay in IMAGE_LAYOUTS else "",
            "notes": "",
        })
    return _normalize_slides(out, topic)


def _outline_prompt(topic: str, slide_count: int, custom_instructions: str) -> str:
    extra = f"\nUser instructions (follow them): {custom_instructions.strip()}\n" if custom_instructions.strip() else ""
    agenda_rule = "- Slide 2 = Agenda (bullets may be empty — it is auto-filled).\n" if slide_count >= 8 else ""
    statement_rule = "- Include 1 Statement slide as a dramatic section break.\n" if slide_count >= 7 else ""
    return (
        f'Design a {slide_count}-slide presentation on: "{topic}".\n'
        f"{extra}\n"
        'Return ONLY a JSON object {"slides": [...]} — no markdown, no commentary.\n\n'
        "Each slide object:\n"
        '  "layout": Title | Agenda | Split | Content | Bento | Cards | Process | Timeline | BigStat | KPI | Quote | Comparison | Matrix | Chart | Statement | Closing\n'
        '  "kicker": 1-3 word UPPERCASE eyebrow label (e.g. "THE SHIFT", "BY THE NUMBERS")\n'
        '  "title": headline of max 9 words that states the insight, not just the topic '
        '("Solar is now the cheapest power in history", not "Solar Costs")\n'
        '  "subtitle": one supporting line, or ""\n'
        '  "bullets": 3-5 items, each "Short label: one concrete sentence" (max 18 words)\n'
        '  "image_keyword": 2-5 word concrete, photographable search phrase — only for Title, Split, Bento, Statement; else ""\n'
        '  "notes": 1-2 sentence speaker notes\n'
        "Extra fields by layout:\n"
        '  BigStat: "stat": {"value": "73%", "label": "what the number measures"}\n'
        '  KPI: "stats": [{"value": "...", "label": "..."}] (3-4 items)\n'
        '  Quote: "quote": {"text": "...", "author": "Name, role"} — only real, well-known quotes\n'
        '  Comparison: "left": {"title": "...", "points": [3 items]}, "right": {"title": "...", "points": [3 items]}\n'
        '  Chart: "chart": {"type": "column|bar|line|doughnut", "title": "...", "data": [{"label": "...", "value": number}] (3-7 items)}\n'
        '  Timeline: bullets formatted "YEAR or PHASE: event"\n'
        "  Matrix: exactly 4 bullets, one per quadrant\n\n"
        "Story & design rules:\n"
        "- Slide 1 = Title. Last slide = Closing (memorable takeaway title + call to action; bullets = 3 short takeaways).\n"
        f"{agenda_rule}{statement_rule}"
        "- Narrative arc: hook → context → key insights → evidence & data → implications → future → action.\n"
        f"- Never repeat a layout on consecutive slides; use at least {min(max(slide_count - 2, 3), 8)} different layouts.\n"
        "- Include 1-2 data slides (BigStat / KPI / Chart) using realistic, widely-reported figures, rounded — never false precision.\n"
        "- Every word must be specific to the topic. No placeholders, no filler like \"Key considerations\".\n"
        f"- Produce EXACTLY {slide_count} slides.\n"
    )


async def generate_presentation_data(topic: str, slide_count: int, custom_instructions: str, design_rules: dict) -> list[dict]:
    """Ask the LLM for a structured, story-driven deck plan; normalize it for the renderer."""
    messages = [
        {"role": "system", "content": (
            "You are Astryx Deck Studio — a world-class presentation strategist and information designer "
            "(Apple keynote clarity, McKinsey rigor). You write sharp, specific, insight-dense slides. "
            "Output ONLY valid JSON."
        )},
        {"role": "user", "content": _outline_prompt(topic, slide_count, custom_instructions)},
    ]
    max_tokens = min(12000, 900 + slide_count * 320)

    best: list[dict] = []
    for attempt in range(2):
        try:
            response = await asyncio.wait_for(
                lm_client.chat(messages, max_tokens=max_tokens, temperature=0.85, reasoning_effort="low"),
                timeout=90,
            )
            if response.startswith(_LLM_FAILURE_PREFIXES):
                logger.error("ppt_outline_llm_unavailable", reply=response[:120])
                break  # every fallback layer already failed — retrying only burns time
            slides = _normalize_slides(_extract_slide_objects(response), topic)
            if len(slides) > len(best):
                best = slides
            if len(slides) >= max(3, int(slide_count * 0.7)):
                logger.info("ppt_outline_generated", slides=len(slides), attempt=attempt + 1)
                return slides[:slide_count]
            logger.warning("ppt_outline_too_short", got=len(slides), wanted=slide_count)
        except Exception as e:
            logger.warning("ppt_outline_attempt_failed", attempt=attempt + 1, error=str(e))

    if len(best) >= 3:
        return best[:slide_count]
    logger.error("ppt_outline_using_offline_fallback")
    return _fallback_outline(topic, slide_count)


# ═══════════════════════════════════════════════
# Phase 2 — Intelligent PowerPoint App Launcher
# ═══════════════════════════════════════════════

def _find_powerpoint_exe() -> str:
    """Intelligently locate PowerPoint executable with multiple fallback strategies."""
    search_paths = [
        os.path.expandvars(r"%ProgramFiles%\Microsoft Office\root\Office16\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft Office\root\Office16\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft Office\root\Office15\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft Office\root\Office15\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft Office 15\root\office15\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft Office\Office16\POWERPNT.EXE"),
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft Office\Office16\POWERPNT.EXE"),
    ]
    for p in search_paths:
        if os.path.exists(p):
            return p

    for root_dir in [os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")]:
        if root_dir:
            matches = glob.glob(os.path.join(root_dir, "**", "POWERPNT.EXE"), recursive=True)
            if matches:
                return matches[0]

    localappdata = os.environ.get("LOCALAPPDATA", "")
    if localappdata:
        store_matches = glob.glob(os.path.join(localappdata, "Microsoft", "WindowsApps", "**", "POWERPNT.EXE"), recursive=True)
        if store_matches:
            return store_matches[0]

    return ""


def _connect_powerpoint_app():
    """Connect to PowerPoint via COM (creates instance if needed) with fast failure."""
    last_error = None
    for attempt in range(2):
        try:
            try:
                app = win32com.client.GetActiveObject("PowerPoint.Application")
            except Exception:
                app = win32com.client.Dispatch("PowerPoint.Application")
            
            try:
                app.Visible = True
            except Exception as vis_err:
                logger.warning("failed_to_set_app_visible_initially", error=str(vis_err))
            try:
                app.DisplayAlerts = 0  # ppAlertsNone — suppress blocking dialogs
            except Exception:
                pass
            try:
                app.WindowState = 1  # ppWindowNormal
            except Exception:
                pass
            return app
        except Exception as exc:
            last_error = exc
            time.sleep(0.5)
    raise RuntimeError(f"Could not connect to PowerPoint: {last_error}")


def _ensure_powerpoint_running() -> None:
    """Deprecated launcher — COM Dispatch handles instance creation."""
    try:
        win32com.client.GetActiveObject("PowerPoint.Application")
    except Exception:
        pass


def _bring_powerpoint_to_front():
    """Find the PowerPoint window and bring it to the foreground."""
    def enum_callback(hwnd, results):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if "PowerPoint" in title or "POWERPNT" in title.upper():
                results.append(hwnd)

    windows = []
    try:
        win32gui.EnumWindows(enum_callback, windows)
        if windows:
            hwnd = windows[0]
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            
            # Aggressively steal focus over Astryx's always-on-top window
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
            win32gui.SetForegroundWindow(hwnd)
            win32gui.BringWindowToTop(hwnd)
            # Revert topmost so it doesn't stay locked above everything forever
            win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
    except Exception as e:
        logger.warning("bring_to_front_failed", error=str(e))


# ═══════════════════════════════════════════════
# Phase 3 — Live Slide Building + Preview
# ═══════════════════════════════════════════════

def _build_ppt_com(slide_data_list: list[dict], design_rules: dict, font_key: str, layout_key: str) -> str:
    """Synchronous COM automation — builds slides LIVE in PowerPoint, then launches slideshow preview."""
    if not slide_data_list:
        return "Error: No slide content was generated. Check that the local LLM is running."

    ppt_app = None
    try:
        logger.info("ppt_com_build_start", slides=len(slide_data_list))
        ppt_app = _connect_powerpoint_app()
        time.sleep(0.5)

        # ── Create new presentation ──
        presentation = ppt_app.Presentations.Add()
        time.sleep(0.5)

        try:
            ppt_app.Visible = True
        except Exception as vis_err:
            logger.warning("failed_to_set_app_visible_after_presentation_add", error=str(vis_err))

        # Widescreen 16:9 (Full HD)
        presentation.PageSetup.SlideWidth = 960
        presentation.PageSetup.SlideHeight = 540

        _bring_powerpoint_to_front()

        # ── Resolve font pairing ──
        font_pair = TRENDY_FONTS.get(font_key, TRENDY_FONTS["segoe-ui"])
        font_title = font_pair["title"]
        font_body = font_pair["body"]

        # ── Resolve layout style colors ──
        # Prioritize the explicitly requested layout theme over the generic design rules
        # to ensure the user's color choice in the UI is always respected.
        def jitter_hex(h: str, amount: int = 15) -> str:
            h = h.lstrip("#")
            if len(h) != 6: return "#" + h
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            r = max(0, min(255, r + random.randint(-amount, amount)))
            g = max(0, min(255, g + random.randint(-amount, amount)))
            b = max(0, min(255, b + random.randint(-amount, amount)))
            return f"#{r:02x}{g:02x}{b:02x}"

        layout_style = LAYOUT_STYLES.get(layout_key, LAYOUT_STYLES["neon-dark"])
        bg_hex = jitter_hex(layout_style["bg"], 5)
        accent_hex = jitter_hex(layout_style["accent"], 25)
        secondary_hex = jitter_hex(layout_style["secondary"], 25)
        text_hex = layout_style["text"]
        grad_start_hex = jitter_hex(layout_style["grad_start"], 10)
        grad_end_hex = jitter_hex(layout_style["grad_end"], 10)

        def hex_to_bgr(h: str) -> int:
            h = h.lstrip("#")
            if len(h) != 6:
                return 0x000000
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            return (b << 16) | (g << 8) | r

        bg_color = hex_to_bgr(bg_hex)
        accent_color = hex_to_bgr(accent_hex)
        secondary_color = hex_to_bgr(secondary_hex)
        text_color = hex_to_bgr(text_hex)
        grad_start_color = hex_to_bgr(grad_start_hex)
        grad_end_color = hex_to_bgr(grad_end_hex)

        # Detect light vs dark theme
        def _is_light_theme(h: str) -> bool:
            h = h.lstrip("#")
            if len(h) != 6:
                return False
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
            return luminance > 0.6

        is_light = _is_light_theme(bg_hex)
        
        # Enforce intelligent contrast for text
        if is_light:
            text_color = hex_to_bgr("#111827") # Very dark slate for light theme
        else:
            text_color = hex_to_bgr("#f8fafc") # Crisp white for dark theme

        # ── Transition effect map ──
        transition_map = {
            "fade-smooth": 3849, "fade": 3849, "morph": 3954,
            "push": 3852, "push-cinematic": 3852, "reveal": 3844, "zoom": 3849, "pan": 3848
        }
        default_trans = 3954  # True Morph Transition (By Object)

        LIVE_DELAY = 0.03
        style_mode = layout_style.get("style_mode", "standard")
        total_slides = len(slide_data_list)

        # ── Build each slide LIVE ──
        for idx, slide_data in enumerate(slide_data_list):
            layout_type = slide_data.get("layout", "ContentImage").lower()
            is_title_slide = (layout_type == "titleslide" or idx == 0)
            is_last_slide = (idx == total_slides - 1)

            slide = presentation.Slides.Add(idx + 1, 12)  # ppLayoutBlank
            time.sleep(LIVE_DELAY)

            # Navigate to this slide so user watches live
            try:
                ppt_app.ActiveWindow.View.GotoSlide(idx + 1)
            except Exception:
                pass

            # ── Background gradient ──
            try:
                bg_fill = slide.Background.Fill
                bg_fill.TwoColorGradient(4, 1)
                bg_fill.GradientStops[1].Color.RGB = grad_start_color
                bg_fill.GradientStops[2].Color.RGB = grad_end_color
            except Exception:
                slide.Background.Fill.Solid()
                slide.Background.Fill.ForeColor.RGB = bg_color
            
            # ── Morph Persistent Background Circle (AnsonPPT Style) ──
            try:
                morph_pos = idx % 4
                positions = [
                    (-500, -500, 2000, 2000),  # Title: massive bleed
                    (550, -250, 700, 700),      # Top right
                    (-200, 300, 500, 500),       # Bottom left
                    (300, -400, 1200, 1200),     # Top center
                ]
                m_left, m_top, m_width, m_height = positions[morph_pos] if is_title_slide else positions[morph_pos]
                
                morph_bg = slide.Shapes.AddShape(9, m_left, m_top, m_width, m_height)
                morph_bg.Name = "!!MorphBgCircle"
                morph_bg.Fill.Solid()
                morph_bg.Fill.ForeColor.RGB = accent_color
                morph_bg.Fill.Transparency = 0.88
                morph_bg.Line.Visible = False
                try: morph_bg.SoftEdge.Radius = 50
                except: pass
                morph_bg.ZOrder(1)
            except Exception:
                pass

            # ── Secondary morph element (smaller, secondary color) ──
            try:
                s_positions = [
                    (700, 350, 400, 400),
                    (-100, -100, 350, 350),
                    (600, 200, 300, 300),
                    (100, 400, 450, 450),
                ]
                s_left, s_top, s_width, s_height = s_positions[idx % 4]
                morph_bg2 = slide.Shapes.AddShape(9, s_left, s_top, s_width, s_height)
                morph_bg2.Name = "!!MorphBgCircle2"
                morph_bg2.Fill.Solid()
                morph_bg2.Fill.ForeColor.RGB = secondary_color
                morph_bg2.Fill.Transparency = 0.92
                morph_bg2.Line.Visible = False
                try: morph_bg2.SoftEdge.Radius = 40
                except: pass
                morph_bg2.ZOrder(1)
            except Exception:
                pass

            # ── Transition: Morph ──
            trans_str = slide_data.get("transition", "").lower()
            trans_val = transition_map.get(trans_str, default_trans)
            try:
                slide.SlideShowTransition.EntryEffect = trans_val
                slide.SlideShowTransition.Duration = 0.8
            except Exception:
                pass

            # (Top and bottom rule lines removed for clean 2026 borderless presentation canvas)
            pass

            # ── Modern Rotating Corner Crosshair (Morph Animation) ──
            try:
                # 149 = msoShapeCross. Naming it !!CornerRotator forces morph to spin it smoothly.
                cross = slide.Shapes.AddShape(149, 900, 18, 16, 16)
                cross.Name = "!!CornerRotator"
                cross.Fill.Solid()
                cross.Fill.ForeColor.RGB = accent_color
                cross.Fill.Transparency = 0.4
                cross.Line.Visible = False
                cross.Rotation = (idx * 90) % 360
            except: pass

            # ── Editorial Tech Dot Grid ──
            try:
                # 3x3 grid of tiny dots in the bottom-left corner
                dot_start_x = 40
                dot_start_y = 440
                for row in range(3):
                    for col in range(3):
                        dot = slide.Shapes.AddShape(9, dot_start_x + (col * 10), dot_start_y + (row * 10), 2, 2)
                        dot.Fill.Solid()
                        dot.Fill.ForeColor.RGB = secondary_color
                        dot.Fill.Transparency = 0.8
                        dot.Line.Visible = False
            except: pass

            # ── Resolve image path ──
            image_keyword = slide_data.get("image_keyword", "")
            image_path = ""
            if image_keyword:
                safe_name = re.sub(r'[^\w\-]', '_', image_keyword.lower())
                base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                temp_dir = os.path.join(base_dir, "data", "temp_images")
                cached_path = os.path.join(temp_dir, f"{safe_name}.jpg")
                if os.path.exists(cached_path):
                    image_path = cached_path

            has_image = bool(image_path) and os.path.exists(image_path)
            time.sleep(LIVE_DELAY)

            if is_title_slide:
                # ════════════════════════════════════
                #  ULTRA-PREMIUM TITLE SLIDE
                # ════════════════════════════════════

                # Hero image on the right half (if available) - Modern Rounded Rect Image Fill
                if has_image:
                    try:
                        # Create rounded rect for picture fill (msoShapeRoundedRectangle = 5)
                        hero_shape = slide.Shapes.AddShape(5, 480, 40, 440, 460)
                        hero_shape.Adjustments[1] = 0.05  # slightly rounded corners
                        hero_shape.Line.Visible = -1
                        hero_shape.Line.ForeColor.RGB = accent_color
                        hero_shape.Line.Weight = 1
                        hero_shape.Line.Transparency = 0.5
                        hero_shape.Fill.UserPicture(image_path)
                        hero_shape.Name = "!!TitleHeroImage"
                        
                        try:
                            hero_shape.Shadow.Type = 21
                            hero_shape.Shadow.Visible = -1
                            hero_shape.Shadow.Blur = 25
                            hero_shape.Shadow.OffsetY = 10
                            hero_shape.Shadow.ForeColor.RGB = hex_to_bgr("#000000")
                            hero_shape.Shadow.Transparency = 0.5
                        except: pass
                        try:
                            eff = slide.TimeLine.MainSequence.AddEffect(hero_shape, 1, 0, 3)
                            eff.Timing.Duration = 1.0
                        except: pass
                    except: pass

                # (Corner bracket decoration blocks removed for clean 2026 borderless presentation canvas)
                pass

                # Accent vertical bar (left side)
                try:
                    v_bar = slide.Shapes.AddShape(1, 50, 120, 5, 250)
                    v_bar.Fill.Solid(); v_bar.Fill.ForeColor.RGB = accent_color; v_bar.Line.Visible = False
                except: pass

                # Main title (left-aligned, large)
                title_text = slide_data.get("title", "")
                title_box = slide.Shapes.AddTextbox(1, 70, 120, 380 if has_image else 840, 150)
                tf = title_box.TextFrame
                tf.WordWrap = True
                p = tf.TextRange
                p.Text = title_text
                p.Font.Name = font_title
                p.Font.Size = 52 if has_image else 64
                p.Font.Bold = True
                p.Font.Color.RGB = accent_color
                p.ParagraphFormat.Alignment = 1  # Left
                try:
                    effect = slide.TimeLine.MainSequence.AddEffect(title_box, 1, 0, 3)
                    effect.Timing.Duration = 0.8
                except: pass

                # Subtitle
                subtitle_text = slide_data.get("subtitle", "")
                if subtitle_text:
                    sub_box = slide.Shapes.AddTextbox(1, 70, 290, 380 if has_image else 800, 50)
                    tf_sub = sub_box.TextFrame
                    tf_sub.WordWrap = True
                    p_sub = tf_sub.TextRange
                    p_sub.Text = subtitle_text
                    p_sub.Font.Name = font_body
                    p_sub.Font.Size = 20
                    p_sub.Font.Color.RGB = text_color
                    p_sub.ParagraphFormat.Alignment = 1
                    try:
                        effect = slide.TimeLine.MainSequence.AddEffect(sub_box, 1, 0, 3)
                        effect.Timing.Duration = 0.6
                        effect.Timing.TriggerDelayTime = 0.2
                    except: pass

                # (Outdated decorative dividers removed for 2026 clean text flow)
                pass

                # Footer
                try:
                    footer_box = slide.Shapes.AddTextbox(1, 40, 490, 450, 25)
                    footer_box.TextFrame.TextRange.Text = f"ASTRYX  \u2022  {datetime.now().strftime('%B %Y')}  \u2022  {total_slides} SLIDES"
                    footer_box.TextFrame.TextRange.Font.Name = font_body
                    footer_box.TextFrame.TextRange.Font.Size = 9
                    footer_box.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#666666") if is_light else hex_to_bgr("#555555")
                    footer_box.TextFrame.TextRange.ParagraphFormat.Alignment = 1
                except: pass
                time.sleep(LIVE_DELAY)

            else:
                # ════════════════════════════════════
                #  CONTENT SLIDE
                # ════════════════════════════════════

                # Left accent sidebar
                try:
                    sidebar = slide.Shapes.AddShape(1, 0, 3, 6, 537)
                    sidebar.Fill.Solid(); sidebar.Fill.ForeColor.RGB = accent_color; sidebar.Line.Visible = False
                except: pass

                # Section number indicator (top-right)
                try:
                    num_label = slide.Shapes.AddTextbox(1, 850, 12, 90, 30)
                    num_label.TextFrame.TextRange.Text = f"{idx:02d} / {total_slides:02d}"
                    num_label.TextFrame.TextRange.Font.Name = font_body
                    num_label.TextFrame.TextRange.Font.Size = 10
                    num_label.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#888888") if is_light else hex_to_bgr("#666666")
                    num_label.TextFrame.TextRange.ParagraphFormat.Alignment = 3
                except: pass

                # ── Category Pill Tag ──
                try:
                    category_pill = slide.Shapes.AddShape(5, 30, 15, 120, 20)  # Rounded Rect
                    category_pill.Adjustments[1] = 0.5  # Full round
                    category_pill.Fill.Solid()
                    category_pill.Fill.ForeColor.RGB = accent_color
                    category_pill.Line.Visible = False
                    
                    # Pill Text
                    tf_pill = category_pill.TextFrame
                    tf_pill.MarginLeft = 0; tf_pill.MarginRight = 0
                    tf_pill.MarginTop = 0; tf_pill.MarginBottom = 0
                    p_pill = tf_pill.TextRange
                    p_pill.Text = "MODULE INSIGHTS" if idx % 2 == 0 else "INTELLIGENCE REPORT"
                    p_pill.Font.Name = font_body
                    p_pill.Font.Size = 7.5
                    p_pill.Font.Bold = True
                    p_pill.Font.Color.RGB = hex_to_bgr("#ffffff") if not is_light else hex_to_bgr("#000000")
                    p_pill.ParagraphFormat.Alignment = 2 # Center
                except:
                    pass

                # Slide title
                title_box = slide.Shapes.AddTextbox(1, 30, 38, 800, 55)
                tf = title_box.TextFrame
                tf.WordWrap = True
                p = tf.TextRange
                p.Text = slide_data.get("title", "")
                p.Font.Name = font_title
                p.Font.Size = 34
                p.Font.Bold = True
                p.Font.Color.RGB = accent_color
                try:
                    effect = slide.TimeLine.MainSequence.AddEffect(title_box, 1, 0, 3)
                    effect.Timing.Duration = 0.5
                except: pass

                # Modern clean accent line
                try:
                    accent_line = slide.Shapes.AddShape(1, 30, 88, 120, 1.5)
                    accent_line.Fill.Solid()
                    accent_line.Fill.ForeColor.RGB = secondary_color
                    accent_line.Line.Visible = False
                    accent_line.ZOrder(2)
                except: pass

                # Subtitle
                subtitle_text = slide_data.get("subtitle", "")
                content_top = 95
                if subtitle_text:
                    sub_box = slide.Shapes.AddTextbox(1, 30, 90, 900, 30)
                    tf_sub = sub_box.TextFrame
                    tf_sub.WordWrap = True
                    p_sub = tf_sub.TextRange
                    p_sub.Text = subtitle_text
                    p_sub.Font.Name = font_body
                    p_sub.Font.Size = 18
                    p_sub.Font.Italic = True
                    p_sub.Font.Color.RGB = secondary_color
                    try:
                        # Fade in, WithPrevious (2)
                        effect = slide.TimeLine.MainSequence.AddEffect(sub_box, 1, 0, 2)
                        effect.Timing.Duration = 0.8
                        effect.Timing.TriggerDelayTime = 0.2
                    except Exception:
                        pass
                    content_top = 135
                    time.sleep(LIVE_DELAY)

                # Layout Position Variation (Clean Split Layout)
                is_right_layout = (idx % 2 == 1)
                
                # For ContentImage layout: clean split with side image panel
                if has_image and layout_type not in ("fullcontent", "bigstat", "chartslide", "timeline", "gridgrid", "comparison", "carousel", "smartartflow", "foldertabs", "picturegrid", "3dmodel", "panorama", "bentogrid", "executivesummary", "infographicprocess", "quotehero", "matrixquadrant", "roadmapgantt", "teamorpersona"):
                    # ── Add side image panel with offset frame & rounded corners ──
                    img_panel_w, img_panel_h = 420, 360
                    if is_right_layout:
                        img_panel_left = 510
                        bullet_left = 30
                        bullet_width = 460
                    else:
                        img_panel_left = 30
                        bullet_left = 480
                        bullet_width = 460
                    
                    try:
                        # Glow outline (msoShapeRoundedRectangle = 5)
                        outline_rect = slide.Shapes.AddShape(5, img_panel_left + (10 if is_right_layout else -10), content_top + 20, img_panel_w, img_panel_h)
                        outline_rect.Fill.Visible = False
                        outline_rect.Line.Visible = -1
                        outline_rect.Line.ForeColor.RGB = secondary_color
                        outline_rect.Line.Weight = 1.5
                        outline_rect.Line.Transparency = 0.5
                        outline_rect.Adjustments[1] = 0.05
                        
                        # Main image container (msoShapeRoundedRectangle = 5)
                        img_shape = slide.Shapes.AddShape(5, img_panel_left, content_top + 10, img_panel_w, img_panel_h)
                        img_shape.Adjustments[1] = 0.05
                        img_shape.Line.Visible = False
                        img_shape.Fill.UserPicture(image_path)
                        img_shape.Name = f"!!SideImage_{idx}"
                        
                        try:
                            img_shape.Shadow.Type = 21
                            img_shape.Shadow.Visible = -1
                            img_shape.Shadow.Blur = 20
                            img_shape.Shadow.OffsetY = 8
                            img_shape.Shadow.ForeColor.RGB = hex_to_bgr("#000000")
                            img_shape.Shadow.Transparency = 0.5
                        except: pass
                        
                        try:
                            eff = slide.TimeLine.MainSequence.AddEffect(img_shape, 1, 0, 3)  # Fade
                            eff.Timing.Duration = 0.8
                        except: pass
                    except Exception as e:
                        logger.warning("side_image_failed", error=str(e))
                        bullet_width = 900
                        bullet_left = 30
                else:
                    bullet_width = 900
                    bullet_left = 30

                # Bullets with premium styling
                bullets = slide_data.get("bullets", [])
                if bullets:
                    if layout_type == "bigstat":
                        # ── BIG STAT LAYOUT ──
                        try:
                            stat_box = slide.Shapes.AddTextbox(1, 50, 150, 860, 200)
                            tf = stat_box.TextFrame
                            p = tf.TextRange
                            p.Text = bullets[0]
                            p.Font.Name = font_title
                            p.Font.Size = 130
                            p.Font.Bold = True
                            p.Font.Color.RGB = accent_color
                            p.ParagraphFormat.Alignment = 2 # Center
                            
                            eff = slide.TimeLine.MainSequence.AddEffect(stat_box, 10, 2, 3) # Fly
                            eff.Timing.Duration = 1.0
                        except: pass
                        
                        if len(bullets) > 1:
                            try:
                                cap_box = slide.Shapes.AddTextbox(1, 50, 380, 860, 100)
                                tf_cap = cap_box.TextFrame
                                tf_cap.WordWrap = True
                                p_cap = tf_cap.TextRange
                                p_cap.Text = bullets[1]
                                p_cap.Font.Name = font_body
                                p_cap.Font.Size = 28
                                p_cap.Font.Color.RGB = text_color
                                p_cap.ParagraphFormat.Alignment = 2 # Center
                                
                                eff2 = slide.TimeLine.MainSequence.AddEffect(cap_box, 1, 0, 3) # Fade
                                eff2.Timing.Duration = 1.0
                            except: pass

                    elif layout_type == "carousel":
                        # ── 3D IMAGE CAROUSEL LAYOUT ──
                        try:
                            # We need 3 images. 1 is the main image. We will grab 2 others from temp_dir
                            carousel_imgs = []
                            if has_image: carousel_imgs.append(image_path)
                            
                            # Grab fallback images from temp_dir
                            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                            temp_dir = os.path.join(base_dir, "data", "temp_images")
                            other_imgs = [f for f in glob.glob(os.path.join(temp_dir, "*.jpg")) if f != image_path]
                            random.shuffle(other_imgs)
                            
                            carousel_imgs.extend(other_imgs[:2])
                            
                            while len(carousel_imgs) < 3:
                                carousel_imgs.append(carousel_imgs[0] if carousel_imgs else "")
                                
                            # Left Image (Back)
                            if carousel_imgs[1]:
                                img_left = slide.Shapes.AddPicture(carousel_imgs[1], False, True, -50, 120, 400, 300)
                                img_left.Name = "!!CarouselLeft"
                                img_left.ZOrder(1)
                                try:
                                    img_left.ThreeD.Visible = -1
                                    img_left.ThreeD.RotationY = 30
                                    img_left.ThreeD.Depth = 10
                                    img_left.PictureFormat.ColorType = 2 # Grayscale
                                except: pass
                                
                            # Right Image (Back)
                            if carousel_imgs[2]:
                                img_right = slide.Shapes.AddPicture(carousel_imgs[2], False, True, 610, 120, 400, 300)
                                img_right.Name = "!!CarouselRight"
                                img_right.ZOrder(1)
                                try:
                                    img_right.ThreeD.Visible = -1
                                    img_right.ThreeD.RotationY = -30
                                    img_right.ThreeD.Depth = 10
                                    img_right.PictureFormat.ColorType = 2 # Grayscale
                                except: pass
                                
                            # Center Image (Front)
                            if carousel_imgs[0]:
                                img_center = slide.Shapes.AddPicture(carousel_imgs[0], False, True, 230, 70, 500, 400)
                                img_center.Name = "!!CarouselCenter"
                                try:
                                    # Heavy glow drop shadow for the front image
                                    img_center.Shadow.Type = 21
                                    img_center.Shadow.Visible = -1
                                    img_center.Shadow.Blur = 30
                                    img_center.Shadow.OffsetY = 20
                                    img_center.Shadow.ForeColor.RGB = accent_color
                                    img_center.Shadow.Transparency = 0.3
                                except: pass
                                
                            # Carousel Title & Subtitle logic is handled by standard title code above
                        except Exception as e:
                            logger.warning("carousel_failed", error=str(e))
                            
                    elif layout_type == "chartslide":
                        # ── NATIVE CHART LAYOUT ──
                        chart_data = slide_data.get("chart_data", [])
                        if chart_data:
                            try:
                                # xlColumnClustered = 51
                                chart_shape = slide.Shapes.AddChart(51, 100, content_top, 760, 350)
                                chart = chart_shape.Chart
                                chart.HasTitle = False
                                
                                # Access chart data worksheet
                                wb = chart.ChartData.Workbook
                                ws = wb.Worksheets(1)
                                
                                ws.Range("A1:B100").ClearContents()
                                ws.Range("A1").Value = "Category"
                                ws.Range("B1").Value = "Value"
                                
                                for row_idx, item in enumerate(chart_data[:10]): # Limit to 10 for safety
                                    ws.Range(f"A{row_idx+2}").Value = str(item.get("label", f"Item {row_idx+1}"))
                                    ws.Range(f"B{row_idx+2}").Value = float(item.get("value", 0))
                                    
                                chart.SetSourceData(Source=ws.Range(f"A1:B{len(chart_data[:10])+1}").Address)
                                try:
                                    wb.Application.Quit()
                                except: pass
                                
                                # Gamma.ai Style Gradient Data Viz
                                try:
                                    series = chart.SeriesCollection(1)
                                    series.Format.Fill.TwoColorGradient(1, 1)
                                    series.Format.Fill.GradientStops(1).Color.RGB = grad_start_color
                                    series.Format.Fill.GradientStops(2).Color.RGB = grad_end_color
                                    chart.ChartGroups(1).GapWidth = 50
                                except: pass
                                
                                eff = slide.TimeLine.MainSequence.AddEffect(chart_shape, 10, 2, 3)
                                eff.Timing.Duration = 0.8
                            except Exception as e:
                                logger.warning("chart_generation_failed", error=str(e))
                                layout_type = "gridgrid" # Fallback
                        else:
                            layout_type = "gridgrid"

                    elif layout_type == "3dmodel":
                        # ── 3D MODEL NATIVE ROTATIONS ──
                        try:
                            # We simulate 3D models with 3D text extrusions or shapes
                            shape = slide.Shapes.AddShape(5, 300, content_top, 360, 300)
                            shape.Name = "!!3DModelShape"
                            shape.Fill.Solid()
                            shape.Fill.ForeColor.RGB = accent_color
                            shape.Line.Visible = False
                            
                            # Extreme 3D Bevel & Extrusion
                            shape.ThreeD.Visible = -1
                            shape.ThreeD.ExtrusionColor.RGB = secondary_color
                            shape.ThreeD.Depth = 50
                            
                            # Different rotation based on slide index for morphing
                            shape.ThreeD.RotationX = (idx * 45) % 360
                            shape.ThreeD.RotationY = (idx * 60) % 360
                            
                            tbox = slide.Shapes.AddTextbox(1, 100, content_top + 320, 760, 100)
                            tbox.TextFrame.TextRange.Text = " ".join(bullets)
                            tbox.TextFrame.TextRange.Font.Color.RGB = text_color
                        except Exception as e:
                            logger.warning("3dmodel_failed", error=str(e))
                            
                    elif layout_type == "panorama":
                        # ── PANORAMIC SCROLLING BACKGROUND ──
                        try:
                            # Find the existing image and stretch it insanely wide
                            for sh in slide.Shapes:
                                if sh.Type == 13: # Picture
                                    sh.Width = 2500
                                    sh.Height = 800
                                    # Shift left based on index
                                    sh.Left = -(idx % 3) * 600
                                    sh.Name = "!!PanoramaBg"
                                    sh.ZOrder(1)
                                    break
                                    
                            # Add simple text box over it
                            tbox = slide.Shapes.AddTextbox(1, 100, content_top, 760, 300)
                            tf = tbox.TextFrame
                            tf.TextRange.Text = " ".join(bullets)
                            tf.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff")
                            
                            # Solid backing for readability
                            tbox.Fill.Solid()
                            tbox.Fill.ForeColor.RGB = hex_to_bgr("#000000")
                            tbox.Fill.Transparency = 0.5
                        except: pass
                        
                    elif layout_type == "comparison":
                        # ── SPLIT SCREEN COMPARISON ──
                        try:
                            # Left Card
                            left_card = slide.Shapes.AddShape(5, 50, content_top, 400, 350)
                            left_card.Fill.Solid()
                            left_card.Fill.ForeColor.RGB = accent_color
                            left_card.Line.Visible = False
                            left_card.Shadow.Type = 21; left_card.Shadow.Visible = -1
                            
                            # Right Card
                            right_card = slide.Shapes.AddShape(5, 510, content_top, 400, 350)
                            right_card.Fill.Solid()
                            right_card.Fill.ForeColor.RGB = secondary_color
                            right_card.Line.Visible = False
                            right_card.Shadow.Type = 21; right_card.Shadow.Visible = -1
                            
                            # Left Fly
                            eff_l = slide.TimeLine.MainSequence.AddEffect(left_card, 10, 1, 3) # Fly from left
                            
                            # Right Fly
                            eff_r = slide.TimeLine.MainSequence.AddEffect(right_card, 10, 2, 3) # Fly from right
                            
                            # Text — split bullets between left and right
                            mid = max(1, len(bullets) // 2)
                            left_text = "\n".join(f"▸ {b}" for b in bullets[:mid])
                            right_text = "\n".join(f"▸ {b}" for b in bullets[mid:]) if len(bullets) > mid else bullets[-1] if bullets else ""
                            
                            if left_text:
                                tl = slide.Shapes.AddTextbox(1, 70, content_top + 30, 360, 290)
                                tl.TextFrame.WordWrap = True
                                tl.TextFrame.TextRange.Text = left_text
                                tl.TextFrame.TextRange.Font.Name = font_body
                                tl.TextFrame.TextRange.Font.Size = 18
                                tl.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff")
                            if right_text:
                                tr = slide.Shapes.AddTextbox(1, 530, content_top + 30, 360, 290)
                                tr.TextFrame.WordWrap = True
                                tr.TextFrame.TextRange.Text = right_text
                                tr.TextFrame.TextRange.Font.Name = font_body
                                tr.TextFrame.TextRange.Font.Size = 18
                                tr.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff")
                            
                            # VS divider
                            try:
                                vs = slide.Shapes.AddTextbox(1, 455, content_top + 140, 50, 40)
                                vs.TextFrame.TextRange.Text = "VS"
                                vs.TextFrame.TextRange.Font.Size = 16
                                vs.TextFrame.TextRange.Font.Bold = True
                                vs.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff")
                                vs.TextFrame.TextRange.ParagraphFormat.Alignment = 2
                            except: pass
                        except: pass

                    elif layout_type == "foldertabs":
                        # ── PHYSICAL FOLDER TABS ──
                        try:
                            tab_w = 760 // max(1, len(bullets))
                            for b_idx, b_text in enumerate(bullets):
                                # Is this the active tab?
                                is_active = (b_idx == (idx % len(bullets)))
                                
                                # Draw Trapezoid Tab
                                tab = slide.Shapes.AddShape(3, 100 + (b_idx * tab_w), content_top - 40, tab_w - 5, 40)
                                tab.Name = f"!!FolderTab_{b_idx}"
                                tab.Fill.Solid()
                                tab.Fill.ForeColor.RGB = accent_color if is_active else secondary_color
                                tab.Line.Visible = False
                                
                                # Draw corresponding folder body if active
                                if is_active:
                                    body = slide.Shapes.AddShape(1, 100, content_top, 760, 300)
                                    body.Name = "!!FolderBody"
                                    body.Fill.Solid()
                                    body.Fill.ForeColor.RGB = accent_color
                                    body.Line.Visible = False
                                    
                                    tbox = slide.Shapes.AddTextbox(1, 120, content_top + 20, 720, 260)
                                    tbox.TextFrame.TextRange.Text = b_text
                                    tbox.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff")
                        except: pass
                        
                    elif layout_type == "picturegrid":
                        # ── PICTURE MOSAIC ──
                        try:
                            base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                            temp_dir = os.path.join(base_dir, "data", "temp_images")
                            imgs = glob.glob(os.path.join(temp_dir, "*.jpg"))
                            random.shuffle(imgs)
                            
                            grid_imgs = []
                            if has_image: grid_imgs.append(image_path)
                            grid_imgs.extend(imgs[:4])
                            
                            while len(grid_imgs) < 4:
                                grid_imgs.append(grid_imgs[0] if grid_imgs else "")
                                
                            coords = [(100, content_top), (490, content_top), (100, content_top + 180), (490, content_top + 180)]
                            
                            # Expand one randomly based on index
                            expand_idx = idx % 4
                            
                            for i in range(4):
                                if not grid_imgs[i]: continue
                                if i == expand_idx:
                                    # Massive hero image
                                    sh = slide.Shapes.AddPicture(grid_imgs[i], False, True, 100, content_top, 760, 350)
                                    sh.ZOrder(0)
                                else:
                                    # Normal grid image
                                    cx, cy = coords[i]
                                    sh = slide.Shapes.AddPicture(grid_imgs[i], False, True, cx, cy, 370, 160)
                                sh.Name = f"!!GridPic_{i}"
                        except: pass

                    elif layout_type == "smartartflow":
                        # ── SMARTART FLOW LAYOUT ──
                        try:
                            # 115 is often Basic Process or a flow. We use a generic one.
                            layout = ppt_app.SmartArtLayouts(115) 
                            smartart = slide.Shapes.AddSmartArt(layout, 100, content_top, 760, 350)
                            
                            nodes = smartart.SmartArt.AllNodes
                            while nodes.Count < len(bullets):
                                nodes.Add()
                            while nodes.Count > len(bullets) and nodes.Count > 1:
                                nodes.Item(nodes.Count).Delete()
                                
                            for n_idx, bullet in enumerate(bullets):
                                nodes.Item(n_idx + 1).TextFrame2.TextRange.Text = bullet
                                
                            eff = slide.TimeLine.MainSequence.AddEffect(smartart, 10, 2, 3)
                            eff.Timing.Duration = 0.8
                        except Exception as e:
                            logger.warning("smartart_generation_failed", error=str(e))
                            layout_type = "timeline" # Fallback

                    elif layout_type == "bentogrid":
                        # ── ULTRA-PREMIUM BENTO GRID LAYOUT ──
                        try:
                            # Hero Card (Left, large: 430w x 350h)
                            bento_hero = slide.Shapes.AddShape(5, 40, content_top + 5, 430, 350)
                            bento_hero.Adjustments[1] = 0.05
                            bento_hero.Fill.Solid()
                            bento_hero.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                            bento_hero.Fill.Transparency = 0.1
                            bento_hero.Line.Visible = -1
                            bento_hero.Line.ForeColor.RGB = accent_color
                            bento_hero.Line.Weight = 1.5
                            bento_hero.Line.Transparency = 0.4
                            bento_hero.Shadow.Type = 21
                            bento_hero.Shadow.Visible = -1
                            bento_hero.Shadow.Blur = 20
                            bento_hero.Shadow.ForeColor.RGB = hex_to_bgr("#000000")
                            
                            # Hero card title & content
                            hero_tb = slide.Shapes.AddTextbox(1, 60, content_top + 25, 390, 310)
                            hero_tf = hero_tb.TextFrame
                            hero_tf.WordWrap = True
                            hero_p = hero_tf.TextRange
                            hero_bullet = bullets[0] if bullets else "Core strategic pillar and analytical foundation."
                            hero_p.Text = f"CORE PILLAR\n\n{hero_bullet}"
                            hero_p.Font.Name = font_body
                            hero_p.Font.Size = 20
                            hero_p.Font.Color.RGB = text_color
                            hero_p.ParagraphFormat.Alignment = 1
                            
                            try:
                                hero_p.Lines(1).Font.Size = 11
                                hero_p.Lines(1).Font.Bold = True
                                hero_p.Lines(1).Font.Color.RGB = accent_color
                            except: pass

                            if has_image:
                                try:
                                    sub_img = slide.Shapes.AddShape(5, 60, content_top + 180, 390, 160)
                                    sub_img.Adjustments[1] = 0.04
                                    sub_img.Fill.UserPicture(image_path)
                                    sub_img.Line.Visible = False
                                except: pass

                            # 2 Stacked Cards on Right (each 430w x 165h)
                            bento_right_bullets = bullets[1:3] if len(bullets) > 1 else ["Key operational advantage and core impact.", "Performance metric and strategic outcome."]
                            for b_i, b_txt in enumerate(bento_right_bullets):
                                cy = content_top + 5 + (b_i * 185)
                                sc = slide.Shapes.AddShape(5, 490, cy, 430, 165)
                                sc.Adjustments[1] = 0.06
                                sc.Fill.Solid()
                                sc.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#ffffff")
                                sc.Fill.Transparency = 0.15
                                sc.Line.Visible = -1
                                sc.Line.ForeColor.RGB = secondary_color if b_i == 0 else accent_color
                                sc.Line.Weight = 1.2
                                sc.Line.Transparency = 0.5
                                sc.Shadow.Type = 21
                                sc.Shadow.Visible = -1
                                sc.Shadow.Blur = 15

                                # Card badge
                                sbadge = slide.Shapes.AddShape(5, 510, cy + 18, 90, 22)
                                sbadge.Adjustments[1] = 0.5
                                sbadge.Fill.Solid()
                                sbadge.Fill.ForeColor.RGB = secondary_color if b_i == 0 else accent_color
                                sbadge.Line.Visible = False
                                sbadge_tb = sbadge.TextFrame
                                sbadge_tb.TextRange.Text = f"INSIGHT 0{b_i+1}"
                                sbadge_tb.TextRange.Font.Size = 8
                                sbadge_tb.TextRange.Font.Bold = True
                                sbadge_tb.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff") if not is_light else hex_to_bgr("#000000")
                                sbadge_tb.TextRange.ParagraphFormat.Alignment = 2

                                stbox = slide.Shapes.AddTextbox(1, 510, cy + 48, 390, 105)
                                stbox.TextFrame.WordWrap = True
                                stbox.TextFrame.TextRange.Text = b_txt
                                stbox.TextFrame.TextRange.Font.Name = font_body
                                stbox.TextFrame.TextRange.Font.Size = 17
                                stbox.TextFrame.TextRange.Font.Color.RGB = text_color

                                eff = slide.TimeLine.MainSequence.AddEffect(sc, 1, 0, 3)
                                eff.Timing.Duration = 0.5
                                eff.Timing.TriggerDelayTime = b_i * 0.15
                        except Exception as e:
                            logger.warning("bentogrid_failed", error=str(e))

                    elif layout_type == "executivesummary":
                        # ── EXECUTIVE SUMMARY WITH KPI RIBBON ──
                        try:
                            kpi_stats = [
                                ("99.8%", "Reliability Standard"),
                                ("4.8x", "Efficiency Multiplier"),
                                ("<15ms", "Autonomous Latency")
                            ]
                            for k_i, (k_val, k_lbl) in enumerate(kpi_stats):
                                k_x = 40 + (k_i * 300)
                                k_card = slide.Shapes.AddShape(5, k_x, content_top + 5, 280, 75)
                                k_card.Adjustments[1] = 0.1
                                k_card.Fill.Solid()
                                k_card.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f1f5f9")
                                k_card.Fill.Transparency = 0.2
                                k_card.Line.Visible = -1
                                k_card.Line.ForeColor.RGB = accent_color
                                k_card.Line.Weight = 1.2
                                k_card.Line.Transparency = 0.5
                                
                                k_num = slide.Shapes.AddTextbox(1, k_x + 15, content_top + 10, 250, 38)
                                k_num.TextFrame.TextRange.Text = k_val
                                k_num.TextFrame.TextRange.Font.Name = font_title
                                k_num.TextFrame.TextRange.Font.Size = 24
                                k_num.TextFrame.TextRange.Font.Bold = True
                                k_num.TextFrame.TextRange.Font.Color.RGB = accent_color
                                
                                k_sub = slide.Shapes.AddTextbox(1, k_x + 15, content_top + 45, 250, 25)
                                k_sub.TextFrame.TextRange.Text = k_lbl
                                k_sub.TextFrame.TextRange.Font.Name = font_body
                                k_sub.TextFrame.TextRange.Font.Size = 10
                                k_sub.TextFrame.TextRange.Font.Color.RGB = text_color
                                k_sub.TextFrame.TextRange.Font.Bold = True

                            for c_i in range(2):
                                cx = 40 + (c_i * 450)
                                cy = content_top + 95
                                dcard = slide.Shapes.AddShape(5, cx, cy, 430, 250)
                                dcard.Adjustments[1] = 0.05
                                dcard.Fill.Solid()
                                dcard.Fill.ForeColor.RGB = hex_to_bgr("#111827") if not is_light else hex_to_bgr("#ffffff")
                                dcard.Fill.Transparency = 0.2
                                dcard.Line.Visible = -1
                                dcard.Line.ForeColor.RGB = secondary_color
                                dcard.Line.Weight = 1.0
                                dcard.Line.Transparency = 0.4
                                dcard.Shadow.Type = 21; dcard.Shadow.Visible = -1

                                dtbox = slide.Shapes.AddTextbox(1, cx + 20, cy + 20, 390, 210)
                                dtbox.TextFrame.WordWrap = True
                                if c_i == 0:
                                    dtbox.TextFrame.TextRange.Text = "STRATEGIC OVERVIEW\n\n" + (bullets[0] if bullets else "Foundational strategic insights and architectural readiness.")
                                else:
                                    dtbox.TextFrame.TextRange.Text = "DEPLOYMENT MILESTONES\n\n" + (bullets[1] if len(bullets) > 1 else (bullets[0] if bullets else "Structured milestones aligned with target operational objectives."))
                                dtbox.TextFrame.TextRange.Font.Name = font_body
                                dtbox.TextFrame.TextRange.Font.Size = 17
                                dtbox.TextFrame.TextRange.Font.Color.RGB = text_color
                                try:
                                    dtbox.TextFrame.TextRange.Lines(1).Font.Size = 12
                                    dtbox.TextFrame.TextRange.Lines(1).Font.Bold = True
                                    dtbox.TextFrame.TextRange.Lines(1).Font.Color.RGB = accent_color
                                except: pass
                        except Exception as e:
                            logger.warning("executivesummary_failed", error=str(e))

                    elif layout_type == "infographicprocess":
                        # ── INFOGRAPHIC PROCESS / JOURNEY ──
                        try:
                            num_steps = min(4, max(2, len(bullets)))
                            step_w = 860 // num_steps
                            for s_i in range(num_steps):
                                sx = 50 + (s_i * step_w)
                                sy = content_top + 15
                                card_w = step_w - 20
                                
                                scard = slide.Shapes.AddShape(5, sx, sy, card_w, 330)
                                scard.Adjustments[1] = 0.05
                                scard.Fill.Solid()
                                scard.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                                scard.Fill.Transparency = 0.2
                                scard.Line.Visible = -1
                                scard.Line.ForeColor.RGB = accent_color if s_i % 2 == 0 else secondary_color
                                scard.Line.Weight = 1.5
                                scard.Line.Transparency = 0.5
                                scard.Shadow.Type = 21; scard.Shadow.Visible = -1

                                snum = slide.Shapes.AddTextbox(1, sx + 15, sy + 15, card_w - 30, 60)
                                snum.TextFrame.TextRange.Text = f"0{s_i+1}"
                                snum.TextFrame.TextRange.Font.Name = font_title
                                snum.TextFrame.TextRange.Font.Size = 42
                                snum.TextFrame.TextRange.Font.Bold = True
                                snum.TextFrame.TextRange.Font.Color.RGB = accent_color if s_i % 2 == 0 else secondary_color

                                stag = slide.Shapes.AddShape(5, sx + 15, sy + 80, 85, 20)
                                stag.Adjustments[1] = 0.5
                                stag.Fill.Solid()
                                stag.Fill.ForeColor.RGB = accent_color if s_i % 2 == 0 else secondary_color
                                stag.Line.Visible = False
                                stag.TextFrame.TextRange.Text = f"PHASE 0{s_i+1}"
                                stag.TextFrame.TextRange.Font.Size = 7.5
                                stag.TextFrame.TextRange.Font.Bold = True
                                stag.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#000000") if is_light else hex_to_bgr("#ffffff")
                                stag.TextFrame.TextRange.ParagraphFormat.Alignment = 2

                                sbody = slide.Shapes.AddTextbox(1, sx + 15, sy + 115, card_w - 30, 190)
                                sbody.TextFrame.WordWrap = True
                                sbody.TextFrame.TextRange.Text = bullets[s_i] if s_i < len(bullets) else "Phase deliverable execution"
                                sbody.TextFrame.TextRange.Font.Name = font_body
                                sbody.TextFrame.TextRange.Font.Size = 16
                                sbody.TextFrame.TextRange.Font.Color.RGB = text_color

                                eff = slide.TimeLine.MainSequence.AddEffect(scard, 1, 0, 3)
                                eff.Timing.Duration = 0.5
                                eff.Timing.TriggerDelayTime = s_i * 0.15
                        except Exception as e:
                            logger.warning("infographicprocess_failed", error=str(e))

                    elif layout_type == "quotehero":
                        # ── CINEMATIC QUOTE HERO ──
                        try:
                            qglyph = slide.Shapes.AddTextbox(1, 50, content_top - 20, 200, 140)
                            qglyph.TextFrame.TextRange.Text = "“"
                            qglyph.TextFrame.TextRange.Font.Name = font_title
                            qglyph.TextFrame.TextRange.Font.Size = 140
                            qglyph.TextFrame.TextRange.Font.Bold = True
                            qglyph.TextFrame.TextRange.Font.Color.RGB = accent_color
                            qglyph.TextFrame.TextRange.Font.Transparency = 0.5
                            
                            quote_text = bullets[0] if bullets else "Pioneering the future through autonomous cognitive design."
                            qbox = slide.Shapes.AddTextbox(1, 80, content_top + 60, 800, 180)
                            qbox.TextFrame.WordWrap = True
                            qp = qbox.TextFrame.TextRange
                            qp.Text = f'"{quote_text}"'
                            qp.Font.Name = font_title
                            qp.Font.Size = 28
                            qp.Font.Italic = True
                            qp.Font.Bold = True
                            qp.Font.Color.RGB = text_color
                            qp.ParagraphFormat.Alignment = 2

                            author_text = bullets[1] if len(bullets) > 1 else "Executive Perspective"
                            abadge = slide.Shapes.AddShape(5, 340, content_top + 270, 280, 40)
                            abadge.Adjustments[1] = 0.5
                            abadge.Fill.Solid()
                            abadge.Fill.ForeColor.RGB = accent_color
                            abadge.Line.Visible = False
                            abadge.TextFrame.TextRange.Text = f"—  {author_text}  —"
                            abadge.TextFrame.TextRange.Font.Name = font_body
                            abadge.TextFrame.TextRange.Font.Size = 12
                            abadge.TextFrame.TextRange.Font.Bold = True
                            abadge.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#000000") if is_light else hex_to_bgr("#ffffff")
                            abadge.TextFrame.TextRange.ParagraphFormat.Alignment = 2

                            eff = slide.TimeLine.MainSequence.AddEffect(qbox, 1, 0, 3)
                            eff.Timing.Duration = 0.8
                        except Exception as e:
                            logger.warning("quotehero_failed", error=str(e))

                    elif layout_type == "matrixquadrant":
                        # ── 2x2 MATRIX QUADRANT ──
                        try:
                            qw, qh = 410, 160
                            q_coords = [
                                (60, content_top + 10, "HIGH IMPACT / LOW EFFORT", accent_color),
                                (490, content_top + 10, "HIGH IMPACT / HIGH EFFORT", secondary_color),
                                (60, content_top + 185, "LOW IMPACT / LOW EFFORT", hex_to_bgr("#64748b")),
                                (490, content_top + 185, "LOW IMPACT / HIGH EFFORT", hex_to_bgr("#475569"))
                            ]
                            for q_i, (qx, qy, q_lbl, q_clr) in enumerate(q_coords):
                                qcard = slide.Shapes.AddShape(5, qx, qy, qw, qh)
                                qcard.Adjustments[1] = 0.06
                                qcard.Fill.Solid()
                                qcard.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                                qcard.Fill.Transparency = 0.15
                                qcard.Line.Visible = -1
                                qcard.Line.ForeColor.RGB = q_clr
                                qcard.Line.Weight = 1.2
                                qcard.Line.Transparency = 0.5
                                
                                qtb = slide.Shapes.AddTextbox(1, qx + 15, qy + 12, qw - 30, qh - 24)
                                qtb.TextFrame.WordWrap = True
                                qbullet = bullets[q_i] if q_i < len(bullets) else f"Quadrant initiative {q_i+1}"
                                qtb.TextFrame.TextRange.Text = f"{q_lbl}\n\n{qbullet}"
                                qtb.TextFrame.TextRange.Font.Name = font_body
                                qtb.TextFrame.TextRange.Font.Size = 16
                                qtb.TextFrame.TextRange.Font.Color.RGB = text_color
                                try:
                                    qtb.TextFrame.TextRange.Lines(1).Font.Size = 9
                                    qtb.TextFrame.TextRange.Lines(1).Font.Bold = True
                                    qtb.TextFrame.TextRange.Lines(1).Font.Color.RGB = q_clr
                                except: pass
                        except Exception as e:
                            logger.warning("matrixquadrant_failed", error=str(e))

                    elif layout_type == "roadmapgantt":
                        # ── ROADMAP GANTT MILESTONES ──
                        try:
                            quarters = [
                                ("Q1 2026", "COMPLETED", accent_color),
                                ("Q2 2026", "ACTIVE", secondary_color),
                                ("Q3 2026", "PLANNED", accent_color),
                                ("Q4 2026", "VISION", hex_to_bgr("#64748b"))
                            ]
                            for r_i, (q_name, q_status, q_clr) in enumerate(quarters):
                                ry = content_top + 10 + (r_i * 85)
                                r_row = slide.Shapes.AddShape(5, 50, ry, 860, 72)
                                r_row.Adjustments[1] = 0.1
                                r_row.Fill.Solid()
                                r_row.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                                r_row.Fill.Transparency = 0.2
                                r_row.Line.Visible = -1
                                r_row.Line.ForeColor.RGB = q_clr
                                r_row.Line.Weight = 1.2
                                r_row.Line.Transparency = 0.5
                                
                                qbadge = slide.Shapes.AddShape(5, 65, ry + 15, 90, 42)
                                qbadge.Adjustments[1] = 0.2
                                qbadge.Fill.Solid()
                                qbadge.Fill.ForeColor.RGB = q_clr
                                qbadge.Line.Visible = False
                                qbadge.TextFrame.TextRange.Text = f"{q_name}\n{q_status}"
                                qbadge.TextFrame.TextRange.Font.Size = 9
                                qbadge.TextFrame.TextRange.Font.Bold = True
                                qbadge.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#000000") if is_light else hex_to_bgr("#ffffff")
                                qbadge.TextFrame.TextRange.ParagraphFormat.Alignment = 2

                                rtext = bullets[r_i] if r_i < len(bullets) else f"Key phase objectives and core deliverables for {q_name}."
                                r_tb = slide.Shapes.AddTextbox(1, 170, ry + 12, 720, 50)
                                r_tb.TextFrame.WordWrap = True
                                r_tb.TextFrame.TextRange.Text = rtext
                                r_tb.TextFrame.TextRange.Font.Name = font_body
                                r_tb.TextFrame.TextRange.Font.Size = 16
                                r_tb.TextFrame.TextRange.Font.Color.RGB = text_color
                        except Exception as e:
                            logger.warning("roadmapgantt_failed", error=str(e))

                    elif layout_type == "teamorpersona":
                        # ── TEAM & PERSONA ARCHETYPE ──
                        try:
                            n_cards = min(3, max(2, len(bullets)))
                            card_w = 840 // n_cards
                            for t_i in range(n_cards):
                                tx = 60 + (t_i * card_w)
                                ty = content_top + 15
                                cw = card_w - 20
                                tcard = slide.Shapes.AddShape(5, tx, ty, cw, 330)
                                tcard.Adjustments[1] = 0.06
                                tcard.Fill.Solid()
                                tcard.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                                tcard.Fill.Transparency = 0.2
                                tcard.Line.Visible = -1
                                tcard.Line.ForeColor.RGB = accent_color if t_i % 2 == 0 else secondary_color
                                tcard.Line.Weight = 1.2
                                tcard.Line.Transparency = 0.5
                                tcard.Shadow.Type = 21; tcard.Shadow.Visible = -1

                                av = slide.Shapes.AddShape(9, tx + (cw // 2) - 30, ty + 20, 60, 60)
                                av.Fill.Solid()
                                av.Fill.ForeColor.RGB = accent_color if t_i % 2 == 0 else secondary_color
                                av.Line.Visible = False

                                role_names = ["LEAD ARCHITECT", "STRATEGY DIRECTOR", "PRINCIPAL RESEARCHER"]
                                rbadge = slide.Shapes.AddShape(5, tx + (cw // 2) - 65, ty + 90, 130, 22)
                                rbadge.Adjustments[1] = 0.5
                                rbadge.Fill.Solid()
                                rbadge.Fill.ForeColor.RGB = accent_color if t_i % 2 == 0 else secondary_color
                                rbadge.Line.Visible = False
                                rbadge.TextFrame.TextRange.Text = role_names[t_i % len(role_names)]
                                rbadge.TextFrame.TextRange.Font.Size = 7.5
                                rbadge.TextFrame.TextRange.Font.Bold = True
                                rbadge.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#000000") if is_light else hex_to_bgr("#ffffff")
                                rbadge.TextFrame.TextRange.ParagraphFormat.Alignment = 2

                                ttb = slide.Shapes.AddTextbox(1, tx + 15, ty + 125, cw - 30, 185)
                                ttb.TextFrame.WordWrap = True
                                ttb.TextFrame.TextRange.Text = bullets[t_i] if t_i < len(bullets) else "Key impact domain and strategic focus."
                                ttb.TextFrame.TextRange.Font.Name = font_body
                                ttb.TextFrame.TextRange.Font.Size = 16
                                ttb.TextFrame.TextRange.Font.Color.RGB = text_color
                        except Exception as e:
                            logger.warning("teamorpersona_failed", error=str(e))

                    elif layout_type == "gridgrid":
                        # ── GRID / CARDS LAYOUT ──
                        card_width = 420
                        card_height = 170
                        start_x = 40
                        start_y = content_top + 5
                        gap_x = 30
                        gap_y = 20
                        
                        for b_idx, bullet in enumerate(bullets[:4]):
                            row = b_idx // 2
                            col = b_idx % 2
                            cx = start_x + (col * (card_width + gap_x))
                            cy = start_y + (row * (card_height + gap_y))
                            
                            try:
                                card = slide.Shapes.AddShape(5, cx, cy, card_width, card_height)  # Rounded Rect
                                card.Adjustments[1] = 0.08
                                card.Fill.Solid()
                                card.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                                card.Fill.Transparency = 0.15
                                card.Line.Visible = -1
                                card.Line.ForeColor.RGB = accent_color
                                card.Line.Weight = 1.5
                                card.Line.Transparency = 0.5
                                
                                # Number badge
                                try:
                                    badge = slide.Shapes.AddShape(9, cx + 15, cy + 15, 32, 32)  # Circle
                                    badge.Fill.Solid()
                                    badge.Fill.ForeColor.RGB = accent_color
                                    badge.Line.Visible = False
                                    badge_text = slide.Shapes.AddTextbox(1, cx + 15, cy + 15, 32, 32)
                                    badge_text.TextFrame.TextRange.Text = str(b_idx + 1)
                                    badge_text.TextFrame.TextRange.Font.Size = 14
                                    badge_text.TextFrame.TextRange.Font.Bold = True
                                    badge_text.TextFrame.TextRange.Font.Color.RGB = hex_to_bgr("#ffffff") if not is_light else hex_to_bgr("#000000")
                                    badge_text.TextFrame.TextRange.ParagraphFormat.Alignment = 2  # Center
                                    badge_text.TextFrame.VerticalAnchor = 3  # Middle
                                except: pass
                                
                                tbox = slide.Shapes.AddTextbox(1, cx + 55, cy + 20, card_width - 75, card_height - 40)
                                tf = tbox.TextFrame
                                tf.WordWrap = True
                                tf.VerticalAnchor = 3  # msoAnchorMiddle
                                p = tf.TextRange
                                p.Text = bullet
                                p.Font.Name = font_body
                                p.Font.Size = 18
                                p.Font.Color.RGB = text_color
                                
                                eff = slide.TimeLine.MainSequence.AddEffect(card, 1, 0, 3)  # Fade
                                eff.Timing.Duration = 0.4
                                eff.Timing.TriggerDelayTime = b_idx * 0.12
                            except: pass

                    elif layout_type == "timeline":
                        # ── TIMELINE LAYOUT ──
                        try:
                            # Main horizontal axis line
                            axis = slide.Shapes.AddShape(1, 100, content_top + 150, 760, 4)
                            axis.Fill.Solid()
                            axis.Fill.ForeColor.RGB = accent_color
                            axis.Line.Visible = False
                        except: pass
                        
                        step_x = 760 // max(1, len(bullets))
                        for b_idx, bullet in enumerate(bullets):
                            cx = 100 + (b_idx * step_x) + (step_x // 2) - 10
                            cy = content_top + 142
                            try:
                                # Glowing Node circle
                                node = slide.Shapes.AddShape(9, cx, cy, 20, 20)
                                node.Fill.Solid()
                                node.Fill.ForeColor.RGB = secondary_color
                                node.Line.Visible = False
                                node.Shadow.Type = 21
                                node.Shadow.Visible = -1
                                node.Shadow.Blur = 15
                                node.Shadow.ForeColor.RGB = secondary_color
                                
                                # Alternate text boxes above and below the line
                                t_top = content_top if b_idx % 2 == 0 else content_top + 180
                                
                                tbox = slide.Shapes.AddTextbox(1, cx - (step_x // 2) + 10, t_top, step_x - 20, 140)
                                tf = tbox.TextFrame
                                tf.WordWrap = True
                                p = tf.TextRange
                                p.Text = bullet
                                p.Font.Name = font_body
                                p.Font.Size = 16
                                p.Font.Color.RGB = text_color
                                p.ParagraphFormat.Alignment = 2 # Center
                                
                                eff = slide.TimeLine.MainSequence.AddEffect(node, 10, 2, 3) # Fly
                                eff.Timing.TriggerDelayTime = b_idx * 0.2
                                
                                eff2 = slide.TimeLine.MainSequence.AddEffect(tbox, 1, 0, 3) # Fade
                                eff2.Timing.TriggerDelayTime = b_idx * 0.2 + 0.1
                            except: pass

                    else:
                        # ── CLEAN PROFESSIONAL BULLETS (ContentImage / FullContent) ──
                        # Single text block with accent bullet markers — no cluttered individual cards
                        try:
                            # Calculate available height
                            available_height = 500 - content_top - 20
                            
                            # Build formatted bullet text with accent markers
                            bullet_text = ""
                            for b_idx, bullet in enumerate(bullets):
                                marker = "▸  " if not is_light else "▪  "
                                bullet_text += f"{marker}{bullet}"
                                if b_idx < len(bullets) - 1:
                                    bullet_text += "\n\n"
                            
                            # Single clean text box for all bullets
                            tbox = slide.Shapes.AddTextbox(1, bullet_left + 10, content_top + 15, bullet_width - 20, available_height)
                            tf = tbox.TextFrame
                            tf.WordWrap = True
                            tf.VerticalAnchor = 1  # msoAnchorTop
                            p = tf.TextRange
                            p.Text = bullet_text
                            p.Font.Name = font_body
                            p.Font.Size = 20
                            p.Font.Color.RGB = text_color
                            p.ParagraphFormat.Alignment = 1  # Left align
                            p.ParagraphFormat.SpaceAfter = 12  # Space between bullets
                            
                            # Color the accent markers
                            for b_idx in range(len(bullets)):
                                try:
                                    # Find each marker and color it
                                    start_pos = bullet_text.find("▸" if not is_light else "▪", 
                                                                  sum(len(f"▸  {b}\n\n") for b in bullets[:b_idx]) if b_idx > 0 else 0)
                                    if start_pos >= 0:
                                        p.Characters(start_pos + 1, 1).Font.Color.RGB = accent_color
                                        p.Characters(start_pos + 1, 1).Font.Size = 22
                                except: pass
                            
                            try:
                                eff = slide.TimeLine.MainSequence.AddEffect(tbox, 1, 0, 3)  # Fade
                                eff.Timing.Duration = 0.6
                            except: pass
                        except: pass
                    
                    time.sleep(LIVE_DELAY)

                pass

            time.sleep(0.2)

        # ── Go to slide 1 and bring to front ──
        _bring_powerpoint_to_front()
        try:
            ppt_app.ActiveWindow.View.GotoSlide(1)
        except Exception:
            pass

        # ── Launch slideshow preview + enable voice slide control ──
        time.sleep(0.5)
        try:
            presentation.SlideShowSettings.StartingSlide = 1
            presentation.SlideShowSettings.EndingSlide = len(slide_data_list)
            presentation.SlideShowSettings.AdvanceMode = 2  # ppSlideShowManualAdvance
            presentation.SlideShowSettings.Run()
            from core.presentation_controller import presentation_controller
            presentation_controller.enable_voice_control()
            logger.info("slideshow_preview_started", slides=len(slide_data_list))
        except Exception as ss_err:
            logger.warning("slideshow_preview_failed", error=str(ss_err))

        return (
            f"Presentation with {len(slide_data_list)} slides created and previewing in PowerPoint. "
            f"Say 'next' or 'next slide' to advance, 'previous' to go back, or 'end presentation' to stop. "
            f"Press Escape to exit the preview, then use File > Save As to save it."
        )

    except Exception as e:
        logger.error("com_ppt_automation_error", error=str(e))
        return f"COM Automation Error: {str(e)}"


async def run_in_dedicated_sta_thread_async(func, *args, **kwargs):
    """Spawns a clean, dedicated thread, initializes COM as STA, runs the function,
    and resolves the result back to the asyncio event loop.
    """
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    
    def wrapper():
        try:
            pythoncom.CoInitialize()
            res = func(*args, **kwargs)
            loop.call_soon_threadsafe(future.set_result, res)
        except Exception as e:
            loop.call_soon_threadsafe(future.set_exception, e)
        finally:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass
                
    t = threading.Thread(target=wrapper, daemon=True)
    t.start()
    return await future


def _open_presentation_in_powerpoint(output_path: str) -> bool:
    """Launch PowerPoint desktop app with the presentation file visibly on the user's screen."""
    opened = False
    exe = _find_powerpoint_exe()
    if exe and os.path.exists(exe):
        try:
            subprocess.Popen([exe, output_path])
            logger.info("launched_powerpoint_exe", exe=exe, file=output_path)
            opened = True
        except Exception as e:
            logger.warning("failed_to_launch_powerpoint_exe", error=str(e))

    if not opened:
        try:
            os.startfile(output_path)
            logger.info("os_startfile_success", file=output_path)
            opened = True
        except Exception as e:
            logger.warning("os_startfile_failed", error=str(e))
            try:
                subprocess.Popen(["cmd", "/c", "start", "", output_path], shell=True)
                opened = True
            except Exception:
                pass

    # Give PowerPoint a brief moment to create its desktop window, then bring to front
    time.sleep(1.0)
    _bring_powerpoint_to_front()

    # Enable voice control for presentation navigation ("next", "previous", "end")
    try:
        from core.presentation_controller import presentation_controller
        presentation_controller.enable_voice_control()
    except Exception:
        pass

    return opened


def _image_cache_path(keyword: str) -> str:
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    safe_name = re.sub(r'[^\w\-]', '_', keyword.lower())
    return os.path.join(base_dir, "data", "temp_images", f"{safe_name}.jpg")


def _render_and_open(slide_data_list: list[dict], topic: str, layout_key: str, images: dict[str, str],
                     direction: str, style: dict, fonts: dict) -> str:
    """Render the deck with the premium python-pptx renderer, save it, and open it in PowerPoint."""
    from core.deck_renderer import render_deck

    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    save_dir = os.path.join(base_dir, "data", "presentations")
    os.makedirs(save_dir, exist_ok=True)
    slug = re.sub(r'[^\w\-]', '_', topic.lower())[:30]
    output_path = os.path.abspath(os.path.join(save_dir, f"{slug}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pptx"))

    render_deck(
        slide_data_list,
        deck_title=slide_data_list[0].get("title") or topic,
        style=style,
        fonts=fonts,
        layout_key=layout_key,
        direction=direction,
        images=images,
        output_path=output_path,
        date_label=datetime.now().strftime("%B %Y").upper(),
    )
    logger.info("pptx_saved_successfully", path=output_path)
    _open_presentation_in_powerpoint(output_path)
    return output_path


# ═══════════════════════════════════════════════
# Public API
# ═══════════════════════════════════════════════

IMAGE_BUDGET_S = 9.0


async def generate_ppt(
    topic: str,
    slide_count: int = 6,
    font_key: str = "auto",
    layout_key: str = "auto",
    custom_instructions: str = "",
    design_key: str = "auto",
) -> str:
    """Full pipeline: plan the story, fetch images in parallel, render the deck, open in PowerPoint."""
    started = time.perf_counter()
    slide_count = max(3, min(slide_count, 35))
    direction, style, fonts = resolve_design(topic, custom_instructions, design_key, layout_key, font_key)
    logger.info("generating_presentation", topic=topic, slides=slide_count, font=font_key, layout=layout_key,
                direction=direction)

    from core.trend_learner import get_current_styles
    design_rules = await get_current_styles()

    # Phase 1 — LLM story outline
    slide_data = await generate_presentation_data(topic, slide_count, custom_instructions, design_rules)
    t_outline = time.perf_counter() - started

    # Phase 2 — images, only for slides whose layout shows one; deduped and time-boxed
    keywords = list(dict.fromkeys(s["image_keyword"] for s in slide_data if s.get("image_keyword")))
    if keywords:
        tasks = [asyncio.ensure_future(download_unsplash_image(k)) for k in keywords]
        done, pending = await asyncio.wait(tasks, timeout=IMAGE_BUDGET_S)
        for p in pending:
            p.cancel()
        logger.info("images_downloaded", total=len(keywords), finished=len(done), timed_out=len(pending))
    images = {}
    for k in keywords:
        path = _image_cache_path(k)
        if os.path.exists(path) and os.path.getsize(path) > 5000:
            images[k] = path

    # Phase 3 — render + open off the event loop (file I/O, image processing, app launch)
    try:
        output_path = await asyncio.to_thread(_render_and_open, slide_data, topic, layout_key, images,
                                              direction, style, fonts)
    except Exception as e:
        logger.error("pptx_generator_error", error=str(e))
        return f"Error creating presentation: {e}"

    elapsed = time.perf_counter() - started
    logger.info("presentation_complete", seconds=round(elapsed, 1), outline_s=round(t_outline, 1),
                slides=len(slide_data), images=len(images))
    layouts = len({s["layout"] for s in slide_data})
    from core.deck_renderer import DIRECTIONS
    return (
        f"Presentation on '{topic}' is ready in the {DIRECTIONS[direction]['label']} art direction — "
        f"{len(slide_data)} slides, {layouts} distinct layouts, "
        f"{len(images)} photos, built in {elapsed:.0f}s. It is open in PowerPoint "
        f"(Morph transitions and speaker notes included).\nSaved file: {output_path}"
    )


def get_available_fonts() -> list[dict]:
    """Return list of available font options for the frontend."""
    return [{"key": k, "title": v["title"], "body": v["body"]} for k, v in TRENDY_FONTS.items()]


def get_available_designs() -> list[dict]:
    """Art directions for the frontend."""
    from core.deck_renderer import DIRECTIONS
    return [{"key": k, "label": v["label"], "desc": v["desc"]} for k, v in DIRECTIONS.items()]


def get_available_layouts() -> list[dict]:
    """Return list of available layout style options for the frontend."""
    return [{"key": k, "label": v["label"], "accent": v["accent"], "bg": v["bg"]} for k, v in LAYOUT_STYLES.items()]


def _restyle_ppt_com(input_path: str, font_key: str, layout_key: str) -> str:
    """Restyle an existing PowerPoint presentation extensively using COM automation."""
    if not os.path.exists(input_path):
        return f"Error: File '{input_path}' not found."
    
    ppt_app = None
    try:
        logger.info("ppt_restyle_start", file=input_path)
        ppt_app = _connect_powerpoint_app()
        time.sleep(0.5)
        
        # Open existing presentation
        presentation = ppt_app.Presentations.Open(input_path, WithWindow=True)
        time.sleep(0.5)
        
        # Ensure 16:9 widescreen
        presentation.PageSetup.SlideWidth = 960
        presentation.PageSetup.SlideHeight = 540
        
        # Design system mapping
        font_pair = TRENDY_FONTS.get(font_key, TRENDY_FONTS["segoe-ui"])
        font_title = font_pair["title"]
        font_body = font_pair["body"]
        
        layout_style = LAYOUT_STYLES.get(layout_key, LAYOUT_STYLES["neon-dark"])
        bg_hex = layout_style["bg"]
        accent_hex = layout_style["accent"]
        secondary_hex = layout_style["secondary"]
        text_hex = layout_style["text"]
        grad_start_hex = layout_style["grad_start"]
        grad_end_hex = layout_style["grad_end"]
        
        def hex_to_bgr(h: str) -> int:
            h = h.lstrip("#")
            if len(h) != 6:
                return 0x000000
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            return (b << 16) | (g << 8) | r
            
        bg_color = hex_to_bgr(bg_hex)
        accent_color = hex_to_bgr(accent_hex)
        secondary_color = hex_to_bgr(secondary_hex)
        text_color = hex_to_bgr(text_hex)
        grad_start_color = hex_to_bgr(grad_start_hex)
        grad_end_color = hex_to_bgr(grad_end_hex)
        
        # Detect light vs dark theme
        def _is_light_theme(h: str) -> bool:
            h = h.lstrip("#")
            if len(h) != 6:
                return False
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255
            return luminance > 0.6
            
        is_light = _is_light_theme(bg_hex)
        if is_light:
            text_color = hex_to_bgr("#111827")
        else:
            text_color = hex_to_bgr("#f8fafc")
            
        total_slides = presentation.Slides.Count
        
        for idx in range(total_slides):
            slide = presentation.Slides.Item(idx + 1)
            
            # Apply transition: Morph
            try:
                slide.SlideShowTransition.EntryEffect = 3954  # ppEffectMorph
                slide.SlideShowTransition.Duration = 0.8
            except:
                pass
                
            # Apply background gradient
            try:
                bg_fill = slide.Background.Fill
                bg_fill.TwoColorGradient(1, 1)
                bg_fill.GradientStops[1].Color.RGB = grad_start_color
                bg_fill.GradientStops[2].Color.RGB = grad_end_color
            except:
                slide.Background.Fill.Solid()
                slide.Background.Fill.ForeColor.RGB = bg_color
                
            # Add premium decorations (Morph Circles)
            try:
                morph_pos = idx % 4
                positions = [
                    (-500, -500, 2000, 2000),
                    (550, -250, 700, 700),
                    (-200, 300, 500, 500),
                    (300, -400, 1200, 1200),
                ]
                m_left, m_top, m_width, m_height = positions[morph_pos]
                morph_bg = slide.Shapes.AddShape(9, m_left, m_top, m_width, m_height)
                morph_bg.Name = "!!MorphBgCircle"
                morph_bg.Fill.Solid()
                morph_bg.Fill.ForeColor.RGB = accent_color
                morph_bg.Fill.Transparency = 0.88
                morph_bg.Line.Visible = False
                try: morph_bg.SoftEdge.Radius = 50
                except: pass
                morph_bg.ZOrder(1)
            except:
                pass
                
            try:
                s_positions = [
                    (700, 350, 400, 400),
                    (-100, -100, 350, 350),
                    (600, 200, 300, 300),
                    (100, 400, 450, 450),
                ]
                s_left, s_top, s_width, s_height = s_positions[idx % 4]
                morph_bg2 = slide.Shapes.AddShape(9, s_left, s_top, s_width, s_height)
                morph_bg2.Name = "!!MorphBgCircle2"
                morph_bg2.Fill.Solid()
                morph_bg2.Fill.ForeColor.RGB = secondary_color
                morph_bg2.Fill.Transparency = 0.92
                morph_bg2.Line.Visible = False
                try: morph_bg2.SoftEdge.Radius = 40
                except: pass
                morph_bg2.ZOrder(1)
            except:
                pass
                
            # Restyle existing shapes on the slide
            for shape in list(slide.Shapes):
                # Ignore background shapes we just added
                if shape.Name.startswith("!!"):
                    continue
                    
                # 1. Update text fields if shape has text frame
                try:
                    if shape.HasTextFrame:
                        tf = shape.TextFrame
                        if tf.HasText:
                            tr = tf.TextRange
                            
                            # Set modern font
                            tr.Font.Name = font_body
                            
                            # Determine if title-like (large font) or regular body
                            is_title_text = False
                            if tr.Font.Size > 24 or "title" in shape.Name.lower() or shape.Type == 14: # Title placeholder
                                is_title_text = True
                                tr.Font.Name = font_title
                                tr.Font.Bold = True
                                tr.Font.Color.RGB = accent_color
                            else:
                                tr.Font.Color.RGB = text_color
                                
                            # Format bullet points if they have bullets
                            for paragraph in tr.Paragraphs():
                                p_format = paragraph.ParagraphFormat
                                # Modernize alignment and spacing
                                p_format.SpaceAfter = 8
                                if p_format.Bullet.Visible:
                                    # Replace standard round bullets with modern character
                                    p_format.Bullet.Character = ord("▸") if not is_light else ord("▪")
                                    p_format.Bullet.Font.Name = "Segoe UI"
                                    p_format.Bullet.Font.Color.RGB = accent_color
                except Exception as text_err:
                    logger.warning("restyle_shape_text_failed", shape_name=shape.Name, error=str(text_err))
                                
                # 2. Modernize native PowerPoint shapes (remove heavy 2014-style default fills and borders)
                try:
                    if shape.Type == 1: # AutoShape (Rectangle, Rounded Rectangle, Circle etc.)
                        # Remove heavy borders
                        shape.Line.Visible = -1
                        shape.Line.ForeColor.RGB = accent_color
                        shape.Line.Weight = 1.5
                        shape.Line.Transparency = 0.4
                        
                        # Apply semi-transparent glass panel style
                        shape.Fill.Solid()
                        shape.Fill.ForeColor.RGB = hex_to_bgr("#1e293b") if not is_light else hex_to_bgr("#f8fafc")
                        shape.Fill.Transparency = 0.15
                        
                        # Add subtle drop shadow
                        try:
                            shape.Shadow.Type = 21
                            shape.Shadow.Visible = -1
                            shape.Shadow.Blur = 15
                            shape.Shadow.OffsetY = 4
                            shape.Shadow.ForeColor.RGB = hex_to_bgr("#000000")
                            shape.Shadow.Transparency = 0.6
                        except:
                            pass
                except Exception as shape_err:
                    logger.warning("restyle_shape_graphics_failed", shape_name=shape.Name, error=str(shape_err))
                        
        # Save as new restyled file in the same directory
        dir_name = os.path.dirname(input_path)
        base_name = os.path.basename(input_path)
        name_no_ext, ext = os.path.splitext(base_name)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        output_path = os.path.join(dir_name, f"{name_no_ext}_restyled_{timestamp}{ext}")
        output_path = os.path.abspath(output_path)
        
        presentation.SaveAs(output_path)
        
        # Start slideshow preview
        try:
            presentation.SlideShowSettings.StartingSlide = 1
            presentation.SlideShowSettings.EndingSlide = total_slides
            presentation.SlideShowSettings.AdvanceMode = 2
            presentation.SlideShowSettings.Run()
            from core.presentation_controller import presentation_controller
            presentation_controller.enable_voice_control()
        except Exception as ss_err:
            logger.warning("slideshow_preview_failed", error=str(ss_err))
            
        return f"Successfully restyled presentation! Saved to:\n{output_path}\nOpening preview..."
        
    except Exception as e:
        logger.error("com_ppt_restyler_error", error=str(e))
        return f"COM Restyler Error: {str(e)}"


async def restyle_ppt(
    file_path: str,
    font_key: str = "segoe-ui",
    layout_key: str = "neon-dark"
) -> str:
    """STA COM thread runner for the PowerPoint restyler."""
    logger.info("restyling_presentation", file=file_path, font=font_key, layout=layout_key)
    result = await run_in_dedicated_sta_thread_async(_restyle_ppt_com, file_path, font_key, layout_key)
    return result

