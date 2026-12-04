#!/usr/bin/env python3
"""
GitHub Profile README Animated SVG Card Generator for Pradeepdhass R.
Generates all profile cards into profile/cards/ with:
- Zero JavaScript (GitHub image sandbox safe: CSS keyframes + SMIL only)
- Per-card font subsetting (Bricolage Grotesque 500/700/800 & Fragment Mono 400) as base64 WOFF
- Exact text width measurements from font hmtx tables
- Simple-Icons path data from profile/icons.json
- prefers-reduced-motion support and STATIC=1 final-frame mode
- Live GitHub GraphQL API + achievements scraping + avatar sampling with clearly labelled sample fallback
"""

from __future__ import annotations

import base64
import datetime as dt
import html
import io
import json
import math
import os
import random
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageOps

# ---------------------------------------------------------------------------
# Paths & Palette
# ---------------------------------------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent
PROFILE_DIR = Path(__file__).resolve().parent
FONTS_DIR = PROFILE_DIR / "fonts"
CARDS_DIR = PROFILE_DIR / "cards"
ICONS_PATH = PROFILE_DIR / "icons.json"
FALLBACK_AVATAR_PATH = PROFILE_DIR / "avatar.jpg"

USERNAME = "Pradeepdhass"
DISPLAY_NAME = "Pradeepdhass R"

BG = "#0F1012"
SURFACE = "#16181C"
BORDER = "#26292E"
TEXT = "#F3EEE6"
MUTED = "#A29C94"

TANGERINE = "#FF8A3D"
BUTTER = "#FFD45C"
SAGE = "#8FD694"
BLUSH = "#FF9EB1"

HEAT_SCALE = ["#1C1E22", "#2E4429", "#4C7A38", "#8FD694", "#FFD45C", "#FF8A3D"]

FONT_FILES: dict[tuple[str, int], Path] = {
    ("Bricolage Grotesque", 500): FONTS_DIR / "bricolage-grotesque-500.woff",
    ("Bricolage Grotesque", 700): FONTS_DIR / "bricolage-grotesque-700.woff",
    ("Bricolage Grotesque", 800): FONTS_DIR / "bricolage-grotesque-800.woff",
    ("Fragment Mono", 400): FONTS_DIR / "fragment-mono-400.woff",
}


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------
def xml_esc(s: Any) -> str:
    return html.escape(str(s), quote=True)


def fmt_num(n: int | float) -> str:
    n_int = int(round(n))
    if n_int >= 1_000_000:
        return f"{n_int / 1_000_000:.1f}M"
    if n_int >= 10_000:
        return f"{n_int / 1_000:.1f}k"
    return f"{n_int:,}"


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, r)):02X}{max(0, min(255, g)):02X}{max(0, min(255, b)):02X}"


def lerp_color(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    r1, g1, b1 = hex_to_rgb(c1)
    r2, g2, b2 = hex_to_rgb(c2)
    return rgb_to_hex(
        round(r1 + (r2 - r1) * t),
        round(g1 + (g2 - g1) * t),
        round(b1 + (b2 - b1) * t),
    )


def darken_if_light(hex_col: str, max_lum: float = 0.50) -> str:
    """Darken very light brand colours so they stay legible on glossy cream 3D balls."""
    r, g, b = hex_to_rgb(hex_col)
    lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    if lum <= max_lum:
        return hex_col
    factor = max_lum / max(lum, 1e-6)
    # Preserve saturation slightly better by scaling toward dark warm charcoal
    return rgb_to_hex(round(r * factor * 0.92), round(g * factor * 0.92), round(b * factor * 0.92))


def contrib_color(count: int, max_count: int) -> str:
    if count <= 0:
        return HEAT_SCALE[0]
    ratio = count / max(1, max_count)
    if ratio <= 0.18:
        return HEAT_SCALE[1]
    if ratio <= 0.38:
        return HEAT_SCALE[2]
    if ratio <= 0.62:
        return HEAT_SCALE[3]
    if ratio <= 0.84:
        return HEAT_SCALE[4]
    return HEAT_SCALE[5]


def load_icons() -> dict[str, dict[str, str]]:
    with open(ICONS_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Font Engine: hmtx measurement & per-card fontTools WOFF subsetting
# ---------------------------------------------------------------------------
class FontEngine:
    def __init__(self) -> None:
        self._meta: dict[tuple[str, int], dict[str, Any]] = {}
        self._subset_cache: dict[tuple[str, int, str], str] = {}
        for key, path in FONT_FILES.items():
            tt = TTFont(str(path))
            upem = tt["head"].unitsPerEm
            cmap = tt.getBestCmap() or {}
            hmtx = tt["hmtx"].metrics
            space_gid = cmap.get(32)
            space_w = hmtx[space_gid][0] if space_gid and space_gid in hmtx else upem // 3
            self._meta[key] = {
                "path": path,
                "upem": upem,
                "cmap": cmap,
                "hmtx": hmtx,
                "space_w": space_w,
            }
            tt.close()

    def measure(
        self,
        text: str,
        family: str = "Bricolage Grotesque",
        weight: int = 500,
        size_px: float = 16.0,
        letter_spacing: float = 0.0,
    ) -> float:
        meta = self._meta[(family, weight)]
        cmap = meta["cmap"]
        hmtx = meta["hmtx"]
        space_w = meta["space_w"]
        total_units = 0
        for ch in text:
            gid = cmap.get(ord(ch))
            if gid and gid in hmtx:
                total_units += hmtx[gid][0]
            else:
                total_units += space_w
        width = (total_units / meta["upem"]) * size_px
        if len(text) > 1 and letter_spacing != 0.0:
            width += letter_spacing * (len(text) - 1)
        return width

    def mono_char_width(self, size_px: float, letter_spacing: float = 0.0) -> float:
        return self.measure("M", "Fragment Mono", 400, size_px, 0.0) + letter_spacing

    def truncate(
        self,
        text: str,
        family: str,
        weight: int,
        size_px: float,
        max_width: float,
        letter_spacing: float = 0.0,
    ) -> str:
        if self.measure(text, family, weight, size_px, letter_spacing) <= max_width:
            return text
        ell = "..."
        cur = text
        while cur and self.measure(cur + ell, family, weight, size_px, letter_spacing) > max_width:
            cur = cur[:-1]
        return (cur.rstrip() + ell) if cur else ell

    def wrap_lines(
        self,
        text: str,
        family: str,
        weight: int,
        size_px: float,
        max_width: float,
        max_lines: int = 2,
    ) -> list[str]:
        words = text.split()
        lines: list[str] = []
        current = ""
        for idx, word in enumerate(words):
            cand = f"{current} {word}".strip() if current else word
            if self.measure(cand, family, weight, size_px) <= max_width:
                current = cand
            else:
                if current:
                    lines.append(current)
                    current = word
                else:
                    lines.append(self.truncate(word, family, weight, size_px, max_width))
                    current = ""
                if len(lines) == max_lines:
                    rem = " ".join([current] + words[idx + 1 :]).strip()
                    if rem:
                        lines[-1] = self.truncate(lines[-1] + " " + rem, family, weight, size_px, max_width)
                    return lines
        if current and len(lines) < max_lines:
            lines.append(current)
        return lines

    def subset_woff_b64(self, family: str, weight: int, chars: set[str]) -> str:
        text_key = "".join(sorted(chars | {" "}))
        cache_key = (family, weight, text_key)
        if cache_key in self._subset_cache:
            return self._subset_cache[cache_key]

        path = self._meta[(family, weight)]["path"]
        font = TTFont(str(path))
        opts = ft_subset.Options()
        opts.flavor = "woff"
        opts.layout_features = ["*"]
        opts.name_IDs = ["*"]
        opts.notdef_outline = True
        opts.desubroutinize = False

        subsetter = ft_subset.Subsetter(opts)
        subsetter.populate(text=text_key)
        subsetter.subset(font)

        buf = io.BytesIO()
        font.save(buf)
        font.close()
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        self._subset_cache[cache_key] = b64
        return b64


# ---------------------------------------------------------------------------
# SVG Document Builder
# ---------------------------------------------------------------------------
class SvgCard:
    def __init__(
        self,
        fonts: FontEngine,
        width: int,
        height: int,
        title: str,
        static: bool = False,
        bg: str = BG,
        border: str = BORDER,
        radius: int = 18,
    ) -> None:
        self.fonts = fonts
        self.width = width
        self.height = height
        self.title = title
        self.static = static
        self.bg = bg
        self.border = border
        self.radius = radius
        self._used_chars: dict[tuple[str, int], set[str]] = {}
        self._defs: list[str] = []
        self._css: list[str] = []
        self._body: list[str] = []

    def register_text(self, text: str, family: str, weight: int) -> None:
        if not text:
            return
        s = self._used_chars.setdefault((family, weight), set())
        s.update(text)

    def add_def(self, snippet: str) -> None:
        self._defs.append(snippet)

    def add_css(self, css_block: str) -> None:
        if not self.static:
            self._css.append(css_block)

    def add(self, snippet: str) -> None:
        self._body.append(snippet)

    def text(
        self,
        x: float,
        y: float,
        content: str,
        family: str = "Bricolage Grotesque",
        weight: int = 500,
        size: float = 14.0,
        fill: str = TEXT,
        anchor: str = "start",
        letter_spacing: float = 0.0,
        opacity: float | None = None,
        cls: str = "",
        extra: str = "",
    ) -> str:
        self.register_text(content, family, weight)
        attrs = [
            f'x="{x:.2f}"',
            f'y="{y:.2f}"',
            f'font-family="\'{family}\', sans-serif"' if family != "Fragment Mono" else f'font-family="\'{family}\', monospace"',
            f'font-weight="{weight}"',
            f'font-size="{size:g}"',
            f'fill="{fill}"',
        ]
        if anchor != "start":
            attrs.append(f'text-anchor="{anchor}"')
        if letter_spacing:
            attrs.append(f'letter-spacing="{letter_spacing:g}"')
        if opacity is not None:
            attrs.append(f'opacity="{opacity:g}"')
        if cls:
            attrs.append(f'class="{cls}"')
        if extra:
            attrs.append(extra)
        return f'<text {" ".join(attrs)}>{xml_esc(content)}</text>'

    def draw_text(self, *args: Any, **kwargs: Any) -> None:
        self.add(self.text(*args, **kwargs))

    def sample_pill(self, x_right: float, y: float, label: str = "SAMPLE DATA") -> None:
        w = self.fonts.measure(label, "Fragment Mono", 400, 10.5, 0.7) + 20
        x = x_right - w
        self.add(
            f'<g>'
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="22" rx="11" '
            f'fill="#221912" stroke="{TANGERINE}" stroke-width="1" stroke-opacity="0.65"/>'
            + self.text(x + w / 2, y + 14.5, label, "Fragment Mono", 400, 10.5, TANGERINE, "middle", 0.7)
            + "</g>"
        )

    def render(self) -> str:
        font_faces = []
        for (family, weight), chars in sorted(self._used_chars.items()):
            b64 = self.fonts.subset_woff_b64(family, weight, chars)
            font_faces.append(
                f"@font-face {{\n"
                f"  font-family: '{family}';\n"
                f"  font-weight: {weight};\n"
                f"  font-style: normal;\n"
                f"  src: url(data:font/woff;base64,{b64}) format('woff');\n"
                f"}}"
            )

        reduced_css = (
            "@media (prefers-reduced-motion: reduce) {\n"
            "  *, *::before, *::after {\n"
            "    animation: none !important;\n"
            "    transition: none !important;\n"
            "  }\n"
            "  .anim-only { display: none !important; }\n"
            "  .rm-show { opacity: 1 !important; transform: none !important; }\n"
            "}"
        )

        all_css = "\n".join(font_faces + self._css + [reduced_css])
        # Ensure CSS never breaks XML CDATA / text
        all_css = all_css.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        defs_block = "<defs>\n" + "\n".join(self._defs) + "\n</defs>" if self._defs else ""
        frame_bg = (
            f'<rect x="0.75" y="0.75" width="{self.width - 1.5}" height="{self.height - 1.5}" '
            f'rx="{self.radius}" fill="{self.bg}" stroke="{self.border}" stroke-width="1.5"/>'
        )

        svg = (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'viewBox="0 0 {self.width} {self.height}" width="{self.width}" height="{self.height}" '
            f'role="img" aria-label="{xml_esc(self.title)}">\n'
            f'<title>{xml_esc(self.title)}</title>\n'
            f'<style>\n{all_css}\n</style>\n'
            f'{defs_block}\n'
            f'{frame_bg}\n'
            + "\n".join(self._body)
            + "\n</svg>\n"
        )
        # Validate XML strictly before returning
        ET.fromstring(svg)
        return svg


# ---------------------------------------------------------------------------
# GitHub Data Fetching & Sample Fallback
# ---------------------------------------------------------------------------
def http_get_text(url: str, headers: dict[str, str] | None = None, timeout: int = 12) -> str:
    hdrs = {"User-Agent": "Pradeepdhass-Profile-Generator/1.0"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def http_get_bytes(url: str, timeout: int = 12) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Pradeepdhass-Profile-Generator/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def generate_fallback_avatar() -> Image.Image:
    img = Image.new("RGB", (320, 320), (15, 16, 18))
    draw = ImageDraw.Draw(img)
    for y in range(320):
        t = y / 319.0
        r = int(35 + 185 * (1 - t) * 0.6)
        g = int(28 + 110 * (1 - t) * 0.5)
        b = int(30 + 60 * t)
        draw.line([(0, y), (320, y)], fill=(r, g, b))
    draw.ellipse((86, 54, 234, 202), fill=(255, 138, 61))
    draw.ellipse((44, 198, 276, 360), fill=(255, 212, 92))
    return img


def load_avatar_image(avatar_url: str) -> tuple[Image.Image, bool]:
    urls = [avatar_url, f"https://avatars.githubusercontent.com/{USERNAME}?s=400"]
    for url in urls:
        if not url:
            continue
        try:
            raw = http_get_bytes(url, timeout=10)
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            return img, False
        except Exception:
            pass
    if FALLBACK_AVATAR_PATH.exists():
        try:
            return Image.open(FALLBACK_AVATAR_PATH).convert("RGB"), False
        except Exception:
            pass
    return generate_fallback_avatar(), True


def build_sample_calendar(end_date: dt.date) -> list[list[dict[str, Any]]]:
    """Deterministic 53x7 realistic contribution calendar ending at end_date."""
    rng = random.Random(20261204)
    # Align start to Sunday 52 weeks back
    days_since_sun = (end_date.weekday() + 1) % 7
    last_sun = end_date - dt.timedelta(days=days_since_sun)
    start_sun = last_sun - dt.timedelta(weeks=52)

    weeks: list[list[dict[str, Any]]] = []
    for w in range(53):
        col = []
        # Create natural coding sprints & exam dips
        sprint_boost = 1.0 + 0.85 * max(0.0, math.sin(w * 0.37)) + (0.6 if w > 38 else 0.0)
        for d in range(7):
            cur_date = start_sun + dt.timedelta(days=w * 7 + d)
            if cur_date > end_date:
                col.append({"date": cur_date.isoformat(), "count": 0, "future": True})
                continue
            active_prob = 0.72 if d in (1, 2, 3, 4, 5) else 0.45
            if rng.random() > active_prob:
                cnt = 0
            else:
                base = rng.choices([1, 2, 3, 5, 8, 12, 16], weights=[25, 24, 20, 14, 9, 5, 3])[0]
                cnt = max(1, int(round(base * sprint_boost * rng.uniform(0.65, 1.25))))
            col.append({"date": cur_date.isoformat(), "count": cnt, "future": False})
        weeks.append(col)
    return weeks


def scrape_achievements(username: str) -> tuple[list[dict[str, str]], bool]:
    """Scrape achievements & tiers from github.com/<user>?tab=achievements."""
    url = f"https://github.com/{username}?tab=achievements"
    try:
        page = http_get_text(url, timeout=12)
        # Look for achievement cards/images + optional tier labels
        # GitHub renders duplicate blocks for desktop/mobile; deduplicate by name keeping highest tier
        found: dict[str, str] = {}
        # Pattern captures each achievement anchor/container snippet
        blocks = re.findall(
            r'alt="Achievement:\s*([^"]+)"[^>]*>(?:\s*<span[^>]*achievement-tier-label[^>]*>\s*([^<\s]+)\s*</span>)?',
            page,
            re.S,
        )
        for name, tier in blocks:
            clean_name = html.unescape(name.strip())
            clean_tier = tier.strip() if tier else "x1"
            if clean_name not in found or (clean_tier > found[clean_name]):
                found[clean_name] = clean_tier
        if found:
            return [{"name": k, "tier": v} for k, v in found.items()], False
    except Exception:
        pass

    # Fallback clearly labelled sample achievements
    return [
        {"name": "Pull Shark", "tier": "x2"},
        {"name": "Pair Extraordinaire", "tier": "x2"},
        {"name": "Quickdraw", "tier": "x1"},
        {"name": "YOLO", "tier": "x1"},
        {"name": "Galaxy Brain", "tier": "x2"},
        {"name": "Starstruck", "tier": "x1"},
    ], True


def compute_streaks(weeks: list[list[dict[str, Any]]]) -> dict[str, Any]:
    flat = [day for col in weeks for day in col if not day.get("future")]
    flat.sort(key=lambda d: d["date"])
    total = sum(d["count"] for d in flat)
    if not flat:
        return {
            "total": 0,
            "current": 0,
            "current_start": "",
            "current_end": "",
            "longest": 0,
            "longest_start": "",
            "longest_end": "",
            "start_date": "",
            "end_date": "",
        }

    # Longest streak
    longest = 0
    l_start = l_end = flat[0]["date"]
    cur = 0
    c_start = flat[0]["date"]
    for d in flat:
        if d["count"] > 0:
            if cur == 0:
                c_start = d["date"]
            cur += 1
            if cur >= longest:
                longest = cur
                l_start = c_start
                l_end = d["date"]
        else:
            cur = 0

    # Current streak (allowing today == 0 if yesterday > 0)
    idx = len(flat) - 1
    if flat[idx]["count"] == 0 and idx > 0 and flat[idx - 1]["count"] > 0:
        idx -= 1
    cur_streak = 0
    cur_end = flat[idx]["date"]
    cur_start = flat[idx]["date"]
    while idx >= 0 and flat[idx]["count"] > 0:
        cur_streak += 1
        cur_start = flat[idx]["date"]
        idx -= 1

    return {
        "total": total,
        "current": cur_streak,
        "current_start": cur_start,
        "current_end": cur_end,
        "longest": longest,
        "longest_start": l_start,
        "longest_end": l_end,
        "start_date": flat[0]["date"],
        "end_date": flat[-1]["date"],
    }


def fetch_github_data(username: str) -> dict[str, Any]:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    today = dt.date.today()

    # Default / sample baseline
    sample_weeks = build_sample_calendar(today)
    data: dict[str, Any] = {
        "username": username,
        "name": DISPLAY_NAME,
        "bio": "FullStack Developer | M.Sc Software Systems @ KEC",
        "location": "Erode, Tamil Nadu, India",
        "college": "Kongu Engineering College · M.Sc Software Systems",
        "learning": "Scalable full-stack systems, TypeScript & cloud-native APIs",
        "avatar_url": f"https://avatars.githubusercontent.com/{username}?s=400",
        "followers": 14,
        "repos": 24,
        "stars": 42,
        "commits": 684,
        "prs": 48,
        "issues": 27,
        "contributed_to": 9,
        "years": 3.0,
        "created_at": "2023-12-26T03:44:44Z",
        "weeks": sample_weeks,
        "languages": [
            {"name": "JavaScript", "bytes": 468000, "pct": 44.2},
            {"name": "TypeScript", "bytes": 245000, "pct": 23.1},
            {"name": "Python", "bytes": 142000, "pct": 13.4},
            {"name": "C++", "bytes": 96000, "pct": 9.1},
            {"name": "HTML", "bytes": 64000, "pct": 6.0},
            {"name": "CSS", "bytes": 44000, "pct": 4.2},
        ],
        "projects": [
            {
                "name": "mysharenotes",
                "desc": "Collaborative academic notes & study resource sharing platform built for students with instant search and categorization.",
                "lang": "JavaScript",
                "tech": ["react", "nodedotjs", "mongodb", "express"],
                "url": f"https://github.com/{username}/mysharenotes",
            },
            {
                "name": "mentor-connect-mern-app",
                "desc": "Full-stack MERN mentorship platform enabling mentor discovery, session scheduling, and real-time guidance workflows.",
                "lang": "JavaScript",
                "tech": ["mongodb", "express", "react", "nodedotjs"],
                "url": f"https://github.com/{username}/mentor-connect-mern-app",
            },
            {
                "name": "biocutelifecareattendance",
                "desc": "Automated workforce attendance, shift tracking, and daily reporting portal engineered for BioCute Life Care.",
                "lang": "JavaScript",
                "tech": ["react", "tailwindcss", "nodedotjs", "mysql"],
                "url": f"https://github.com/{username}/biocutelifecareattendance",
            },
            {
                "name": "TeamProject_IT-Company",
                "desc": "Enterprise IT project management & team workflow portal with role-based modules and clean REST API integration.",
                "lang": "JavaScript",
                "tech": ["javascript", "html5", "css", "git"],
                "url": f"https://github.com/{username}/TeamProject_IT-Company",
            },
        ],
        "is_sample_stats": True,
        "is_sample_calendar": True,
        "is_sample_langs": True,
        "is_sample_repos": True,
    }

    if token:
        gql_query = """
        query($login: String!) {
          user(login: $login) {
            name
            login
            bio
            location
            avatarUrl
            createdAt
            followers { totalCount }
            pullRequests { totalCount }
            issues { totalCount }
            repositoriesContributedTo(first: 1, contributionTypes: [COMMIT, PULL_REQUEST, ISSUE, REPOSITORY]) {
              totalCount
            }
            repositories(first: 100, ownerAffiliations: OWNER, isFork: false, orderBy: {field: STARGAZERS, direction: DESC}) {
              totalCount
              nodes {
                name
                description
                url
                stargazerCount
                primaryLanguage { name }
                languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                  edges {
                    size
                    node { name }
                  }
                }
              }
            }
            pinnedItems(first: 4, types: REPOSITORY) {
              nodes {
                ... on Repository {
                  name
                  description
                  url
                  primaryLanguage { name }
                  repositoryTopics(first: 4) { nodes { topic { name } } }
                }
              }
            }
            contributionsCollection {
              totalCommitContributions
              totalPullRequestContributions
              totalIssueContributions
              restrictedContributionsCount
              contributionCalendar {
                totalContributions
                weeks {
                  contributionDays {
                    contributionCount
                    date
                    weekday
                  }
                }
              }
            }
          }
        }
        """
        try:
            payload = json.dumps({"query": gql_query, "variables": {"login": username}}).encode("utf-8")
            req = urllib.request.Request(
                "https://api.github.com/graphql",
                data=payload,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                    "User-Agent": "Pradeepdhass-Profile-Generator/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                res = json.loads(resp.read().decode("utf-8"))
            u = (res.get("data") or {}).get("user")
            if u:
                data["avatar_url"] = u.get("avatarUrl") or data["avatar_url"]
                data["followers"] = (u.get("followers") or {}).get("totalCount", 0)
                created = u.get("createdAt") or data["created_at"]
                data["created_at"] = created
                created_dt = dt.date.fromisoformat(created[:10])
                data["years"] = max(0.1, round((today - created_dt).days / 365.25, 1))

                repo_conn = u.get("repositories") or {}
                data["repos"] = repo_conn.get("totalCount", 0)
                repo_nodes = repo_conn.get("nodes") or []
                data["stars"] = sum(r.get("stargazerCount", 0) for r in repo_nodes)

                lang_totals: dict[str, int] = {}
                for r in repo_nodes:
                    for edge in ((r.get("languages") or {}).get("edges") or []):
                        lname = ((edge.get("node") or {}).get("name")) or "Other"
                        lang_totals[lname] = lang_totals.get(lname, 0) + int(edge.get("size", 0))
                if lang_totals:
                    sorted_langs = sorted(lang_totals.items(), key=lambda kv: kv[1], reverse=True)
                    top_langs = sorted_langs[:5]
                    other_bytes = sum(b for _, b in sorted_langs[5:])
                    if other_bytes > 0:
                        top_langs.append(("Other", other_bytes))
                    total_bytes = max(1, sum(b for _, b in top_langs))
                    data["languages"] = [
                        {"name": n, "bytes": b, "pct": round(100.0 * b / total_bytes, 1)}
                        for n, b in top_langs
                    ]
                    data["is_sample_langs"] = False

                cc = u.get("contributionsCollection") or {}
                data["commits"] = cc.get("totalCommitContributions", 0) + cc.get("restrictedContributionsCount", 0)
                data["prs"] = max(
                    (u.get("pullRequests") or {}).get("totalCount", 0),
                    cc.get("totalPullRequestContributions", 0),
                )
                data["issues"] = max(
                    (u.get("issues") or {}).get("totalCount", 0),
                    cc.get("totalIssueContributions", 0),
                )
                data["contributed_to"] = (u.get("repositoriesContributedTo") or {}).get("totalCount", 0)
                data["is_sample_stats"] = False

                cal_weeks = ((cc.get("contributionCalendar") or {}).get("weeks")) or []
                if cal_weeks:
                    norm_weeks = []
                    for w in cal_weeks[-53:]:
                        col = []
                        by_wd = {d["weekday"]: d for d in w.get("contributionDays", [])}
                        for wd in range(7):
                            if wd in by_wd:
                                d = by_wd[wd]
                                col.append({"date": d["date"], "count": int(d["contributionCount"]), "future": False})
                            else:
                                col.append({"date": today.isoformat(), "count": 0, "future": True})
                        norm_weeks.append(col)
                    while len(norm_weeks) < 53:
                        norm_weeks.insert(0, [{"date": today.isoformat(), "count": 0, "future": True} for _ in range(7)])
                    data["weeks"] = norm_weeks
                    data["is_sample_calendar"] = False

                pinned = ((u.get("pinnedItems") or {}).get("nodes")) or []
                if len(pinned) >= 4:
                    lang_icon_map = {
                        "JavaScript": ["javascript", "nodedotjs", "react"],
                        "TypeScript": ["typescript", "react", "nodedotjs"],
                        "Python": ["python", "fastapi", "git"],
                        "C++": ["cplusplus", "git", "linux"],
                        "HTML": ["html5", "css", "javascript"],
                    }
                    proj_list = []
                    for p in pinned[:4]:
                        plang = ((p.get("primaryLanguage") or {}).get("name")) or "JavaScript"
                        proj_list.append({
                            "name": p["name"],
                            "desc": p.get("description") or "Full-stack software repository built with modern web technologies.",
                            "lang": plang,
                            "tech": lang_icon_map.get(plang, ["javascript", "git", "github"]),
                            "url": p.get("url") or f"https://github.com/{username}/{p['name']}",
                        })
                    data["projects"] = proj_list
                    data["is_sample_repos"] = False
        except Exception as e:
            print(f"[warn] GraphQL fetch failed, using fallback where needed: {e}", file=sys.stderr)
    else:
        # Enrich with public REST data where available, keeping clearly labelled sample stats for GraphQL-only fields
        try:
            u_rest = json.loads(http_get_text(f"https://api.github.com/users/{username}", timeout=8))
            data["repos"] = int(u_rest.get("public_repos", data["repos"]))
            created = u_rest.get("created_at") or data["created_at"]
            created_dt = dt.date.fromisoformat(created[:10])
            data["years"] = max(0.1, round((today - created_dt).days / 365.25, 1))
            if u_rest.get("avatar_url"):
                data["avatar_url"] = u_rest["avatar_url"]
        except Exception:
            pass

    data["streaks"] = compute_streaks(data["weeks"])
    achievements, ach_sample = scrape_achievements(username)
    data["achievements"] = achievements
    data["is_sample_achievements"] = ach_sample

    avatar_img, avatar_sample = load_avatar_image(data["avatar_url"])
    data["avatar_img"] = avatar_img
    data["is_sample_avatar"] = avatar_sample
    return data


# ---------------------------------------------------------------------------
# Shared Icon & Graphic Helpers
# ---------------------------------------------------------------------------
def icon_path_el(
    icons: dict[str, dict[str, str]],
    slug: str,
    x: float,
    y: float,
    size: float,
    fill: str | None = None,
    opacity: float | None = None,
    darken_light: bool = False,
) -> str:
    info = icons[slug]
    color = fill if fill else info["hex"]
    if darken_light and fill is None:
        color = darken_if_light(color, 0.46)
    scale = size / 24.0
    op_attr = f' opacity="{opacity:g}"' if opacity is not None else ""
    return (
        f'<g transform="translate({x:.2f},{y:.2f}) scale({scale:.5f})">'
        f'<path d="{info["path"]}" fill="{color}"{op_attr}/>'
        f"</g>"
    )


def card_header_bar(
    card: SvgCard,
    title: str,
    subtitle: str,
    accent: str = TANGERINE,
    is_sample: bool = False,
    sample_label: str = "SAMPLE DATA",
) -> None:
    card.add(f'<rect x="28" y="28" width="5" height="22" rx="2.5" fill="{accent}"/>')
    card.draw_text(42, 46, title, "Bricolage Grotesque", 800, 21, TEXT, letter_spacing=0.4)
    tw = card.fonts.measure(title, "Bricolage Grotesque", 800, 21, 0.4)
    card.draw_text(42 + tw + 14, 45, subtitle, "Fragment Mono", 400, 12.5, MUTED)
    if is_sample:
        card.sample_pill(card.width - 28, 28, sample_label)


# ---------------------------------------------------------------------------
# Card 1: Header (1280 x 430)
# ---------------------------------------------------------------------------
def build_header_card(fonts: FontEngine, icons: dict[str, dict[str, str]], data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 430, f"{DISPLAY_NAME} — GitHub Profile Header", static=static)
    cx, cy = 232.0, 215.0
    avatar_r = 90.0

    # Ambient dot pattern on background
    card.add_def(
        '<pattern id="hdr-dots" width="24" height="24" patternUnits="userSpaceOnUse">'
        '<circle cx="2" cy="2" r="1" fill="#F3EEE6" opacity="0.045"/>'
        "</pattern>"
    )
    card.add_def(
        f'<linearGradient id="spin-ring" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{TANGERINE}"/>'
        f'<stop offset="38%" stop-color="{BUTTER}"/>'
        f'<stop offset="72%" stop-color="{SAGE}"/>'
        f'<stop offset="100%" stop-color="{TANGERINE}"/>'
        f"</linearGradient>"
    )
    card.add_def(
        '<linearGradient id="scan-grad" x1="0%" y1="0%" x2="100%" y2="0%">'
        '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0"/>'
        '<stop offset="45%" stop-color="#FFD45C" stop-opacity="0.25"/>'
        '<stop offset="52%" stop-color="#FFFFFF" stop-opacity="0.72"/>'
        '<stop offset="59%" stop-color="#FF8A3D" stop-opacity="0.25"/>'
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>'
        "</linearGradient>"
    )
    card.add_def(f'<clipPath id="av-clip"><circle cx="{cx}" cy="{cy}" r="{avatar_r}"/></clipPath>')
    card.add_def(f'<clipPath id="halo-clip"><circle cx="{cx}" cy="{cy}" r="{avatar_r + 2}"/></clipPath>')
    card.add(f'<rect x="1" y="1" width="1278" height="428" rx="18" fill="url(#hdr-dots)"/>')

    # Soft ambient warm glow behind avatar (strictly warm, no purple/cyan)
    card.add_def(
        '<radialGradient id="av-glow" cx="50%" cy="50%" r="50%">'
        f'<stop offset="0%" stop-color="{TANGERINE}" stop-opacity="0.20"/>'
        f'<stop offset="55%" stop-color="{BUTTER}" stop-opacity="0.06"/>'
        '<stop offset="100%" stop-color="#0F1012" stop-opacity="0"/>'
        "</radialGradient>"
    )
    card.add(f'<circle cx="{cx}" cy="{cy}" r="195" fill="url(#av-glow)"/>')

    # 1) Halo of 52 radial bars showing weekly contributions in heat colours
    weeks = data["weeks"][-52:]
    week_totals = [sum(d["count"] for d in w) for w in weeks]
    max_wt = max(1, max(week_totals))
    halo_parts = ['<g class="halo-bars">']
    for i, wt in enumerate(week_totals):
        ang = (i / 52.0) * 2.0 * math.pi - math.pi / 2.0
        col = contrib_color(wt, max_wt)
        bar_len = 8.0 + (wt / max_wt) * 26.0
        r1 = 148.0
        r2 = r1 + bar_len
        x1 = cx + r1 * math.cos(ang)
        y1 = cy + r1 * math.sin(ang)
        x2 = cx + r2 * math.cos(ang)
        y2 = cy + r2 * math.sin(ang)
        delay = (i * 0.06) % 3.0
        cls = f' class="hbar" style="animation-delay:{delay:.2f}s"' if not static else ""
        halo_parts.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{col}" stroke-width="3.6" stroke-linecap="round"{cls}/>'
        )
    halo_parts.append("</g>")
    card.add("\n".join(halo_parts))

    # 2) Dashed orbit circle with 8 tech logos
    orbit_r = 128.0
    card.add(
        f'<circle cx="{cx}" cy="{cy}" r="{orbit_r}" fill="none" stroke="#2D3138" '
        f'stroke-width="1.3" stroke-dasharray="4 6"/>'
    )
    orbit_slugs = ["react", "nodedotjs", "typescript", "mongodb", "postgresql", "docker", "nextdotjs", "tailwindcss"]
    orbit_tints = [TANGERINE, SAGE, BUTTER, SAGE, TANGERINE, BUTTER, TEXT, BLUSH]
    orbit_items = []
    for idx, slug in enumerate(orbit_slugs):
        ang = (idx / 8.0) * 2.0 * math.pi - math.pi / 4.0
        ox = cx + orbit_r * math.cos(ang)
        oy = cy + orbit_r * math.sin(ang)
        tint = orbit_tints[idx]
        inner = (
            f'<circle cx="0" cy="0" r="14" fill="#16181C" stroke="#2B2F37" stroke-width="1.2"/>'
            + icon_path_el(icons, slug, -8, -8, 16, fill=tint)
        )
        if not static:
            orbit_items.append(
                f'<g transform="translate({ox:.1f},{oy:.1f})">'
                f'<g class="orbit-counter">{inner}</g></g>'
            )
        else:
            orbit_items.append(f'<g transform="translate({ox:.1f},{oy:.1f})">{inner}</g>')

    if not static:
        card.add(f'<g class="orbit-ring">{"".join(orbit_items)}</g>')
    else:
        card.add("".join(orbit_items))

    # 3) Spinning gradient ring around avatar
    ring_r = 101.0
    ring_el = (
        f'<circle cx="{cx}" cy="{cy}" r="{ring_r}" fill="none" stroke="url(#spin-ring)" '
        f'stroke-width="5.5" stroke-dasharray="220 26 90 24"/>'
    )
    if not static:
        card.add(f'<g class="spin-ring-g">{ring_el}</g>')
    else:
        card.add(ring_el)

    # 4) Circular avatar: ~450 sampled tiles assembling + cross-fading to real photo + scan sweep (14s loop)
    av_small = ImageOps.fit(data["avatar_img"], (24, 24), method=Image.Resampling.LANCZOS)
    av_full = ImageOps.fit(data["avatar_img"], (240, 240), method=Image.Resampling.LANCZOS)
    av_buf = io.BytesIO()
    av_full.save(av_buf, format="JPEG", quality=86)
    av_b64 = base64.b64encode(av_buf.getvalue()).decode("ascii")

    if not static:
        rng = random.Random(450)
        tile_step = (avatar_r * 2.0) / 24.0
        x_start = cx - avatar_r
        y_start = cy - avatar_r
        tiles_svg = ['<g class="tiles-layer" clip-path="url(#av-clip)">']
        tile_count = 0
        for r_i in range(24):
            for c_i in range(24):
                # Keep ~450 tiles covering the circle
                dist = math.hypot(c_i - 11.5, r_i - 11.5)
                if dist > 12.0:
                    continue
                tile_count += 1
                px_col = rgb_to_hex(*av_small.getpixel((c_i, r_i)))
                tx = x_start + c_i * tile_step
                ty = y_start + r_i * tile_step
                # Outward scatter vector from center + slight swirl
                ang = math.atan2(r_i - 11.5, c_i - 11.5) + rng.uniform(-0.5, 0.5)
                mag = rng.uniform(55.0, 145.0)
                dx = math.cos(ang) * mag
                dy = math.sin(ang) * mag
                rot = rng.uniform(-160.0, 160.0)
                delay = (dist / 12.0) * 0.45 + rng.uniform(0.0, 0.35)
                tiles_svg.append(
                    f'<rect class="av-tile" x="{tx:.2f}" y="{ty:.2f}" '
                    f'width="{tile_step + 0.6:.2f}" height="{tile_step + 0.6:.2f}" fill="{px_col}" '
                    f'style="--dx:{dx:.1f}px;--dy:{dy:.1f}px;--r:{rot:.0f}deg;--d:{delay:.2f}s"/>'
                )
        tiles_svg.append("</g>")
        card.add("\n".join(tiles_svg))

        # Real photo cross-fade + light scan sweep
        card.add(
            f'<g clip-path="url(#av-clip)">'
            f'<image class="av-photo rm-show" x="{cx - avatar_r:.1f}" y="{cy - avatar_r:.1f}" '
            f'width="{avatar_r * 2:.1f}" height="{avatar_r * 2:.1f}" '
            f'href="data:image/jpeg;base64,{av_b64}" preserveAspectRatio="xMidYMid slice"/>'
            f'<g class="av-scan anim-only">'
            f'<rect x="{cx - avatar_r - 80:.1f}" y="{cy - avatar_r:.1f}" '
            f'width="72" height="{avatar_r * 2:.1f}" fill="url(#scan-grad)" transform="skewX(-18)"/>'
            f'</g></g>'
        )
    else:
        card.add(
            f'<g clip-path="url(#av-clip)">'
            f'<image x="{cx - avatar_r:.1f}" y="{cy - avatar_r:.1f}" '
            f'width="{avatar_r * 2:.1f}" height="{avatar_r * 2:.1f}" '
            f'href="data:image/jpeg;base64,{av_b64}" preserveAspectRatio="xMidYMid slice"/>'
            f"</g>"
        )

    card.add(f'<circle cx="{cx}" cy="{cy}" r="{avatar_r}" fill="none" stroke="#26292E" stroke-width="1.5"/>')

    # 5) Small status bubble
    status_txt = "Shipping Code"
    sw = fonts.measure(status_txt, "Fragment Mono", 400, 11.5) + 34
    sx, sy = cx + 38, cy + 72
    card.add(
        f'<g>'
        f'<rect x="{sx:.1f}" y="{sy:.1f}" width="{sw:.1f}" height="28" rx="14" '
        f'fill="#16181C" stroke="#2D3138" stroke-width="1.3"/>'
        f'<circle cx="{sx + 15:.1f}" cy="{sy + 14:.1f}" r="4" fill="{SAGE}"/>'
        + (f'<circle class="status-ping anim-only" cx="{sx + 15:.1f}" cy="{sy + 14:.1f}" r="4" fill="{SAGE}"/>' if not static else "")
        + card.text(sx + 25, sy + 18, status_txt, "Fragment Mono", 400, 11.5, TEXT)
        + "</g>"
    )

    # 6) Right Column: terminal prompt, 70px Bricolage 800 name, 4-role typewriter, info lines, 4 stat pills
    rx = 468.0
    card.draw_text(rx, 62, "~/github", "Fragment Mono", 400, 14.5, TANGERINE)
    w1 = fonts.measure("~/github", "Fragment Mono", 400, 14.5)
    card.draw_text(rx + w1 + 8, 62, "$", "Fragment Mono", 400, 14.5, MUTED)
    w2 = fonts.measure("$", "Fragment Mono", 400, 14.5)
    card.draw_text(rx + w1 + 8 + w2 + 8, 62, "whoami", "Fragment Mono", 400, 14.5, TEXT)

    # Name in Bricolage 800 at 70px
    card.draw_text(rx, 136, DISPLAY_NAME, "Bricolage Grotesque", 800, 70, TEXT, letter_spacing=-1.0)

    # Monospace typewriter cycling 4 roles with tangerine block cursor (16s loop)
    roles = [
        "FullStack Developer",
        "MERN & Next.js Builder",
        "Backend & API Architect",
        "Problem Solver · DSA",
    ]
    role_size = 20.0
    char_w = fonts.mono_char_width(role_size)
    ry = 182.0
    if static:
        rw = fonts.measure(roles[0], "Fragment Mono", 400, role_size)
        card.draw_text(rx, ry, roles[0], "Fragment Mono", 400, role_size, BUTTER)
        card.add(f'<rect x="{rx + rw + 4:.1f}" y="{ry - 17:.1f}" width="11" height="21" rx="2" fill="{TANGERINE}"/>')
    else:
        for idx, rtext in enumerate(roles):
            card.register_text(rtext, "Fragment Mono", 400)
            nchars = len(rtext)
            rw = nchars * char_w
            card.add_def(
                f'<clipPath id="tw-clip-{idx}">'
                f'<rect class="tw-mask-{idx}" x="{rx:.1f}" y="{ry - 24:.1f}" width="0" height="32"/>'
                f"</clipPath>"
            )
            card.add(
                f'<g class="tw-role-{idx}">'
                f'<g clip-path="url(#tw-clip-{idx})">'
                + card.text(rx, ry, rtext, "Fragment Mono", 400, role_size, BUTTER)
                + "</g>"
                f'<rect class="tw-cur-{idx}" x="{rx:.1f}" y="{ry - 17:.1f}" width="11" height="21" rx="2" fill="{TANGERINE}"/>'
                "</g>"
            )
            # Keyframe timing: 4s slot inside 16s cycle -> slot is [idx*25%, (idx+1)*25%]
            s0 = idx * 25.0
            s_in = s0 + 0.8
            s_typed = s0 + 8.5
            s_hold = s0 + 19.5
            s_clear = s0 + 23.5
            s_end = s0 + 24.8
            card.add_css(
                f"@keyframes twVis{idx} {{"
                f"0%,{s0:.1f}%{{opacity:0}} {s_in:.1f}%,{s_end:.1f}%{{opacity:1}} {min(100.0, s_end + 0.1):.1f}%,100%{{opacity:0}}"
                f"}}\n"
                f"@keyframes twMask{idx} {{"
                f"0%,{s_in:.1f}%{{width:0px}} {s_typed:.1f}%,{s_hold:.1f}%{{width:{rw + 2:.1f}px}} {s_clear:.1f}%,100%{{width:0px}}"
                f"}}\n"
                f"@keyframes twCur{idx} {{"
                f"0%,{s_in:.1f}%{{transform:translateX(0px)}} {s_typed:.1f}%,{s_hold:.1f}%{{transform:translateX({rw + 3:.1f}px)}} {s_clear:.1f}%,100%{{transform:translateX(0px)}}"
                f"}}\n"
                f".tw-role-{idx}{{opacity:0;animation:twVis{idx} 16s linear infinite}}\n"
                f".tw-mask-{idx}{{animation:twMask{idx} 16s steps({nchars},end) infinite}}\n"
                f".tw-cur-{idx}{{animation:twCur{idx} 16s steps({nchars},end) infinite, curBlink 0.7s steps(2,start) infinite}}"
            )
        # Fallback static line under prefers-reduced-motion
        card.add(
            '<g class="rm-only-role" style="opacity:0">'
            + card.text(rx, ry, roles[0], "Fragment Mono", 400, role_size, BUTTER)
            + "</g>"
        )
        card.add_css(
            "@keyframes curBlink { 0%,49%{opacity:1} 50%,100%{opacity:0.15} }\n"
            "@media (prefers-reduced-motion: reduce) { .rm-only-role { opacity: 1 !important; } [class^='tw-role-'] { display: none !important; } }"
        )

    # Info lines with crisp drawn SVG icons
    info_rows = [
        (
            "loc",
            TANGERINE,
            data["location"],
            '<path d="M8 1.5a4.5 4.5 0 0 0-4.5 4.5c0 3.2 4.5 8.5 4.5 8.5s4.5-5.3 4.5-8.5A4.5 4.5 0 0 0 8 1.5zm0 6a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3z" fill="{col}"/>',
        ),
        (
            "edu",
            BUTTER,
            data["college"],
            '<path d="M8 2.2 1 5.5 8 8.8l5.8-2.7v4.1H15V5.5L8 2.2zM3.6 8.3v3.1c0 1.3 2 2.4 4.4 2.4s4.4-1.1 4.4-2.4V8.3L8 10.4 3.6 8.3z" fill="{col}"/>',
        ),
        (
            "learn",
            SAGE,
            f"Learning · {data['learning']}",
            '<path d="M8 1.4 9.5 5.4 13.6 6.8 9.5 8.2 8 12.3 6.5 8.2 2.4 6.8 6.5 5.4 8 1.4zM12.5 10.8l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7.7-1.8z" fill="{col}"/>',
        ),
    ]
    for idx, (_, col, txt, svg_inner) in enumerate(info_rows):
        iy = 228.0 + idx * 31.0
        card.add(f'<g transform="translate({rx:.1f},{iy - 13:.1f})">{svg_inner.format(col=col)}</g>')
        fitted = fonts.truncate(txt, "Bricolage Grotesque", 500, 15.0, 1234.0 - (rx + 26.0))
        card.draw_text(rx + 26.0, iy, fitted, "Bricolage Grotesque", 500, 15.0, TEXT, opacity=0.92)

    # 4 Stat Pills at bottom right
    stat_items = [
        ("FOLLOWERS", fmt_num(data["followers"]), TANGERINE),
        ("STARS", fmt_num(data["stars"]), BUTTER),
        ("REPOS", fmt_num(data["repos"]), SAGE),
        ("YEARLY CONTRIBS", fmt_num(data["streaks"]["total"]), BLUSH),
    ]
    pill_w = 178.0
    pill_gap = 16.0
    py = 336.0
    for idx, (label, val, col) in enumerate(stat_items):
        px = rx + idx * (pill_w + pill_gap)
        card.add(
            f'<rect x="{px:.1f}" y="{py:.1f}" width="{pill_w}" height="62" rx="12" '
            f'fill="#16181C" stroke="#26292E" stroke-width="1.2"/>'
            f'<rect x="{px + 14:.1f}" y="{py + 12:.1f}" width="3.5" height="38" rx="1.75" fill="{col}"/>'
        )
        card.draw_text(px + 26, py + 31, val, "Bricolage Grotesque", 800, 22, TEXT)
        card.draw_text(px + 26, py + 49, label, "Fragment Mono", 400, 10.2, MUTED, letter_spacing=0.6)

    if data["is_sample_stats"] or data["is_sample_calendar"]:
        card.sample_pill(1248, 26, "SAMPLE STATS")

    if not static:
        card.add_css(
            f"@keyframes orbitSpin {{ from {{ transform: rotate(0deg); }} to {{ transform: rotate(360deg); }} }}\n"
            f"@keyframes orbitCounter {{ from {{ transform: rotate(0deg); }} to {{ transform: rotate(-360deg); }} }}\n"
            f"@keyframes hbarPulse {{ 0%,100%{{opacity:0.78}} 50%{{opacity:1}} }}\n"
            f"@keyframes statusPing {{ 0%{{transform:scale(1);opacity:0.7}} 70%,100%{{transform:scale(2.5);opacity:0}} }}\n"
            f"@keyframes tileAssemble {{\n"
            f"  0%, 3% {{ opacity: 0; transform: translate(var(--dx), var(--dy)) rotate(var(--r)) scale(0.2); }}\n"
            f"  20%, 34% {{ opacity: 1; transform: translate(0px, 0px) rotate(0deg) scale(1); }}\n"
            f"  40%, 82% {{ opacity: 0; transform: translate(0px, 0px) rotate(0deg) scale(1); }}\n"
            f"  86% {{ opacity: 1; transform: translate(0px, 0px) rotate(0deg) scale(1); }}\n"
            f"  97%, 100% {{ opacity: 0; transform: translate(var(--dx), var(--dy)) rotate(var(--r)) scale(0.2); }}\n"
            f"}}\n"
            f"@keyframes photoFade {{\n"
            f"  0%, 28% {{ opacity: 0; }}\n"
            f"  37%, 81% {{ opacity: 1; }}\n"
            f"  87%, 100% {{ opacity: 0; }}\n"
            f"}}\n"
            f"@keyframes scanSweep {{\n"
            f"  0%, 40% {{ transform: translateX(0px); opacity: 0; }}\n"
            f"  43% {{ opacity: 1; }}\n"
            f"  58% {{ transform: translateX(300px); opacity: 0.9; }}\n"
            f"  61%, 100% {{ transform: translateX(300px); opacity: 0; }}\n"
            f"}}\n"
            f".orbit-ring {{ transform-origin: {cx}px {cy}px; animation: orbitSpin 36s linear infinite; }}\n"
            f".orbit-counter {{ transform-box: fill-box; transform-origin: center; animation: orbitCounter 36s linear infinite; }}\n"
            f".spin-ring-g {{ transform-origin: {cx}px {cy}px; animation: orbitSpin 9s linear infinite; }}\n"
            f".hbar {{ animation: hbarPulse 2.8s ease-in-out infinite; }}\n"
            f".status-ping {{ transform-box: fill-box; transform-origin: center; animation: statusPing 2.2s ease-out infinite; }}\n"
            f".av-tile {{ transform-box: fill-box; transform-origin: center; animation: tileAssemble 14s cubic-bezier(0.22,1,0.36,1) infinite; animation-delay: var(--d); }}\n"
            f".av-photo {{ animation: photoFade 14s ease-in-out infinite; }}\n"
            f".av-scan {{ animation: scanSweep 14s ease-in-out infinite; }}"
        )

    return card.render()


# ---------------------------------------------------------------------------
# Card 2: About as a Chat App (1280 x 590)
# ---------------------------------------------------------------------------
def build_about_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 590, f"About {DISPLAY_NAME} — Chat", static=static)

    # Top App Bar
    card.add(
        f'<path d="M 18 1 H 1262 A 17 17 0 0 1 1279 18 V 72 H 1 V 18 A 17 17 0 0 1 18 1 Z" fill="#16181C"/>'
        f'<line x1="1" y1="72" x2="1279" y2="72" stroke="{BORDER}" stroke-width="1.2"/>'
    )
    av_buf = io.BytesIO()
    ImageOps.fit(data["avatar_img"], (96, 96), method=Image.Resampling.LANCZOS).save(av_buf, format="JPEG", quality=85)
    av_b64 = base64.b64encode(av_buf.getvalue()).decode("ascii")
    card.add_def('<clipPath id="chat-av-clip"><circle cx="48" cy="36" r="20"/></clipPath>')
    card.add(
        f'<image x="28" y="16" width="40" height="40" clip-path="url(#chat-av-clip)" '
        f'href="data:image/jpeg;base64,{av_b64}" preserveAspectRatio="xMidYMid slice"/>'
        f'<circle cx="48" cy="36" r="20" fill="none" stroke="{BORDER}" stroke-width="1.2"/>'
        f'<circle cx="62" cy="50" r="5.5" fill="{SAGE}" stroke="#16181C" stroke-width="2"/>'
    )
    card.draw_text(82, 33, DISPLAY_NAME, "Bricolage Grotesque", 700, 17, TEXT)
    card.draw_text(82, 52, "online · usually replies in a commit", "Fragment Mono", 400, 12, SAGE)

    tag = "branch: main · open to collaborate"
    tw = fonts.measure(tag, "Fragment Mono", 400, 11.5) + 24
    card.add(
        f'<rect x="{1248 - tw:.1f}" y="22" width="{tw:.1f}" height="28" rx="14" '
        f'fill="#101215" stroke="{BORDER}" stroke-width="1"/>'
        + card.text(1248 - tw / 2, 40, tag, "Fragment Mono", 400, 11.5, MUTED, "middle")
    )

    messages = [
        ("L", "Hey Pradeep! What are you focused on building these days?"),
        ("R", "Full-stack web apps with React, Next.js, Node.js & MongoDB that feel fast and scale cleanly."),
        ("L", "Where are you pursuing your degree right now?"),
        ("R", "M.Sc Software Systems at Kongu Engineering College, Erode — blending theory with shipping code."),
        ("L", "What kind of engineering problems excite you most?"),
        ("R", "Clean REST APIs, real-time dashboards, database modeling, and grinding DSA on LeetCode."),
        ("L", "Any favorite stack when starting a new project from scratch?"),
        ("R", "TypeScript + React on the front, Node/Express or FastAPI on the back, containerized with Docker."),
    ]

    # 8 alternating bubbles on a 22s loop with bouncing 3-dot typing indicators
    for idx, (side, msg) in enumerate(messages):
        row_y = 94.0 + idx * 60.0
        msg_w = fonts.measure(msg, "Bricolage Grotesque", 500, 14.5)
        bw = msg_w + 38.0
        bh = 42.0
        is_left = side == "L"
        bx = 36.0 if is_left else (1244.0 - bw)
        fill = "#1B1E24" if is_left else TANGERINE
        stroke = "#2A2E37" if is_left else TANGERINE
        tcol = TEXT if is_left else "#0F1012"
        weight = 500 if is_left else 700
        if not is_left:
            bw = fonts.measure(msg, "Bricolage Grotesque", 700, 14.5) + 38.0
            bx = 1244.0 - bw

        # Typing indicator pill
        tx = 36.0 if is_left else (1244.0 - 68.0)
        if not static:
            dot_col = MUTED if is_left else TANGERINE
            t_fill = "#1B1E24" if is_left else "#221912"
            card.add(
                f'<g class="typing-{idx} anim-only">'
                f'<rect x="{tx:.1f}" y="{row_y + 3:.1f}" width="68" height="34" rx="17" '
                f'fill="{t_fill}" stroke="{stroke}" stroke-opacity="0.55" stroke-width="1"/>'
                f'<circle class="tdot tdot1" cx="{tx + 21:.1f}" cy="{row_y + 20:.1f}" r="3.5" fill="{dot_col}"/>'
                f'<circle class="tdot tdot2" cx="{tx + 34:.1f}" cy="{row_y + 20:.1f}" r="3.5" fill="{dot_col}"/>'
                f'<circle class="tdot tdot3" cx="{tx + 47:.1f}" cy="{row_y + 20:.1f}" r="3.5" fill="{dot_col}"/>'
                f"</g>"
            )

        # Bubble
        tail = (
            f'<path d="M {bx + 12:.1f} {row_y + bh:.1f} L {bx + 2:.1f} {row_y + bh + 6:.1f} L {bx + 26:.1f} {row_y + bh:.1f} Z" fill="{fill}"/>'
            if is_left
            else f'<path d="M {bx + bw - 26:.1f} {row_y + bh:.1f} L {bx + bw - 2:.1f} {row_y + bh + 6:.1f} L {bx + bw - 12:.1f} {row_y + bh:.1f} Z" fill="{fill}"/>'
        )
        cls = f'class="bubble-{idx} rm-show"' if not static else ""
        card.add(
            f'<g {cls}>'
            f'<rect x="{bx:.1f}" y="{row_y:.1f}" width="{bw:.1f}" height="{bh}" rx="16" fill="{fill}" stroke="{stroke}" stroke-width="1"/>'
            f'{tail}'
            + card.text(bx + 19, row_y + 26, msg, "Bricolage Grotesque", weight, 14.5, tcol)
            + "</g>"
        )

        if not static:
            # 22s cycle: each bubble takes ~2.2s slot inside first 17.6s, holds until 91%, resets 96%
            t_start = (idx * 2.15) / 22.0 * 100.0
            t_pop = (idx * 2.15 + 1.15) / 22.0 * 100.0
            t_settle = min(89.0, t_pop + 2.0)
            card.add_css(
                f"@keyframes typ{idx} {{"
                f"0%,{max(0, t_start - 0.5):.1f}%{{opacity:0}} {t_start:.1f}%,{t_pop - 0.4:.1f}%{{opacity:1}} {t_pop:.1f}%,100%{{opacity:0}}"
                f"}}\n"
                f"@keyframes bub{idx} {{"
                f"0%,{t_pop - 0.3:.1f}%{{opacity:0;transform:translateY(8px) scale(0.95)}} "
                f"{t_settle:.1f}%,90%{{opacity:1;transform:translateY(0px) scale(1)}} "
                f"96%,100%{{opacity:0;transform:translateY(-4px) scale(0.98)}}"
                f"}}\n"
                f".typing-{idx}{{opacity:0;animation:typ{idx} 22s linear infinite}}\n"
                f".bubble-{idx}{{opacity:0;transform-box:fill-box;transform-origin:{'left' if is_left else 'right'} bottom;animation:bub{idx} 22s ease-out infinite}}"
            )

    if not static:
        card.add_css(
            "@keyframes dotBounce { 0%,60%,100%{transform:translateY(0)} 30%{transform:translateY(-5px)} }\n"
            ".tdot{animation:dotBounce 0.9s ease-in-out infinite}\n"
            ".tdot2{animation-delay:0.15s}\n"
            ".tdot3{animation-delay:0.30s}"
        )

    return card.render()


# ---------------------------------------------------------------------------
# Card 3: Tech Stack — 36 Tools on 3 Tilted 3D Rings (1280 x 470)
# ---------------------------------------------------------------------------
def build_tech_stack_card(fonts: FontEngine, icons: dict[str, dict[str, str]], static: bool) -> str:
    card = SvgCard(fonts, 1280, 470, "Tech Stack — 36 Tools in 3D Orbit", static=static)
    card_header_bar(card, "TECH STACK", "36 tools orbiting across 3 tilted 3D rings", TANGERINE)

    # Shared glossy cream 3D ball gradients & shadow
    card.add_def(
        '<radialGradient id="cream-ball" cx="34%" cy="28%" r="72%">'
        '<stop offset="0%" stop-color="#FFFFFF"/>'
        '<stop offset="52%" stop-color="#EFE9DF"/>'
        '<stop offset="86%" stop-color="#CFC6B8"/>'
        '<stop offset="100%" stop-color="#B7AD9E"/>'
        "</radialGradient>"
    )
    card.add_def(
        '<radialGradient id="ball-shadow" cx="50%" cy="50%" r="50%">'
        '<stop offset="0%" stop-color="#000000" stop-opacity="0.55"/>'
        '<stop offset="100%" stop-color="#000000" stop-opacity="0"/>'
        "</radialGradient>"
    )

    rings = [
        {
            "title": "FRONTEND & CORE",
            "color": TANGERINE,
            "cx": 226.0,
            "cy": 284.0,
            "tilt": -11.0,
            "dir": 1,
            "dur": 24.0,
            "tools": [
                "react", "nextdotjs", "typescript", "javascript", "html5", "css",
                "tailwindcss", "redux", "vite", "framer", "figma", "sass",
            ],
        },
        {
            "title": "BACKEND & DATA",
            "color": BUTTER,
            "cx": 640.0,
            "cy": 284.0,
            "tilt": 9.0,
            "dir": -1,
            "dur": 26.0,
            "tools": [
                "nodedotjs", "express", "nestjs", "python", "fastapi", "cplusplus",
                "mongodb", "postgresql", "mysql", "redis", "prisma", "graphql",
            ],
        },
        {
            "title": "CLOUD & TOOLING",
            "color": SAGE,
            "cx": 1054.0,
            "cy": 284.0,
            "tilt": -11.0,
            "dir": 1,
            "dur": 24.0,
            "tools": [
                "docker", "kubernetes", "git", "github", "githubactions", "linux",
                "nginx", "firebase", "vercel", "netlify", "postman", "cloudflare",
            ],
        },
    ]

    rx, ry = 166.0, 62.0
    steps = 36

    for r_idx, ring in enumerate(rings):
        cx, cy = ring["cx"], ring["cy"]
        tilt = ring["tilt"]
        col = ring["color"]

        # Ring title in small coloured mono text above each ring
        card.draw_text(cx, 108, ring["title"], "Fragment Mono", 400, 12.5, col, "middle", 1.2)
        tw = fonts.measure(ring["title"], "Fragment Mono", 400, 12.5, 1.2)
        card.add(f'<line x1="{cx - tw / 2:.1f}" y1="116" x2="{cx + tw / 2:.1f}" y2="116" stroke="{col}" stroke-opacity="0.45" stroke-width="1.5"/>')

        # Back/front clip paths in ring-local tilted space
        card.add_def(f'<clipPath id="ring-back-{r_idx}"><rect x="-240" y="-170" width="480" height="170"/></clipPath>')
        card.add_def(f'<clipPath id="ring-front-{r_idx}"><rect x="-240" y="0" width="480" height="170"/></clipPath>')
        card.add_def(
            f'<radialGradient id="hub-grad-{r_idx}" cx="35%" cy="30%" r="70%">'
            f'<stop offset="0%" stop-color="#272A30"/>'
            f'<stop offset="70%" stop-color="#14161A"/>'
            f'<stop offset="100%" stop-color="#0B0C0E"/>'
            f"</radialGradient>"
        )

        # Helper to build one glossy 3D ball for a tool slug
        def make_ball_svg(slug: str, is_anim: bool, theta0: float) -> str:
            brand_hex = darken_if_light(icons[slug]["hex"], 0.45)
            # Counter-rotate logo by -tilt so it stays upright
            ball_core = (
                f'<ellipse cx="0" cy="23" rx="14" ry="4.2" fill="url(#ball-shadow)"/>'
                f'<circle cx="0" cy="0" r="20.5" fill="url(#cream-ball)" stroke="#8E8475" stroke-opacity="0.45" stroke-width="0.9"/>'
                f'<ellipse cx="-6.5" cy="-7" rx="7" ry="4.2" transform="rotate(-28 -6.5 -7)" fill="#FFFFFF" opacity="0.78"/>'
                f'<g transform="rotate({-tilt:g})">'
                + icon_path_el(icons, slug, -10.5, -10.5, 21.0, fill=brand_hex)
                + "</g>"
            )
            if not is_anim:
                px = rx * math.cos(theta0)
                py = ry * math.sin(theta0)
                depth = (math.sin(theta0) + 1.0) * 0.5  # 0 back -> 1 front
                sc = 0.62 + 0.52 * depth
                op = 0.48 + 0.52 * depth
                return (
                    f'<g transform="translate({px:.2f},{py:.2f}) scale({sc:.3f})" opacity="{op:.3f}">'
                    f"{ball_core}</g>"
                )

            # Build 36-step SMIL keyframe values starting at theta0
            tx_vals = []
            sc_vals = []
            op_vals = []
            key_times = []
            for k in range(steps + 1):
                frac = k / float(steps)
                th = theta0 + ring["dir"] * frac * 2.0 * math.pi
                px = rx * math.cos(th)
                py = ry * math.sin(th)
                depth = (math.sin(th) + 1.0) * 0.5
                sc = 0.62 + 0.52 * depth
                op = 0.48 + 0.52 * depth
                tx_vals.append(f"{px:.1f},{py:.1f}")
                sc_vals.append(f"{sc:.3f}")
                op_vals.append(f"{op:.2f}")
                key_times.append(f"{frac:.4f}")

            kt_str = ";".join(key_times)
            dur_s = f"{ring['dur']:.1f}s"
            return (
                f'<g>'
                f'<animateTransform attributeName="transform" type="translate" '
                f'values="{";".join(tx_vals)}" keyTimes="{kt_str}" dur="{dur_s}" repeatCount="indefinite"/>'
                f'<g>'
                f'<animateTransform attributeName="transform" type="scale" '
                f'values="{";".join(sc_vals)}" keyTimes="{kt_str}" dur="{dur_s}" repeatCount="indefinite"/>'
                f'<animate attributeName="opacity" '
                f'values="{";".join(op_vals)}" keyTimes="{kt_str}" dur="{dur_s}" repeatCount="indefinite"/>'
                f'{ball_core}'
                f'</g></g>'
            )

        back_balls = []
        front_balls = []
        for t_i, slug in enumerate(ring["tools"]):
            th0 = (t_i / 12.0) * 2.0 * math.pi
            if static:
                if math.sin(th0) < 0:
                    back_balls.append(make_ball_svg(slug, False, th0))
                else:
                    front_balls.append(make_ball_svg(slug, False, th0))
            else:
                b_svg = make_ball_svg(slug, True, th0)
                back_balls.append(b_svg)
                front_balls.append(b_svg)

        # Ring label inside central 3D hub
        hub_label = f"0{r_idx + 1}"
        hub_svg = (
            f'<g transform="rotate({-tilt:g})">'
            f'<circle cx="0" cy="0" r="38" fill="url(#hub-grad-{r_idx})" stroke="{col}" stroke-opacity="0.55" stroke-width="1.6"/>'
            f'<circle cx="0" cy="0" r="30" fill="none" stroke="{col}" stroke-opacity="0.22" stroke-width="1" stroke-dasharray="3 4"/>'
            + card.text(0, 6, hub_label, "Bricolage Grotesque", 800, 20, col, "middle")
            + "</g>"
        )

        # Layer order: back track -> back-clipped balls -> center hub -> front track -> front-clipped balls
        back_clip = "" if static else f' clip-path="url(#ring-back-{r_idx})"'
        front_clip = "" if static else f' clip-path="url(#ring-front-{r_idx})"'
        card.add(
            f'<g transform="translate({cx:.1f},{cy:.1f}) rotate({tilt:g})">'
            f'<path d="M {-rx} 0 A {rx} {ry} 0 0 1 {rx} 0" fill="none" stroke="#26292E" stroke-width="1.5" stroke-dasharray="5 5"/>'
            f'<g{back_clip}>{"".join(back_balls)}</g>'
            f'{hub_svg}'
            f'<path d="M {-rx} 0 A {rx} {ry} 0 0 0 {rx} 0" fill="none" stroke="{col}" stroke-opacity="0.38" stroke-width="1.8"/>'
            f'<g{front_clip}>{"".join(front_balls)}</g>'
            f"</g>"
        )

    # Bottom caption pill listing ring count
    card.draw_text(
        640, 444,
        "12 Frontend & Core  ·  12 Backend & Data  ·  12 Cloud & Tooling",
        "Fragment Mono", 400, 11.5, MUTED, "middle",
    )
    return card.render()


# ---------------------------------------------------------------------------
# Card 4a: GitHub Stats — Isometric 3D Bars + Flipping Gold 3D Rank Coin (630 x 380)
# ---------------------------------------------------------------------------
def compute_rank(data: dict[str, Any]) -> tuple[str, float]:
    score = (
        min(35.0, math.log1p(data["commits"]) * 4.7)
        + min(18.0, math.log1p(data["prs"]) * 4.2)
        + min(12.0, math.log1p(data["issues"]) * 3.1)
        + min(18.0, math.log1p(data["stars"]) * 4.3)
        + min(10.0, math.log1p(data["followers"]) * 3.0)
        + min(7.0, math.log1p(data["repos"]) * 2.0)
    )
    if score >= 90:
        return "S", score
    if score >= 76:
        return "A+", score
    if score >= 62:
        return "A", score
    if score >= 48:
        return "A-", score
    if score >= 34:
        return "B+", score
    return "B", score


def build_stats_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 630, 380, "GitHub Stats — Isometric 3D Bars & Rank", static=static)
    card_header_bar(card, "GITHUB STATS", "log-scaled impact", TANGERINE, is_sample=data["is_sample_stats"])

    metrics = [
        ("Commits", data["commits"], TANGERINE),
        ("PRs", data["prs"], BUTTER),
        ("Issues", data["issues"], SAGE),
        ("Stars", data["stars"], BLUSH),
        ("Contrib", data["contributed_to"], "#E4B363"),
        ("Repos", data["repos"], "#79B48B"),
    ]
    max_log = max(1.0, max(math.log1p(m[1]) for m in metrics))

    # Isometric floor baseline
    floor_y = 296.0
    x_positions = [56.0, 116.0, 176.0, 236.0, 296.0, 356.0]
    bw = 18.0  # half-width of isometric diamond
    bd = 10.0  # isometric depth y

    # Subtle floor grid under bars
    card.add(
        f'<polygon points="28,{floor_y - 14:.1f} 396,{floor_y - 14:.1f} 422,{floor_y + 18:.1f} 54,{floor_y + 18:.1f}" '
        f'fill="#14161A" stroke="#22252B" stroke-width="1"/>'
    )

    for idx, (label, val, col) in enumerate(metrics):
        cx = x_positions[idx]
        h = 22.0 + 148.0 * (math.log1p(val) / max_log)
        top_col = lerp_color(col, "#FFFFFF", 0.24)
        left_col = col
        right_col = lerp_color(col, "#0F1012", 0.36)

        # Isometric prism faces (at full height)
        # Front corner at (cx, floor_y + bd), left at (cx - bw, floor_y), right at (cx + bw, floor_y), back at (cx, floor_y - bd)
        left_face = (
            f"{cx - bw:.1f},{floor_y - h:.1f} "
            f"{cx:.1f},{floor_y + bd - h:.1f} "
            f"{cx:.1f},{floor_y + bd:.1f} "
            f"{cx - bw:.1f},{floor_y:.1f}"
        )
        right_face = (
            f"{cx:.1f},{floor_y + bd - h:.1f} "
            f"{cx + bw:.1f},{floor_y - h:.1f} "
            f"{cx + bw:.1f},{floor_y:.1f} "
            f"{cx:.1f},{floor_y + bd:.1f}"
        )
        top_face = (
            f"{cx:.1f},{floor_y - bd - h:.1f} "
            f"{cx + bw:.1f},{floor_y - h:.1f} "
            f"{cx:.1f},{floor_y + bd - h:.1f} "
            f"{cx - bw:.1f},{floor_y - h:.1f}"
        )

        bar_group = (
            f'<polygon points="{left_face}" fill="{left_col}"/>'
            f'<polygon points="{right_face}" fill="{right_col}"/>'
            f'<polygon points="{top_face}" fill="{top_col}"/>'
        )

        val_str = fmt_num(val)
        if static:
            card.add(bar_group)
            card.draw_text(cx, floor_y - bd - h - 8, val_str, "Fragment Mono", 400, 12, TEXT, "middle")
        else:
            delay = idx * 0.14
            card.add(
                f'<g class="iso-bar" style="transform-origin:{cx:.1f}px {floor_y + bd:.1f}px;animation-delay:{delay:.2f}s">'
                f'{bar_group}</g>'
                f'<g class="iso-val" style="animation-delay:{delay + 0.35:.2f}s">'
                + card.text(cx, floor_y - bd - h - 8, val_str, "Fragment Mono", 400, 12, TEXT, "middle")
                + "</g>"
            )
        card.draw_text(cx, floor_y + 34, label, "Fragment Mono", 400, 10.5, MUTED, "middle")

    # Gold 3D Rank Coin (S, A+, A, A-, B+, B) flipping every 6s
    rank_str, score_val = compute_rank(data)
    coin_cx, coin_cy, coin_r = 522.0, 198.0, 64.0
    card.add_def(
        '<linearGradient id="gold-coin-rim" x1="0%" y1="0%" x2="100%" y2="100%">'
        '<stop offset="0%" stop-color="#FFF2B2"/>'
        '<stop offset="42%" stop-color="#FFD45C"/>'
        '<stop offset="78%" stop-color="#D99B26"/>'
        '<stop offset="100%" stop-color="#8F5E0C"/>'
        "</linearGradient>"
    )
    card.add_def(
        '<radialGradient id="gold-coin-face" cx="35%" cy="30%" r="70%">'
        '<stop offset="0%" stop-color="#FFF4C2"/>'
        '<stop offset="48%" stop-color="#FFD45C"/>'
        '<stop offset="88%" stop-color="#D78F22"/>'
        '<stop offset="100%" stop-color="#9A5F10"/>'
        "</radialGradient>"
    )
    card.add(
        f'<ellipse cx="{coin_cx}" cy="{coin_cy + coin_r + 22:.1f}" rx="46" ry="8" fill="#000000" opacity="0.45"/>'
    )
    coin_svg = (
        f'<circle cx="4" cy="4" r="{coin_r}" fill="#7A4B0A"/>'
        f'<circle cx="0" cy="0" r="{coin_r}" fill="url(#gold-coin-rim)"/>'
        f'<circle cx="0" cy="0" r="{coin_r - 7}" fill="url(#gold-coin-face)" stroke="#FFF2B2" stroke-opacity="0.65" stroke-width="1.5"/>'
        f'<circle cx="0" cy="0" r="{coin_r - 13}" fill="none" stroke="#8F5E0C" stroke-opacity="0.45" stroke-width="1.2" stroke-dasharray="4 4"/>'
        + card.text(0, 14, rank_str, "Bricolage Grotesque", 800, 44, "#2A1804", "middle")
        + card.text(0, 34, "RANK", "Fragment Mono", 400, 10, "#4F3108", "middle", 1.8)
    )
    if static:
        card.add(f'<g transform="translate({coin_cx},{coin_cy})">{coin_svg}</g>')
    else:
        card.add(
            f'<g transform="translate({coin_cx},{coin_cy})">'
            f'<g class="rank-coin">{coin_svg}</g></g>'
        )
        card.add_css(
            "@keyframes barRise { 0%{transform:scaleY(0.18)} 65%,100%{transform:scaleY(1)} }\n"
            "@keyframes valPop { 0%,35%{opacity:0;transform:translateY(6px)} 70%,100%{opacity:1;transform:translateY(0)} }\n"
            "@keyframes coinFlip { 0%,74%{transform:scaleX(1)} 84%{transform:scaleX(0.06)} 94%,100%{transform:scaleX(1)} }\n"
            ".iso-bar { animation: barRise 1.4s cubic-bezier(0.22,1,0.36,1) both; }\n"
            ".iso-val { animation: valPop 1.4s ease-out both; }\n"
            ".rank-coin { animation: coinFlip 6s ease-in-out infinite; }"
        )
    card.draw_text(coin_cx, 294, f"Score {score_val:.0f}/100", "Fragment Mono", 400, 11.5, MUTED, "middle")
    card.draw_text(315, 354, "Log-scaled across all public & contribution metrics", "Fragment Mono", 400, 10.5, MUTED, "middle")
    return card.render()


# ---------------------------------------------------------------------------
# Card 4b: Most Used Languages — Tilted 3D Donut (630 x 380)
# ---------------------------------------------------------------------------
def build_languages_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 630, 380, "Most Used Languages — 3D Donut", static=static)
    card_header_bar(card, "LANGUAGES", "by repository bytes", BUTTER, is_sample=data["is_sample_langs"])

    langs = data["languages"][:6]
    palette = [TANGERINE, BUTTER, SAGE, BLUSH, "#E2A96B", "#71A89A"]
    cx, cy = 196.0, 198.0
    rx, ry = 128.0, 74.0
    irx, iry = 64.0, 37.0
    dz = 26.0

    # Convert to angles starting at 0.25*pi for nice visual balance; split at 0 and pi for front wall occlusion
    total_pct = max(1e-6, sum(l["pct"] for l in langs))
    slices = []
    cur_a = -0.35 * math.pi
    for idx, l in enumerate(langs):
        span = (l["pct"] / total_pct) * 2.0 * math.pi
        slices.append({
            "idx": idx,
            "name": l["name"],
            "pct": l["pct"],
            "color": palette[idx % len(palette)],
            "a0": cur_a,
            "a1": cur_a + span,
        })
        cur_a += span

    def pt(rad_x: float, rad_y: float, ang: float, z_off: float = 0.0) -> tuple[float, float]:
        return cx + rad_x * math.cos(ang), cy + rad_y * math.sin(ang) + z_off

    def donut_top_path(a0: float, a1: float) -> str:
        x0o, y0o = pt(rx, ry, a0)
        x1o, y1o = pt(rx, ry, a1)
        x1i, y1i = pt(irx, iry, a1)
        x0i, y0i = pt(irx, iry, a0)
        large = 1 if (a1 - a0) > math.pi else 0
        return (
            f"M {x0o:.2f} {y0o:.2f} "
            f"A {rx} {ry} 0 {large} 1 {x1o:.2f} {y1o:.2f} "
            f"L {x1i:.2f} {y1i:.2f} "
            f"A {irx} {iry} 0 {large} 0 {x0i:.2f} {y0i:.2f} Z"
        )

    def arc_intervals_in_front(a0: float, a1: float) -> list[tuple[float, float]]:
        """Return sub-intervals of [a0, a1] where sin(a) > 0 (front-facing outer wall)."""
        res = []
        # Check across multiple 2*pi periods
        k_start = math.floor(a0 / (2 * math.pi)) - 1
        k_end = math.ceil(a1 / (2 * math.pi)) + 1
        for k in range(k_start, k_end + 1):
            f0 = k * 2 * math.pi
            f1 = f0 + math.pi
            lo = max(a0, f0)
            hi = min(a1, f1)
            if hi - lo > 0.01:
                res.append((lo, hi))
        return res

    def outer_wall_path(lo: float, hi: float) -> str:
        x0t, y0t = pt(rx, ry, lo, 0.0)
        x1t, y1t = pt(rx, ry, hi, 0.0)
        x1b, y1b = pt(rx, ry, hi, dz)
        x0b, y0b = pt(rx, ry, lo, dz)
        large = 1 if (hi - lo) > math.pi else 0
        return (
            f"M {x0t:.2f} {y0t:.2f} "
            f"A {rx} {ry} 0 {large} 1 {x1t:.2f} {y1t:.2f} "
            f"L {x1b:.2f} {y1b:.2f} "
            f"A {rx} {ry} 0 {large} 0 {x0b:.2f} {y0b:.2f} Z"
        )

    def arc_intervals_in_back(a0: float, a1: float) -> list[tuple[float, float]]:
        """Return sub-intervals of [a0, a1] where sin(a) < 0 (visible inner hole wall)."""
        res = []
        k_start = math.floor(a0 / (2 * math.pi)) - 1
        k_end = math.ceil(a1 / (2 * math.pi)) + 1
        for k in range(k_start, k_end + 1):
            b0 = k * 2 * math.pi - math.pi
            b1 = k * 2 * math.pi
            lo = max(a0, b0)
            hi = min(a1, b1)
            if hi - lo > 0.01:
                res.append((lo, hi))
        return res

    def inner_wall_path(lo: float, hi: float) -> str:
        x0t, y0t = pt(irx, iry, lo, 0.0)
        x1t, y1t = pt(irx, iry, hi, 0.0)
        x1b, y1b = pt(irx, iry, hi, dz)
        x0b, y0b = pt(irx, iry, lo, dz)
        large = 1 if (hi - lo) > math.pi else 0
        return (
            f"M {x0t:.2f} {y0t:.2f} "
            f"A {irx} {iry} 0 {large} 1 {x1t:.2f} {y1t:.2f} "
            f"L {x1b:.2f} {y1b:.2f} "
            f"A {irx} {iry} 0 {large} 0 {x0b:.2f} {y0b:.2f} Z"
        )

    # Drop shadow under 3D donut
    card.add(f'<ellipse cx="{cx}" cy="{cy + dz + 10:.1f}" rx="{rx + 8}" ry="{ry + 6}" fill="#000000" opacity="0.45"/>')

    # Draw non-top slices first, then top slice (#0) last so when it lifts, it cleanly sits above neighbors
    ordered = slices[1:] + [slices[0]]
    for sl in ordered:
        a0, a1 = sl["a0"], sl["a1"]
        col = sl["color"]
        wall_col = lerp_color(col, "#0F1012", 0.38)
        inner_col = lerp_color(col, "#0F1012", 0.52)
        top_col = col
        parts = []
        for b_lo, b_hi in arc_intervals_in_back(a0, a1):
            parts.append(f'<path d="{inner_wall_path(b_lo, b_hi)}" fill="{inner_col}" stroke="#0F1012" stroke-width="0.6"/>')
        for f_lo, f_hi in arc_intervals_in_front(a0, a1):
            parts.append(f'<path d="{outer_wall_path(f_lo, f_hi)}" fill="{wall_col}" stroke="#0F1012" stroke-width="0.6"/>')
        parts.append(f'<path d="{donut_top_path(a0, a1)}" fill="{top_col}" stroke="#0F1012" stroke-width="1"/>')

        if static:
            ty_off = -10.0 if sl["idx"] == 0 else 0.0
            card.add(f'<g transform="translate(0,{ty_off:g})">{"".join(parts)}</g>')
        else:
            delay = sl["idx"] * 0.14
            cls = "donut-top-lift" if sl["idx"] == 0 else "donut-slice"
            card.add(
                f'<g class="{cls}" style="animation-delay:{delay:.2f}s">{"".join(parts)}</g>'
            )

    if not static:
        card.add_css(
            "@keyframes sliceDrop { 0%{opacity:0.5;transform:translateY(-14px)} 100%{opacity:1;transform:translateY(0)} }\n"
            "@keyframes topLift { 0%,18%{opacity:1;transform:translateY(0px)} 45%,70%{opacity:1;transform:translateY(-11px)} 90%,100%{opacity:1;transform:translateY(0px)} }\n"
            ".donut-slice { animation: sliceDrop 0.9s cubic-bezier(0.22,1,0.36,1) both; }\n"
            ".donut-top-lift { animation: topLift 6s ease-in-out infinite; }"
        )

    # Right-hand Percentage Legend
    lx = 368.0
    ly0 = 104.0
    for idx, sl in enumerate(slices):
        ly = ly0 + idx * 41.0
        col = sl["color"]
        pct_str = f"{sl['pct']:.1f}%"
        card.add(
            f'<rect x="{lx:.1f}" y="{ly:.1f}" width="228" height="32" rx="8" fill="#15171B" stroke="#23262C" stroke-width="1"/>'
            f'<rect x="{lx + 10:.1f}" y="{ly + 9:.1f}" width="14" height="14" rx="4" fill="{col}"/>'
        )
        name_fit = fonts.truncate(sl["name"], "Bricolage Grotesque", 700, 13.5, 128.0)
        card.draw_text(lx + 32, ly + 21, name_fit, "Bricolage Grotesque", 700, 13.5, TEXT)
        card.draw_text(lx + 216, ly + 20.5, pct_str, "Fragment Mono", 400, 12.5, col, "end")

    return card.render()


# ---------------------------------------------------------------------------
# Card 5: Streak Card (1280 x 250)
# ---------------------------------------------------------------------------
def fmt_date_range(d1: str, d2: str) -> str:
    if not d1 or not d2:
        return "Past 12 months"
    try:
        dt1 = dt.date.fromisoformat(d1)
        dt2 = dt.date.fromisoformat(d2)
        return f"{dt1.strftime('%b %d, %Y')} – {dt2.strftime('%b %d, %Y')}"
    except Exception:
        return f"{d1} – {d2}"


def build_streak_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 250, "Contribution Streak", static=static)
    st = data["streaks"]
    if data["is_sample_calendar"]:
        card.sample_pill(1252, 18, "SAMPLE STREAK")

    # Dividers
    card.add(f'<line x1="426" y1="36" x2="426" y2="214" stroke="{BORDER}" stroke-width="1.2"/>')
    card.add(f'<line x1="854" y1="36" x2="854" y2="214" stroke="{BORDER}" stroke-width="1.2"/>')

    # Left: Total Contributions
    card.draw_text(213, 66, "TOTAL CONTRIBUTIONS", "Fragment Mono", 400, 12, MUTED, "middle", 1.2)
    card.draw_text(213, 134, fmt_num(st["total"]), "Bricolage Grotesque", 800, 56, TEXT, "middle")
    card.draw_text(213, 178, fmt_date_range(st["start_date"], st["end_date"]), "Fragment Mono", 400, 12, MUTED, "middle")

    # Center: Current Streak with animated flame & progress ring
    cx, cy = 640.0, 114.0
    ring_r = 58.0
    circ = 2.0 * math.pi * ring_r
    ratio = min(1.0, max(0.08, st["current"] / max(1, st["longest"], 30)))
    dash_off = circ * (1.0 - ratio)

    card.add_def(
        f'<linearGradient id="streak-ring-g" x1="0%" y1="0%" x2="100%" y2="100%">'
        f'<stop offset="0%" stop-color="{TANGERINE}"/>'
        f'<stop offset="100%" stop-color="{BUTTER}"/>'
        f"</linearGradient>"
    )
    card.add(f'<circle cx="{cx}" cy="{cy}" r="{ring_r}" fill="none" stroke="#1E2126" stroke-width="7"/>')
    ring_cls = ' class="streak-ring-anim"' if not static else ""
    card.add(
        f'<circle cx="{cx}" cy="{cy}" r="{ring_r}" fill="none" stroke="url(#streak-ring-g)" '
        f'stroke-width="7" stroke-linecap="round" stroke-dasharray="{circ:.2f}" '
        f'stroke-dashoffset="{dash_off:.2f}" transform="rotate(-90 {cx} {cy})"{ring_cls}/>'
    )

    # Flame icon tucked at top of ring (y = cy - ring_r = 56)
    flame_svg = (
        f'<rect x="{cx - 18:.1f}" y="28" width="36" height="36" rx="18" fill="{BG}"/>'
        f'<g transform="translate({cx - 12:.1f}, 30)">'
        f'<path class="flame-outer" d="M12 1c1 4.5 6 6.5 6 12a6 6 0 1 1-12 0c0-2.5 1-4.8 2.5-6.6.4 2 1.8 2.8 2.5 2.8C10.5 6.2 11.2 3.2 12 1z" fill="{TANGERINE}"/>'
        f'<path class="flame-inner" d="M12 8.5c1 2.2 3 3.4 3 6a3 3 0 1 1-6 0c0-1.6 1-2.8 3-6z" fill="{BUTTER}"/>'
        f"</g>"
    )
    card.add(flame_svg)
    card.draw_text(cx, cy + 16, str(st["current"]), "Bricolage Grotesque", 800, 46, BUTTER, "middle")
    card.draw_text(cx, 198, "CURRENT STREAK (DAYS)", "Fragment Mono", 400, 12, TANGERINE, "middle", 1.1)
    card.draw_text(cx, 222, fmt_date_range(st["current_start"], st["current_end"]), "Fragment Mono", 400, 11.5, MUTED, "middle")

    # Right: Longest Streak
    card.draw_text(1067, 66, "LONGEST STREAK", "Fragment Mono", 400, 12, MUTED, "middle", 1.2)
    card.draw_text(1067, 134, f"{st['longest']}d", "Bricolage Grotesque", 800, 56, SAGE, "middle")
    card.draw_text(1067, 178, fmt_date_range(st["longest_start"], st["longest_end"]), "Fragment Mono", 400, 12, MUTED, "middle")

    if not static:
        card.add_css(
            f"@keyframes ringFill {{ from {{ stroke-dashoffset: {circ:.2f}; }} to {{ stroke-dashoffset: {dash_off:.2f}; }} }}\n"
            f"@keyframes flameFlicker {{ 0%,100%{{transform:scale(1) translateY(0)}} 50%{{transform:scale(1.08,1.12) translateY(-1.5px)}} }}\n"
            f".streak-ring-anim {{ animation: ringFill 1.5s cubic-bezier(0.22,1,0.36,1) both; }}\n"
            f".flame-outer {{ transform-box: fill-box; transform-origin: center bottom; animation: flameFlicker 1.2s ease-in-out infinite; }}\n"
            f".flame-inner {{ transform-box: fill-box; transform-origin: center bottom; animation: flameFlicker 0.9s ease-in-out infinite reverse; }}"
        )
    return card.render()


# ---------------------------------------------------------------------------
# Card 6: Contribution Tetris (1280 x 355)
# ---------------------------------------------------------------------------
def build_tetris_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 355, "Contribution Tetris — 53x7 Grid", static=static)
    weeks = data["weeks"][-53:]
    total_c = data["streaks"]["total"]
    card_header_bar(
        card,
        "CONTRIBUTION TETRIS",
        f"{fmt_num(total_c)} contributions in the last year",
        SAGE,
        is_sample=data["is_sample_calendar"],
    )

    # Less-to-More legend (top-right, clear of sample pill if present)
    leg_x = 890.0 if data["is_sample_calendar"] else 1045.0
    card.draw_text(leg_x, 45, "Less", "Fragment Mono", 400, 11, MUTED)
    for idx, hcol in enumerate(HEAT_SCALE):
        card.add(f'<rect x="{leg_x + 36 + idx * 18:.1f}" y="33" width="14" height="14" rx="3" fill="{hcol}"/>')
    card.draw_text(leg_x + 36 + len(HEAT_SCALE) * 18 + 6, 45, "More", "Fragment Mono", 400, 11, MUTED)

    x0, y0 = 72.0, 134.0
    cell_sz = 17.5
    pitch = 21.6

    # Weekday labels
    for wd, lbl in [(1, "Mon"), (3, "Wed"), (5, "Fri")]:
        card.draw_text(x0 - 12, y0 + wd * pitch + 13, lbl, "Fragment Mono", 400, 11, MUTED, "end")

    # Find max count, busiest day, and today
    all_days = [d for col in weeks for d in col if not d.get("future")]
    max_cnt = max([1] + [d["count"] for d in all_days])
    busiest = max(all_days, key=lambda d: d["count"]) if all_days else {"date": "", "count": 0}
    today_date = max((d["date"] for d in all_days), default="")

    busiest_pos = (0.0, 0.0)
    today_pos = (0.0, 0.0)
    last_month = ""
    last_month_x = -100.0
    cells_svg = []
    mask_cells = []

    for w_i, col in enumerate(weeks):
        cx = x0 + w_i * pitch
        # Month label from first non-future day in column (avoid crowding first partial week)
        first_date = col[0]["date"]
        try:
            m_lbl = dt.date.fromisoformat(first_date).strftime("%b")
        except Exception:
            m_lbl = ""
        if m_lbl and m_lbl != last_month and w_i < 51:
            if w_i == 0 and len(weeks) > 1:
                try:
                    next_m = dt.date.fromisoformat(weeks[1][0]["date"]).strftime("%b")
                except Exception:
                    next_m = m_lbl
                if next_m != m_lbl:
                    last_month = m_lbl
                    m_lbl = ""
            if m_lbl and (cx - last_month_x) >= 40.0:
                card.draw_text(cx, y0 + 7 * pitch + 18, m_lbl, "Fragment Mono", 400, 11, MUTED)
                last_month = m_lbl
                last_month_x = cx

        col_delay = w_i * 0.175  # 53 * 0.175 = 9.275s (within 60% of 16s loop)
        for d_i, day in enumerate(col):
            cy = y0 + d_i * pitch
            cnt = day["count"]
            hcol = contrib_color(cnt, max_cnt)
            if day["date"] == busiest.get("date") and cnt == busiest.get("count"):
                busiest_pos = (cx, cy)
            if day["date"] == today_date:
                today_pos = (cx, cy)

            if day.get("future"):
                continue

            # Faint empty slot grid behind falling blocks
            cells_svg.append(
                f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cell_sz}" height="{cell_sz}" rx="4" '
                f'fill="#14161A" stroke="#1E2025" stroke-width="0.6"/>'
            )
            if static:
                cells_svg.append(
                    f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cell_sz}" height="{cell_sz}" rx="4" fill="{hcol}"/>'
                )
            else:
                # Stagger within column slightly so bottom drops first like Tetris stack
                c_delay = col_delay + (6 - d_i) * 0.015
                cells_svg.append(
                    f'<rect class="t-cell rm-show" x="{cx:.1f}" y="{cy:.1f}" width="{cell_sz}" height="{cell_sz}" rx="4" '
                    f'fill="{hcol}" style="animation-delay:{c_delay:.3f}s"/>'
                )
                if cnt > 0:
                    mask_cells.append(
                        f'<rect x="{cx:.1f}" y="{cy:.1f}" width="{cell_sz}" height="{cell_sz}" rx="4" fill="#FFFFFF"/>'
                    )

    card.add("\n".join(cells_svg))

    # Light sweep across active cells via <mask>
    if not static and mask_cells:
        card.add_def(f'<mask id="tetris-sweep-mask">{"".join(mask_cells)}</mask>')
        card.add_def(
            '<linearGradient id="tetris-sweep-grad" x1="0%" y1="0%" x2="100%" y2="0%">'
            '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0"/>'
            '<stop offset="50%" stop-color="#FFFFFF" stop-opacity="0.72"/>'
            '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>'
            "</linearGradient>"
        )
        card.add(
            '<g mask="url(#tetris-sweep-mask)" class="anim-only">'
            '<g class="tetris-sweep">'
            '<rect x="-140" y="130" width="130" height="165" fill="url(#tetris-sweep-grad)" transform="skewX(-20)"/>'
            "</g></g>"
        )

    # Today pulse highlight
    tx, ty = today_pos
    if tx > 0:
        card.add(
            f'<rect class="today-pulse" x="{tx - 2:.1f}" y="{ty - 2:.1f}" '
            f'width="{cell_sz + 4}" height="{cell_sz + 4}" rx="5" fill="none" stroke="{TANGERINE}" stroke-width="2"/>'
        )

    # Busiest day tooltip
    bx, by = busiest_pos
    tip_txt = f"Peak: {busiest['count']} on {busiest['date']}"
    tip_w = fonts.measure(tip_txt, "Fragment Mono", 400, 11) + 20
    tip_x = max(72.0, min(1244.0 - tip_w, bx + cell_sz / 2 - tip_w / 2))
    tip_y = max(96.0, by - 34.0)
    # Keep tooltip above grid if busiest is deep down, or draw crisp leader line
    tip_cls = ' class="tip-pop rm-show"' if not static else ""
    card.add(
        f'<g{tip_cls}>'
        f'<line x1="{bx + cell_sz / 2:.1f}" y1="{by:.1f}" x2="{bx + cell_sz / 2:.1f}" y2="{tip_y + 24:.1f}" '
        f'stroke="{BUTTER}" stroke-width="1.2" stroke-dasharray="2 2"/>'
        f'<rect x="{tip_x:.1f}" y="{tip_y:.1f}" width="{tip_w:.1f}" height="24" rx="7" '
        f'fill="#16181C" stroke="{BUTTER}" stroke-width="1.2"/>'
        + card.text(tip_x + tip_w / 2, tip_y + 15.5, tip_txt, "Fragment Mono", 400, 11, BUTTER, "middle")
        + "</g>"
    )

    # Gantry Crane riding overhead rail in sync with column drops
    rail_y = 78.0
    card.add(
        f'<line x1="60" y1="{rail_y}" x2="1220" y2="{rail_y}" stroke="#2D3138" stroke-width="4" stroke-linecap="round"/>'
        f'<line x1="60" y1="{rail_y}" x2="1220" y2="{rail_y}" stroke="#444954" stroke-width="1" stroke-dasharray="10 8"/>'
    )
    crane_x_end = x0 + 52 * pitch + cell_sz / 2
    crane_body = (
        f'<rect x="-15" y="{rail_y - 9:.1f}" width="30" height="16" rx="4" fill="{BUTTER}" stroke="#0F1012" stroke-width="1.2"/>'
        f'<circle cx="-7" cy="{rail_y - 1:.1f}" r="2.2" fill="#0F1012"/>'
        f'<circle cx="7" cy="{rail_y - 1:.1f}" r="2.2" fill="#0F1012"/>'
        f'<line x1="0" y1="{rail_y + 7:.1f}" x2="0" y2="{rail_y + 25:.1f}" stroke="{MUTED}" stroke-width="1.6"/>'
        f'<path d="M -8 {rail_y + 29:.1f} L -4 {rail_y + 24:.1f} L 4 {rail_y + 24:.1f} L 8 {rail_y + 29:.1f}" fill="none" stroke="{BUTTER}" stroke-width="1.8" stroke-linecap="round"/>'
        f'<rect x="-5.5" y="{rail_y + 28:.1f}" width="11" height="11" rx="2.5" fill="{TANGERINE}"/>'
    )
    if static:
        card.add(f'<g transform="translate({crane_x_end:.1f},0)">{crane_body}</g>')
    else:
        card.add(
            f'<g class="crane-g">'
            f'<animateTransform attributeName="transform" type="translate" '
            f'values="{x0 + cell_sz / 2:.1f},0; {crane_x_end:.1f},0; {crane_x_end:.1f},0; {x0 + cell_sz / 2:.1f},0" '
            f'keyTimes="0; 0.58; 0.88; 1" dur="16s" repeatCount="indefinite"/>'
            f'{crane_body}</g>'
        )
        card.add_css(
            "@keyframes tetrisCell {\n"
            "  0% { opacity: 0; transform: translateY(-70px) scale(0.9); }\n"
            "  3.5% { opacity: 1; transform: translateY(5px) scale(1.02); }\n"
            "  5.5%, 78% { opacity: 1; transform: translateY(0px) scale(1); }\n"
            "  85% { opacity: 1; transform: translateY(0px) scale(1.22); }\n"
            "  91%, 100% { opacity: 0; transform: translateY(0px) scale(0.2); }\n"
            "}\n"
            "@keyframes tetrisSweep {\n"
            "  0%, 60% { transform: translateX(0px); opacity: 0; }\n"
            "  63% { opacity: 1; }\n"
            "  74% { transform: translateX(1440px); opacity: 1; }\n"
            "  77%, 100% { transform: translateX(1440px); opacity: 0; }\n"
            "}\n"
            "@keyframes tipPop { 0%,58%{opacity:0;transform:translateY(4px)} 63%,79%{opacity:1;transform:translateY(0)} 85%,100%{opacity:0} }\n"
            "@keyframes todayPulse { 0%,100%{opacity:0.45} 50%{opacity:1} }\n"
            ".t-cell { opacity: 0; transform-box: fill-box; transform-origin: center; animation: tetrisCell 16s ease-out infinite; }\n"
            ".tetris-sweep { animation: tetrisSweep 16s ease-in-out infinite; }\n"
            ".tip-pop { animation: tipPop 16s ease-in-out infinite; }\n"
            ".today-pulse { animation: todayPulse 1.6s ease-in-out infinite; }"
        )

    return card.render()


# ---------------------------------------------------------------------------
# Card 7: Contribution Activity — Last 60 Days 3D Extruded Ribbon (1280 x 340)
# ---------------------------------------------------------------------------
def build_activity_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 340, "Contribution Activity — Last 60 Days 3D Ribbon", static=static)
    flat = [d for col in data["weeks"] for d in col if not d.get("future")]
    flat.sort(key=lambda d: d["date"])
    last60 = flat[-60:]
    if len(last60) < 60:
        last60 = [{"date": "", "count": 0}] * (60 - len(last60)) + last60

    total_60 = sum(d["count"] for d in last60)
    card_header_bar(
        card,
        "CONTRIBUTION ACTIVITY",
        f"Last 60 days · {fmt_num(total_60)} contributions",
        BUTTER,
        is_sample=data["is_sample_calendar"],
    )

    # Isometric floor grid
    x_start, x_end = 74.0, 1144.0
    floor_y = 282.0
    dx_iso, dy_iso = 68.0, -40.0  # extrusion vector into background
    max_c = max(1, max(d["count"] for d in last60))
    max_h = 152.0

    # Floor grid lines
    grid_lines = []
    for k in range(5):
        frac = k / 4.0
        gx0 = x_start + dx_iso * frac
        gy0 = floor_y + dy_iso * frac
        gx1 = x_end + dx_iso * frac
        grid_lines.append(f'<line x1="{gx0:.1f}" y1="{gy0:.1f}" x2="{gx1:.1f}" y2="{gy0:.1f}" stroke="#20232A" stroke-width="1"/>')
    for k in range(0, 60, 6):
        fx = x_start + (k / 59.0) * (x_end - x_start)
        grid_lines.append(
            f'<line x1="{fx:.1f}" y1="{floor_y:.1f}" x2="{fx + dx_iso:.1f}" y2="{floor_y + dy_iso:.1f}" '
            f'stroke="#20232A" stroke-width="1"/>'
        )
    card.add(
        f'<polygon points="{x_start:.1f},{floor_y:.1f} {x_end:.1f},{floor_y:.1f} '
        f'{x_end + dx_iso:.1f},{floor_y + dy_iso:.1f} {x_start + dx_iso:.1f},{floor_y + dy_iso:.1f}" '
        f'fill="#121418" stroke="#252931" stroke-width="1.1"/>'
        + "\n".join(grid_lines)
    )

    # Front face gradient
    card.add_def(
        f'<linearGradient id="ribbon-front" x1="0%" y1="0%" x2="0%" y2="100%">'
        f'<stop offset="0%" stop-color="{TANGERINE}" stop-opacity="0.95"/>'
        f'<stop offset="55%" stop-color="#9B4B1A" stop-opacity="0.88"/>'
        f'<stop offset="100%" stop-color="#221912" stop-opacity="0.92"/>'
        f"</linearGradient>"
    )

    pts: list[tuple[float, float, int, str]] = []
    for i, d in enumerate(last60):
        px = x_start + (i / 59.0) * (x_end - x_start)
        h = 10.0 + (d["count"] / max_c) * max_h
        py = floor_y - h
        pts.append((px, py, d["count"], d["date"]))

    # Build front face polygon
    front_poly = [f"{x_start:.1f},{floor_y:.1f}"]
    front_poly.extend(f"{px:.1f},{py:.1f}" for px, py, _, _ in pts)
    front_poly.append(f"{x_end:.1f},{floor_y:.1f}")

    # Build roof quads shaded butter (#FFD45C) to tangerine (#FF8A3D) by height
    roof_quads = []
    for i in range(len(pts) - 1):
        x0, y0, c0, _ = pts[i]
        x1, y1, c1, _ = pts[i + 1]
        avg_ratio = ((c0 + c1) * 0.5) / max_c
        # Higher = brighter butter, lower = deeper tangerine
        roof_col = lerp_color(TANGERINE, BUTTER, avg_ratio)
        quad = (
            f"{x0:.1f},{y0:.1f} "
            f"{x1:.1f},{y1:.1f} "
            f"{x1 + dx_iso:.1f},{y1 + dy_iso:.1f} "
            f"{x0 + dx_iso:.1f},{y0 + dy_iso:.1f}"
        )
        roof_quads.append(f'<polygon points="{quad}" fill="{roof_col}" stroke="{roof_col}" stroke-width="0.6"/>')

    # Right-end side cap
    lx, ly, _, _ = pts[-1]
    side_cap = (
        f'<polygon points="{lx:.1f},{ly:.1f} {lx + dx_iso:.1f},{ly + dy_iso:.1f} '
        f'{lx + dx_iso:.1f},{floor_y + dy_iso:.1f} {lx:.1f},{floor_y:.1f}" '
        f'fill="#6E3514" stroke="#2B1A10" stroke-width="0.8"/>'
    )

    ridge_path_d = "M " + " L ".join(f"{px:.1f} {py:.1f}" for px, py, _, _ in pts)
    back_ridge_d = "M " + " L ".join(f"{px + dx_iso:.1f} {py + dy_iso:.1f}" for px, py, _, _ in pts)

    # Peak day
    peak_idx = max(range(len(pts)), key=lambda i: pts[i][2])
    pk_x, pk_y, pk_c, pk_date = pts[peak_idx]
    pk_lbl = f"PEAK · {pk_c} ({pk_date[-5:] if pk_date else 'max'})"
    pk_w = fonts.measure(pk_lbl, "Fragment Mono", 400, 11) + 20
    pk_box_x = max(70.0, min(1240.0 - pk_w, pk_x + dx_iso * 0.5 - pk_w / 2))
    pk_box_y = max(58.0, pk_y + dy_iso - 34.0)

    ribbon_svg = (
        "\n".join(roof_quads)
        + side_cap
        + f'<polygon points="{" ".join(front_poly)}" fill="url(#ribbon-front)"/>'
        + f'<path d="{back_ridge_d}" fill="none" stroke="#FFF0B8" stroke-opacity="0.35" stroke-width="1"/>'
        + f'<path d="{ridge_path_d}" fill="none" stroke="#FFF4CC" stroke-width="2.2" stroke-linejoin="round"/>'
    )

    if static:
        card.add(ribbon_svg)
        card.add(f'<circle cx="{pk_x:.1f}" cy="{pk_y:.1f}" r="5.5" fill="#FFFFFF" stroke="{TANGERINE}" stroke-width="2.5"/>')
    else:
        card.add(f'<g class="ribbon-rise" style="transform-origin:640px {floor_y:.1f}px">{ribbon_svg}</g>')
        # Glowing dot riding the ridge via animateMotion
        card.add(
            '<g class="ridge-rider">'
            f'<circle cx="0" cy="0" r="8" fill="{BUTTER}" opacity="0.28"/>'
            f'<circle cx="0" cy="0" r="4.5" fill="#FFFFFF" stroke="{TANGERINE}" stroke-width="2"/>'
            f'<animateMotion dur="7.5s" repeatCount="indefinite" path="{ridge_path_d}"/>'
            "</g>"
        )
        card.add_css(
            "@keyframes ribbonRise { 0%{transform:scaleY(0.05);opacity:0.5} 100%{transform:scaleY(1);opacity:1} }\n"
            "@keyframes riderFade { 0%,12%{opacity:0} 20%,100%{opacity:1} }\n"
            "@keyframes peakFade { 0%,55%{opacity:0;transform:translateY(4px)} 95%,100%{opacity:1;transform:translateY(0)} }\n"
            ".ribbon-rise { animation: ribbonRise 1.4s cubic-bezier(0.22,1,0.36,1) both; }\n"
            ".ridge-rider { animation: riderFade 1.8s ease-out both; }\n"
            ".peak-tag { animation: peakFade 1.5s ease-out both; }"
        )

    # Peak tag
    peak_cls = ' class="peak-tag rm-show"' if not static else ""
    card.add(
        f'<g{peak_cls}>'
        f'<line x1="{pk_x:.1f}" y1="{pk_y:.1f}" x2="{pk_box_x + pk_w / 2:.1f}" y2="{pk_box_y + 24:.1f}" '
        f'stroke="{BUTTER}" stroke-width="1.2" stroke-dasharray="3 2"/>'
        f'<rect x="{pk_box_x:.1f}" y="{pk_box_y:.1f}" width="{pk_w:.1f}" height="24" rx="7" '
        f'fill="#16181C" stroke="{BUTTER}" stroke-width="1.2"/>'
        + card.text(pk_box_x + pk_w / 2, pk_box_y + 15.5, pk_lbl, "Fragment Mono", 400, 11, BUTTER, "middle")
        + "</g>"
    )

    # X-axis date ticks
    for idx in (0, 19, 39, 59):
        px, _, _, dstr = pts[idx]
        lbl = dstr[5:] if dstr else f"D{idx+1}"
        card.draw_text(px, floor_y + 24, lbl, "Fragment Mono", 400, 10.5, MUTED, "middle")

    return card.render()


# ---------------------------------------------------------------------------
# Card 8: Trophy Cabinet — 7 Auto-Ranked 3D Metal Trophies (1280 x 350)
# ---------------------------------------------------------------------------
def build_trophies_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 350, "Trophy Cabinet — 7 Auto-Ranked 3D Trophies", static=static)
    card_header_bar(card, "TROPHY CABINET", "auto-ranked 3D metal milestones", TANGERINE, is_sample=data["is_sample_stats"])

    specs = [
        ("Commits", data["commits"], (100, 400, 1000)),
        ("Stars", data["stars"], (10, 40, 120)),
        ("PRs", data["prs"], (10, 35, 80)),
        ("Repos", data["repos"], (10, 20, 40)),
        ("Followers", data["followers"], (5, 25, 100)),
        ("Issues", data["issues"], (10, 25, 60)),
        ("Years", data["years"], (1.0, 2.5, 5.0)),
    ]

    # Cylindrical metallic gradients (gold, silver, bronze) that slide horizontally like a turntable
    metal_pal = {
        "GOLD": ("#FFF3B8", "#FFD45C", "#B87514", "#6B4108", "#FFF7D6"),
        "SILVER": ("#FFFFFF", "#D8DCE2", "#8E95A2", "#4B515B", "#F3F5F8"),
        "BRONZE": ("#FFD1B3", "#E08B55", "#944A20", "#4F230B", "#FFE4D1"),
    }
    for m_key, (c0, c1, c2, c3, c4) in metal_pal.items():
        if static:
            card.add_def(
                f'<linearGradient id="metal-{m_key}" x1="0%" y1="0%" x2="100%" y2="0%">'
                f'<stop offset="0%" stop-color="{c2}"/>'
                f'<stop offset="28%" stop-color="{c0}"/>'
                f'<stop offset="52%" stop-color="{c1}"/>'
                f'<stop offset="82%" stop-color="{c3}"/>'
                f'<stop offset="100%" stop-color="{c2}"/>'
                "</linearGradient>"
            )
        else:
            card.add_def(
                f'<linearGradient id="metal-{m_key}" x1="-100%" y1="0%" x2="100%" y2="0%" spreadMethod="repeat">'
                f'<stop offset="0%" stop-color="{c2}"/>'
                f'<stop offset="25%" stop-color="{c0}"/>'
                f'<stop offset="48%" stop-color="{c1}"/>'
                f'<stop offset="76%" stop-color="{c3}"/>'
                f'<stop offset="100%" stop-color="{c2}"/>'
                f'<animate attributeName="x1" values="-100%;100%" dur="4.2s" repeatCount="indefinite"/>'
                f'<animate attributeName="x2" values="100%;300%" dur="4.2s" repeatCount="indefinite"/>'
                "</linearGradient>"
            )

    card.add_def(
        '<linearGradient id="spotlight" x1="0%" y1="0%" x2="0%" y2="100%">'
        '<stop offset="0%" stop-color="#FFF2CC" stop-opacity="0.16"/>'
        '<stop offset="70%" stop-color="#FFD45C" stop-opacity="0.04"/>'
        '<stop offset="100%" stop-color="#0F1012" stop-opacity="0"/>'
        "</linearGradient>"
    )
    card.add_def(
        '<linearGradient id="pedestal" x1="0%" y1="0%" x2="100%" y2="0%">'
        '<stop offset="0%" stop-color="#1A1D22"/>'
        '<stop offset="35%" stop-color="#2B3038"/>'
        '<stop offset="75%" stop-color="#17191E"/>'
        '<stop offset="100%" stop-color="#111317"/>'
        "</linearGradient>"
    )

    for idx, (label, val, (t_brz, t_slv, t_gld)) in enumerate(specs):
        cx = 118.0 + idx * 174.0
        if val >= t_gld:
            rank, next_t, prev_t, r_col = "GOLD", t_gld, t_slv, BUTTER
            prog = 1.0
        elif val >= t_slv:
            rank, next_t, prev_t, r_col = "SILVER", t_gld, t_slv, "#D8DCE2"
            prog = (val - t_slv) / max(1e-6, t_gld - t_slv)
        else:
            rank, next_t, prev_t, r_col = "BRONZE", t_slv, 0.0, TANGERINE
            prog = min(1.0, val / max(1e-6, t_slv))

        prog = max(0.08, min(1.0, prog))
        short_rank = {"GOLD": "GLD", "SILVER": "SLV", "BRONZE": "BRZ"}[rank]

        # Overhead spotlight cone
        card.add(
            f'<polygon points="{cx - 18:.1f},74 {cx + 18:.1f},74 {cx + 64:.1f},252 {cx - 64:.1f},252" fill="url(#spotlight)"/>'
            f'<ellipse cx="{cx:.1f}" cy="74" rx="18" ry="3.5" fill="#FFF2CC" opacity="0.28"/>'
        )

        # 3D Pedestal
        py = 240.0
        card.add(
            f'<path d="M {cx - 44:.1f} {py:.1f} L {cx + 44:.1f} {py:.1f} L {cx + 44:.1f} {py + 22:.1f} '
            f'A 44 10 0 0 1 {cx - 44:.1f} {py + 22:.1f} Z" fill="url(#pedestal)"/>'
            f'<ellipse cx="{cx:.1f}" cy="{py:.1f}" rx="44" ry="10" fill="#2A2E37" stroke="#3B414D" stroke-width="1"/>'
            f'<ellipse cx="{cx:.1f}" cy="{py:.1f}" rx="28" ry="5.5" fill="#0F1012" opacity="0.45"/>'
        )

        # Floating 3D Metal Trophy Cup
        ty = 148.0
        grad_id = f"url(#metal-{rank})"
        trophy_svg = (
            f'<path d="M -28 -26 C -42 -26, -42 -2, -25 2" fill="none" stroke="{grad_id}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<path d="M 28 -26 C 42 -26, 42 -2, 25 2" fill="none" stroke="{grad_id}" stroke-width="4.5" stroke-linecap="round"/>'
            f'<path d="M -27 -34 L 27 -34 C 27 8, 12 22, 5 26 L 5 46 L 18 52 L -18 52 L -5 46 L -5 26 C -12 22, -27 8, -27 -34 Z" '
            f'fill="{grad_id}" stroke="#0F1012" stroke-opacity="0.35" stroke-width="1"/>'
            f'<ellipse cx="0" cy="-34" rx="27" ry="6" fill="{metal_pal[rank][4]}" stroke="#0F1012" stroke-opacity="0.25" stroke-width="0.8"/>'
            f'<rect x="-22" y="52" width="44" height="9" rx="3" fill="{grad_id}"/>'
            # Engraved rank seal on cup
            f'<circle cx="0" cy="-10" r="14" fill="#0F1012" fill-opacity="0.24" stroke="#FFFFFF" stroke-opacity="0.35" stroke-width="1"/>'
            + card.text(0, -5.5, short_rank, "Bricolage Grotesque", 800, 11.5, "#171108", "middle")
        )
        if static:
            card.add(f'<g transform="translate({cx:.1f},{ty:.1f})">{trophy_svg}</g>')
        else:
            card.add(
                f'<g transform="translate({cx:.1f},{ty:.1f})">'
                f'<g class="trophy-float" style="animation-delay:{idx * 0.35:.2f}s">{trophy_svg}</g></g>'
            )

        # Value, Label & Progress Bar
        val_txt = f"{val:.1f}y" if label == "Years" else fmt_num(val)
        card.draw_text(cx, 286, val_txt, "Bricolage Grotesque", 800, 19, TEXT, "middle")
        card.draw_text(cx, 305, f"{label.upper()} · {rank}", "Fragment Mono", 400, 10, r_col, "middle", 0.6)
        bw = 112.0
        card.add(
            f'<rect x="{cx - bw / 2:.1f}" y="316" width="{bw}" height="6" rx="3" fill="#1C1E22"/>'
            f'<rect x="{cx - bw / 2:.1f}" y="316" width="{bw * prog:.1f}" height="6" rx="3" fill="{r_col}"/>'
        )

    if not static:
        card.add_css(
            "@keyframes trophyFloat { 0%,100%{transform:translateY(0px)} 50%{transform:translateY(-7px)} }\n"
            ".trophy-float { animation: trophyFloat 3.4s ease-in-out infinite; }"
        )
    return card.render()


# ---------------------------------------------------------------------------
# Card 9: GitHub Achievements — Hexagon Badges with Original Glyphs (1280 x 305)
# ---------------------------------------------------------------------------
def achievement_glyph(name: str, col: str) -> str:
    n = name.lower()
    if "shark" in n:
        return (
            f'<path d="M -20 12 C -12 -14, 10 -22, 18 -20 C 12 -6, 12 4, 22 12 Z" fill="{col}"/>'
            f'<path d="M -22 14 L 22 14" stroke="#0F1012" stroke-width="2.5" stroke-linecap="round"/>'
            f'<circle cx="-5" cy="4" r="2.2" fill="#0F1012"/>'
        )
    if "quick" in n:
        return (
            f'<circle cx="0" cy="2" r="18" fill="none" stroke="{col}" stroke-width="2.5"/>'
            f'<path d="M 3 -14 L -8 2 L 1 2 L -4 17 L 11 0 L 1 0 Z" fill="{col}"/>'
        )
    if "yolo" in n:
        return (
            f'<path d="M 0 -22 C 11 -10, 11 8, 4 16 L -4 16 C -11 8, -11 -10, 0 -22 Z" fill="{col}"/>'
            f'<circle cx="0" cy="-4" r="4" fill="#0F1012"/>'
            f'<path d="M -8 10 L -15 18 L -5 16 M 8 10 L 15 18 L 5 16" fill="{col}"/>'
        )
    if "brain" in n or "galaxy" in n:
        return (
            f'<ellipse cx="0" cy="0" rx="20" ry="9" transform="rotate(-28)" fill="none" stroke="{col}" stroke-width="2"/>'
            f'<ellipse cx="0" cy="0" rx="20" ry="9" transform="rotate(28)" fill="none" stroke="{col}" stroke-width="2"/>'
            f'<circle cx="0" cy="0" r="7" fill="{col}"/>'
            f'<circle cx="15" cy="-9" r="3" fill="{BUTTER}"/>'
        )
    if "pair" in n:
        return (
            f'<circle cx="-10" cy="-6" r="7" fill="{col}"/>'
            f'<circle cx="10" cy="-6" r="7" fill="{BUTTER}"/>'
            f'<path d="M -20 14 C -20 4, -2 4, -2 14 M 2 14 C 2 4, 20 4, 20 14" fill="none" stroke="{col}" stroke-width="3" stroke-linecap="round"/>'
        )
    if "star" in n:
        return (
            f'<path d="M 0 -20 L 5.5 -6 L 20 -5 L 8.5 4.5 L 12 19 L 0 11 L -12 19 L -8.5 4.5 L -20 -5 L -5.5 -6 Z" fill="{col}"/>'
        )
    if "arctic" in n:
        return (
            f'<path d="M 0 -19 V 19 M -16.5 -9.5 L 16.5 9.5 M -16.5 9.5 L 16.5 -9.5" stroke="{col}" stroke-width="2.6" stroke-linecap="round"/>'
            f'<circle cx="0" cy="0" r="5" fill="#0F1012" stroke="{col}" stroke-width="2"/>'
        )
    return (
        f'<path d="M 0 -17 L 14 -3 L 0 17 L -14 -3 Z" fill="{col}"/>'
    )


def build_achievements_card(fonts: FontEngine, data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 305, "GitHub Achievements — Hexagon Badges", static=static)
    achs = data["achievements"][:6]
    card_header_bar(
        card,
        "GITHUB ACHIEVEMENTS",
        "unlocked profile badges & tiers" if not data["is_sample_achievements"] else "preview — no public achievements unlocked yet",
        BLUSH,
        is_sample=data["is_sample_achievements"],
        sample_label="SAMPLE PREVIEW",
    )

    accents = [TANGERINE, BUTTER, SAGE, BLUSH, TANGERINE, SAGE]
    count = len(achs)
    span = 1140.0
    step = span / max(1, count)
    x_start = 70.0 + step / 2.0

    # Pointy-top hexagon helper
    def hex_pts(r: float) -> str:
        pts = []
        for k in range(6):
            ang = math.radians(60 * k - 90)
            pts.append(f"{r * math.cos(ang):.1f},{r * math.sin(ang):.1f}")
        return " ".join(pts)

    outer_h = hex_pts(58.0)
    inner_h = hex_pts(50.0)

    for idx, item in enumerate(achs):
        cx = x_start + idx * step
        cy = 166.0
        col = accents[idx % len(accents)]
        tier = item.get("tier", "x1")

        badge_body = (
            f'<polygon points="{outer_h}" fill="#171A1F" stroke="{col}" stroke-width="2.4"/>'
            f'<polygon points="{inner_h}" fill="#111317" stroke="{col}" stroke-opacity="0.32" stroke-width="1.2"/>'
            + achievement_glyph(item["name"], col)
        )
        if tier and tier != "x1":
            badge_body += (
                f'<rect x="20" y="24" width="32" height="22" rx="11" fill="{col}" stroke="#0F1012" stroke-width="2"/>'
                + card.text(36, 39, tier, "Fragment Mono", 400, 11.5, "#0F1012", "middle")
            )

        if static:
            card.add(f'<g transform="translate({cx:.1f},{cy:.1f})">{badge_body}</g>')
        else:
            card.add(
                f'<g transform="translate({cx:.1f},{cy:.1f})">'
                f'<g class="ach-hex" style="animation-delay:{idx * 0.55:.2f}s">{badge_body}</g></g>'
            )

        lbl = fonts.truncate(item["name"], "Bricolage Grotesque", 700, 13.5, step - 16)
        card.draw_text(cx, 254, lbl, "Bricolage Grotesque", 700, 13.5, TEXT, "middle")
        card.draw_text(cx, 273, f"TIER {tier.upper()}", "Fragment Mono", 400, 10.5, MUTED, "middle")

    if not static:
        card.add_css(
            "@keyframes hexFlip {\n"
            "  0%, 32% { transform: scaleX(1) rotate(0deg); opacity: 1; }\n"
            "  40% { transform: scaleX(0.08) rotate(-8deg); opacity: 0.85; }\n"
            "  48%, 100% { transform: scaleX(1) rotate(0deg); opacity: 1; }\n"
            "}\n"
            ".ach-hex { animation: hexFlip 8s ease-in-out infinite; }"
        )
    return card.render()


# ---------------------------------------------------------------------------
# Card 10: Competitive Programming — 4 Solid-Colour Cards (1280 x 310)
# ---------------------------------------------------------------------------
def build_competitive_card(fonts: FontEngine, icons: dict[str, dict[str, str]], static: bool) -> str:
    card = SvgCard(fonts, 1280, 310, "Competitive Programming Platforms", static=static)
    card_header_bar(card, "COMPETITIVE PROGRAMMING", "DSA, contests & problem solving", BUTTER)

    platforms = [
        {
            "name": "LeetCode",
            "slug": "leetcode",
            "handle": "@pradeepdhass",
            "stat": "DSA & Contests",
            "sub": "Arrays · Graphs · DP · Trees",
            "prog": 0.78,
            "bg": TANGERINE,
            "url": "https://leetcode.com/u/pradeepdhass/",
        },
        {
            "name": "CodeChef",
            "slug": "codechef",
            "handle": "@pradeepdhass",
            "stat": "Rated Contests",
            "sub": "Starters & Long Challenges",
            "prog": 0.68,
            "bg": BLUSH,
            "url": "https://www.codechef.com/",
        },
        {
            "name": "GeeksforGeeks",
            "slug": "geeksforgeeks",
            "handle": "@pradeepdhass",
            "stat": "POTD & Practice",
            "sub": "Algorithms & CS Core",
            "prog": 0.74,
            "bg": SAGE,
            "url": "https://www.geeksforgeeks.org/",
        },
        {
            "name": "HackerRank",
            "slug": "hackerrank",
            "handle": "@pradeepdhass",
            "stat": "Problem Solving",
            "sub": "SQL · C++ · JavaScript",
            "prog": 0.82,
            "bg": BUTTER,
            "url": "https://www.hackerrank.com/",
        },
    ]

    card.add_def(
        '<linearGradient id="cp-shine" x1="0%" y1="0%" x2="100%" y2="0%">'
        '<stop offset="0%" stop-color="#FFFFFF" stop-opacity="0"/>'
        '<stop offset="50%" stop-color="#FFFFFF" stop-opacity="0.32"/>'
        '<stop offset="100%" stop-color="#FFFFFF" stop-opacity="0"/>'
        "</linearGradient>"
    )

    cw, ch, gap = 288.0, 196.0, 20.0
    x0, y0 = 34.0, 82.0

    for idx, p in enumerate(platforms):
        px = x0 + idx * (cw + gap)
        clip_id = f"cp-clip-{idx}"
        card.add_def(f'<clipPath id="{clip_id}"><rect x="{px:.1f}" y="{y0:.1f}" width="{cw}" height="{ch}" rx="15"/></clipPath>')

        inner = [
            f'<rect x="{px:.1f}" y="{y0:.1f}" width="{cw}" height="{ch}" rx="15" fill="{p["bg"]}"/>',
            f'<g clip-path="url(#{clip_id})">',
            # Big faded logo watermark
            f'<g transform="rotate(-14 {px + cw - 34:.1f} {y0 + ch - 34:.1f})">'
            + icon_path_el(icons, p["slug"], px + cw - 112, y0 + ch - 112, 132, fill="#0F1012", opacity=0.12)
            + "</g>",
        ]
        if not static:
            inner.append(
                f'<g class="cp-shine-g anim-only" style="animation-delay:{idx * 1.1:.1f}s">'
                f'<rect x="{px - 110:.1f}" y="{y0 - 20:.1f}" width="90" height="{ch + 40}" fill="url(#cp-shine)" transform="skewX(-20)"/>'
                "</g>"
            )
        inner.append("</g>")

        # Foreground dark content
        inner.append(
            f'<rect x="{px + 20:.1f}" y="{y0 + 18:.1f}" width="36" height="36" rx="10" fill="#0F1012" fill-opacity="0.12"/>'
            + icon_path_el(icons, p["slug"], px + 28, y0 + 26, 20, fill="#0F1012")
            + card.text(px + 66, y0 + 35, p["name"], "Bricolage Grotesque", 800, 18, "#0F1012")
            + card.text(px + 66, y0 + 52, p["handle"], "Fragment Mono", 400, 11.5, "#0F1012", opacity=0.72)
            + card.text(px + 20, y0 + 102, p["stat"], "Bricolage Grotesque", 800, 21, "#0F1012")
            + card.text(px + 20, y0 + 126, p["sub"], "Bricolage Grotesque", 500, 13, "#0F1012", opacity=0.78)
            # Progress bar at bottom
            + f'<rect x="{px + 20:.1f}" y="{y0 + ch - 34:.1f}" width="{cw - 40}" height="8" rx="4" fill="#0F1012" fill-opacity="0.18"/>'
            + f'<rect x="{px + 20:.1f}" y="{y0 + ch - 34:.1f}" width="{(cw - 40) * p["prog"]:.1f}" height="8" rx="4" fill="#0F1012"/>'
            + card.text(px + cw - 20, y0 + ch - 42, f"{int(p['prog'] * 100)}%", "Fragment Mono", 400, 11, "#0F1012", "end", opacity=0.8)
        )

        cls = f' class="cp-float" style="animation-delay:{idx * 0.45:.2f}s"' if not static else ""
        card.add(
            f'<a href="{xml_esc(p["url"])}" target="_blank">'
            f'<g{cls}>{"".join(inner)}</g></a>'
        )

    if not static:
        card.add_css(
            "@keyframes cpFloat { 0%,100%{transform:translateY(0px)} 50%{transform:translateY(-5px)} }\n"
            "@keyframes cpShine { 0%,60%{transform:translateX(0px)} 85%,100%{transform:translateX(460px)} }\n"
            ".cp-float { animation: cpFloat 4.2s ease-in-out infinite; }\n"
            ".cp-shine-g { animation: cpShine 5.5s ease-in-out infinite; }"
        )
    return card.render()


# ---------------------------------------------------------------------------
# Card 11: Featured Projects — 4 Pinned-Repo Style Cards (1280 x 380)
# ---------------------------------------------------------------------------
def build_projects_card(fonts: FontEngine, icons: dict[str, dict[str, str]], data: dict[str, Any], static: bool) -> str:
    card = SvgCard(fonts, 1280, 380, "Featured Projects — Pinned Repositories", static=static)
    card_header_bar(card, "FEATURED PROJECTS", "pinned repositories & full-stack builds", SAGE)

    bg_colors = [TANGERINE, BLUSH, SAGE, BUTTER]
    projects = data["projects"][:4]
    cw, ch = 598.0, 134.0
    gx, gy = 20.0, 18.0
    x0, y0 = 32.0, 74.0

    for idx, proj in enumerate(projects):
        col_i = idx % 2
        row_i = idx // 2
        px = x0 + col_i * (cw + gx)
        py = y0 + row_i * (ch + gy)
        bg = bg_colors[idx % len(bg_colors)]

        name = fonts.truncate(proj["name"], "Bricolage Grotesque", 800, 19, 390.0)
        lines = fonts.wrap_lines(proj["desc"], "Bricolage Grotesque", 500, 13.5, cw - 44, max_lines=2)

        # Public chip
        pub_w = fonts.measure("Public", "Fragment Mono", 400, 11) + 18
        pub_x = px + cw - 20 - pub_w

        # Language pill
        lang = proj["lang"]
        lang_w = fonts.measure(lang, "Fragment Mono", 400, 11.5) + 28

        parts = [
            f'<rect x="{px:.1f}" y="{py:.1f}" width="{cw}" height="{ch}" rx="14" fill="{bg}"/>',
            # Repo book icon
            f'<g transform="translate({px + 20:.1f},{py + 21:.1f})">'
            f'<path d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5v-9zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8V1.5z" fill="#0F1012"/>'
            f"</g>",
            card.text(px + 42, py + 34, name, "Bricolage Grotesque", 800, 19, "#0F1012"),
            # Public chip
            f'<rect x="{pub_x:.1f}" y="{py + 17:.1f}" width="{pub_w:.1f}" height="22" rx="11" '
            f'fill="#0F1012" fill-opacity="0.12" stroke="#0F1012" stroke-opacity="0.35" stroke-width="1"/>',
            card.text(pub_x + pub_w / 2, py + 31.5, "Public", "Fragment Mono", 400, 11, "#0F1012", "middle"),
        ]
        for l_i, line in enumerate(lines):
            parts.append(card.text(px + 20, py + 62 + l_i * 19, line, "Bricolage Grotesque", 500, 13.5, "#0F1012", opacity=0.86))

        # Bottom bar: language pill + tech-logo chips
        by = py + ch - 36
        parts.append(
            f'<rect x="{px + 20:.1f}" y="{by:.1f}" width="{lang_w:.1f}" height="24" rx="12" fill="#0F1012"/>'
            f'<circle cx="{px + 33:.1f}" cy="{by + 12:.1f}" r="4" fill="{bg}"/>'
            + card.text(px + 43, by + 16, lang, "Fragment Mono", 400, 11.5, "#F3EEE6")
        )
        chip_x = px + 20 + lang_w + 10
        for t_slug in proj.get("tech", [])[:4]:
            if t_slug not in icons:
                continue
            parts.append(
                f'<rect x="{chip_x:.1f}" y="{by:.1f}" width="26" height="24" rx="8" fill="#0F1012" fill-opacity="0.15"/>'
                + icon_path_el(icons, t_slug, chip_x + 5.5, by + 4.5, 15, fill="#0F1012")
            )
            chip_x += 32.0

        card.add(f'<a href="{xml_esc(proj["url"])}" target="_blank">{"".join(parts)}</a>')

    return card.render()


# ---------------------------------------------------------------------------
# Card 12: 7 Link Buttons (170 x 58 each) + Monospace Footer (1280 x 92)
# ---------------------------------------------------------------------------
LINK_BUTTONS = [
    {"id": "github", "label": "GitHub", "slug": "github", "accent": TANGERINE, "url": "https://github.com/Pradeepdhass"},
    {"id": "linkedin", "label": "LinkedIn", "slug": "linkedin", "accent": BUTTER, "url": "https://www.linkedin.com/in/rpradeepdhass/"},
    {"id": "leetcode", "label": "LeetCode", "slug": "leetcode", "accent": TANGERINE, "url": "https://leetcode.com/u/pradeepdhass/"},
    {"id": "email", "label": "Email", "slug": "gmail", "accent": BLUSH, "url": "mailto:pradeepdhassr@gmail.com"},
    {"id": "codechef", "label": "CodeChef", "slug": "codechef", "accent": BUTTER, "url": "https://www.codechef.com/"},
    {"id": "gfg", "label": "GFG", "slug": "geeksforgeeks", "accent": SAGE, "url": "https://www.geeksforgeeks.org/"},
    {"id": "portfolio", "label": "Portfolio", "slug": "netlify", "accent": SAGE, "url": "https://pradeepdhassportfolio.netlify.app/"},
]


def build_link_button(fonts: FontEngine, icons: dict[str, dict[str, str]], btn: dict[str, str], static: bool) -> str:
    w, h = 170, 58
    card = SvgCard(fonts, w, h, f"Link — {btn['label']}", static=static, radius=14)
    acc = btn["accent"]
    card.add_def(
        f'<filter id="glow-{btn["id"]}" x="-30%" y="-80%" width="160%" height="260%">'
        '<feGaussianBlur stdDeviation="3.2" result="blur"/>'
        '<feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>'
        "</filter>"
    )

    label_w = fonts.measure(btn["label"], "Bricolage Grotesque", 700, 15.5)
    total_w = 20 + 9 + label_w
    start_x = (w - total_w) / 2.0

    content = (
        icon_path_el(icons, btn["slug"], start_x, 16, 20, fill=TEXT)
        + card.text(start_x + 29, 32, btn["label"], "Bricolage Grotesque", 700, 15.5, TEXT)
        + f'<rect class="btn-glow" x="24" y="48" width="{w - 48}" height="3" rx="1.5" fill="{acc}" filter="url(#glow-{btn["id"]})"/>'
    )
    card.add(f'<a href="{xml_esc(btn["url"])}" target="_blank">{content}</a>')
    if not static:
        card.add_css(
            "@keyframes glowPulse { 0%,100%{opacity:0.62} 50%{opacity:1} }\n"
            ".btn-glow { animation: glowPulse 2.6s ease-in-out infinite; }"
        )
    return card.render()


def build_footer_card(fonts: FontEngine, static: bool) -> str:
    card = SvgCard(fonts, 1280, 92, "Profile Footer", static=static)
    msg = "Thanks for stopping by — let's build something that scales."
    size = 18.0
    tw = fonts.measure(msg, "Fragment Mono", 400, size)
    char_w = fonts.mono_char_width(size)
    nchars = len(msg)
    exact_w = nchars * char_w
    sx = (1280.0 - exact_w - 16.0) / 2.0
    sy = 52.0

    if static:
        card.draw_text(sx, sy, msg, "Fragment Mono", 400, size, TEXT)
        card.add(f'<rect x="{sx + tw + 6:.1f}" y="{sy - 15:.1f}" width="10" height="19" rx="2" fill="{TANGERINE}"/>')
    else:
        card.register_text(msg, "Fragment Mono", 400)
        card.add_def(
            f'<clipPath id="ftr-clip"><rect class="ftr-mask" x="{sx:.1f}" y="22" width="0" height="44"/></clipPath>'
        )
        card.add(
            f'<g clip-path="url(#ftr-clip)" class="ftr-group rm-show">'
            + card.text(sx, sy, msg, "Fragment Mono", 400, size, TEXT)
            + "</g>"
            f'<rect class="ftr-cur anim-only" x="{sx:.1f}" y="{sy - 15:.1f}" width="10" height="19" rx="2" fill="{TANGERINE}"/>'
            # Reduced motion static fallback
            '<g class="ftr-rm" style="opacity:0">'
            + card.text(sx, sy, msg, "Fragment Mono", 400, size, TEXT)
            + "</g>"
        )
        card.add_css(
            f"@keyframes ftrType {{ 0%,5%{{width:0px}} 48%,85%{{width:{exact_w + 2:.1f}px}} 95%,100%{{width:0px}} }}\n"
            f"@keyframes ftrCur {{ 0%,5%{{transform:translateX(0px)}} 48%,85%{{transform:translateX({exact_w + 4:.1f}px)}} 95%,100%{{transform:translateX(0px)}} }}\n"
            f"@keyframes ftrBlink {{ 0%,49%{{opacity:1}} 50%,100%{{opacity:0.15}} }}\n"
            f".ftr-mask {{ animation: ftrType 11s steps({nchars}, end) infinite; }}\n"
            f".ftr-cur {{ animation: ftrCur 11s steps({nchars}, end) infinite, ftrBlink 0.75s steps(2, start) infinite; }}\n"
            f"@media (prefers-reduced-motion: reduce) {{ .ftr-rm {{ opacity: 1 !important; }} .ftr-group {{ display: none !important; }} }}"
        )
    return card.render()


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------
def main() -> None:
    static = os.environ.get("STATIC", "0") == "1" or "--static" in sys.argv
    CARDS_DIR.mkdir(parents=True, exist_ok=True)

    fonts = FontEngine()
    icons = load_icons()
    data = fetch_github_data(USERNAME)

    outputs: list[tuple[str, str]] = [
        ("01-header.svg", build_header_card(fonts, icons, data, static)),
        ("02-about.svg", build_about_card(fonts, data, static)),
        ("03-tech-stack.svg", build_tech_stack_card(fonts, icons, static)),
        ("04a-stats.svg", build_stats_card(fonts, data, static)),
        ("04b-languages.svg", build_languages_card(fonts, data, static)),
        ("05-streak.svg", build_streak_card(fonts, data, static)),
        ("06-tetris.svg", build_tetris_card(fonts, data, static)),
        ("07-activity.svg", build_activity_card(fonts, data, static)),
        ("08-trophies.svg", build_trophies_card(fonts, data, static)),
        ("09-achievements.svg", build_achievements_card(fonts, data, static)),
        ("10-competitive.svg", build_competitive_card(fonts, icons, static)),
        ("11-projects.svg", build_projects_card(fonts, icons, data, static)),
    ]

    for btn in LINK_BUTTONS:
        outputs.append((f"12-link-{btn['id']}.svg", build_link_button(fonts, icons, btn, static)))

    outputs.append(("13-footer.svg", build_footer_card(fonts, static)))

    for fname, svg_text in outputs:
        out_path = CARDS_DIR / fname
        out_path.write_text(svg_text, encoding="utf-8")
        print(f"Wrote {out_path.relative_to(ROOT_DIR)} ({len(svg_text):,} bytes)")

    mode_str = "STATIC=1 (final frame)" if static else "ANIMATED"
    print(f"Done: generated {len(outputs)} SVG cards in {mode_str} mode.")
    if data["is_sample_stats"] or data["is_sample_calendar"] or data["is_sample_achievements"]:
        print("Note: some sections used clearly labelled sample fallback data (set GITHUB_TOKEN for live GraphQL).")


if __name__ == "__main__":
    main()
