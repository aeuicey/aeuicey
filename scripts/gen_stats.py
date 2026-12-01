#!/usr/bin/env python3
"""Generate the animated SVG cards used by the aeuicey/aeuicey profile README.

Data comes from the GitHub GraphQL API (falling back to REST + a public
contributions API), so every number on the profile is live rather than
hand-written.

Design rule: the static attribute values are always the *final* state, and
animation only pulls elements in from a hidden state. A renderer that does not
run animations therefore still shows a complete card (no blank images).

Usage:
    GITHUB_TOKEN=... python scripts/gen_stats.py

.github/workflows/profile.yml runs this daily and commits the regenerated files.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

LOGIN = "aeuicey"
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
README_PATH = ROOT / "README.md"
README_MARKER_START = "<!-- recent:start -->"
README_MARKER_END = "<!-- recent:end -->"

TZ = dt.timezone(dt.timedelta(hours=8))

# Palette — soft pink, defined once so every card matches.
PINK = "#F472B6"
ROSE = "#FB7185"
DEEP = "#DB2777"
LILAC = "#C084FC"
INK = "#4B5563"
MUTED = "#6B7280"
FAINT = "#F9A8D4"
LINE = "#F9C5D5"
FONT = "'PingFang SC','Hiragino Sans GB','Microsoft YaHei','Segoe UI',Verdana,sans-serif"

FALLBACK_LANG_COLORS = {
    "JavaScript": "#F1E05A",
    "TypeScript": "#3178C6",
    "Python": "#3572A5",
    "Java": "#B07219",
    "HTML": "#E34C26",
    "CSS": "#563D7C",
    "C#": "#178600",
    "C++": "#F34B7D",
    "Vue": "#41B883",
    "Lua": "#000080",
    "Swift": "#F05138",
    "Kotlin": "#A97BFF",
    "Dart": "#00B4AB",
    "Shell": "#89E051",
    "Go": "#00ADD8",
    "Rust": "#DEA584",
    "PHP": "#4F5D95",
    "Ruby": "#701516",
    "Stylus": "#ff6347",
    "Jupyter Notebook": "#DA5B0B",
    "Batchfile": "#C1F12E",
    "PowerShell": "#012456",
    "SCSS": "#C6538C",
    "Svelte": "#FF3E00",
    "Astro": "#FF5A03",
}


# --------------------------------------------------------------------------- #
# GitHub API
# --------------------------------------------------------------------------- #

QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    createdAt
    followers { totalCount }
    following { totalCount }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      totalCount
      nodes {
        name
        description
        url
        stargazerCount
        forkCount
        isFork
        isArchived
        pushedAt
        primaryLanguage { name color }
        languages(first: 12, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def http_json(url: str, token: str | None = None, payload: dict | None = None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "aeuicey-profile-card-generator",
    }
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def gql(token: str) -> dict:
    res = http_json(
        "https://api.github.com/graphql",
        token,
        {"query": QUERY, "variables": {"login": LOGIN}},
    )
    if "errors" in res:
        raise RuntimeError(f"GraphQL errors: {res['errors']}")
    return res["data"]


def rest_user(token: str) -> dict:
    return http_json(f"https://api.github.com/users/{LOGIN}", token)


def rest_repos(token: str) -> list[dict]:
    out: list[dict] = []
    for page in range(1, 3):
        batch = http_json(
            f"https://api.github.com/users/{LOGIN}/repos"
            f"?per_page=100&page={page}&type=owner&sort=pushed",
            token,
        )
        if not batch:
            break
        out.extend(batch)
        if len(batch) < 100:
            break
    return out


def rest_languages(token: str, repo: dict) -> list[dict]:
    if repo.get("fork"):
        return []
    data = http_json(repo["languages_url"], token)
    return [{"name": name, "size": size, "color": None} for name, size in data.items()]


def public_contributions() -> dict:
    """Public fallback for the contribution calendar (no auth required)."""
    data = http_json(f"https://github-contributions-api.jogruber.de/v4/{LOGIN}?y=last")
    days = [
        {"date": c["date"], "count": int(c["count"])} for c in data["contributions"]
    ]
    return {"total": int(data["total"]["lastYear"]), "days": days}


def collect(token: str) -> dict:
    try:
        g = gql(token)
        user = g["user"]
        cal = user["contributionsCollection"]["contributionCalendar"]
        days = [
            {"date": d["date"], "count": d["contributionCount"]}
            for week in cal["weeks"]
            for d in week["contributionDays"]
        ]
        repos = user["repositories"]["nodes"]
        result = {
            "login": user["login"],
            "followers": user["followers"]["totalCount"],
            "following": user["following"]["totalCount"],
            "repos": user["repositories"]["totalCount"],
            "created_at": user["createdAt"],
            "repos_data": repos,
            "contrib": {"total": cal["totalContributions"], "days": days},
        }
    except Exception as exc:  # pragma: no cover - network fallback
        print(f"! GraphQL failed ({exc}); falling back to REST", file=sys.stderr)
        user = rest_user(token)
        repos = rest_repos(token)
        nodes = []
        for repo in repos:
            edges = rest_languages(token, repo)
            nodes.append(
                {
                    "name": repo["name"],
                    "description": repo.get("description"),
                    "url": repo["html_url"],
                    "stargazerCount": repo["stargazers_count"],
                    "forkCount": repo["forks_count"],
                    "isFork": repo["fork"],
                    "isArchived": repo["archived"],
                    "pushedAt": repo["pushed_at"],
                    "primaryLanguage": (
                        {"name": repo["language"], "color": None}
                        if repo.get("language")
                        else None
                    ),
                    "languages": {
                        "edges": [
                            {"size": e["size"], "node": {"name": e["name"], "color": None}}
                            for e in edges
                        ]
                    },
                }
            )
        result = {
            "login": user["login"],
            "followers": user["followers"],
            "following": user["following"],
            "repos": user["public_repos"],
            "created_at": user["created_at"],
            "repos_data": nodes,
            "contrib": None,
        }

    if not result["contrib"]:
        try:
            result["contrib"] = public_contributions()
        except Exception as exc:  # pragma: no cover
            print(f"! contribution calendar unavailable ({exc})", file=sys.stderr)

    result["stars"] = sum(r["stargazerCount"] for r in result["repos_data"])
    result["forks"] = sum(r["forkCount"] for r in result["repos_data"])
    result["since"] = result["created_at"][:7].replace("-", ".")
    result["langs"], result["lang_repos"] = language_share(result["repos_data"])
    if result["contrib"]:
        counts = {d["date"]: d["count"] for d in result["contrib"]["days"]}
        dates = sorted(counts)
        current, longest = streaks(counts, dates)
        result["contrib_total"] = result["contrib"]["total"]
        result["streak_now"] = current
        result["streak_best"] = longest
    else:
        result["contrib_total"] = None
        result["streak_now"] = None
        result["streak_best"] = None
    return result


def language_share(repos: list[dict]):
    """Share of repositories by their primary language.

    Byte counts are dominated by a single vendored HTML dump, which makes the
    chart unreadable (HTML >90%), so the card counts repositories instead.
    """
    counts: dict[str, int] = {}
    colors: dict[str, str] = {}
    covered = 0
    for repo in repos:
        if repo.get("isFork") or repo.get("isArchived"):
            continue
        primary = repo.get("primaryLanguage")
        if not primary or not primary.get("name"):
            continue
        covered += 1
        name = primary["name"]
        counts[name] = counts.get(name, 0) + 1
        color = primary.get("color")
        if color and name not in colors:
            colors[name] = color
    total = covered or 1
    ranked = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
    langs = [
        {
            "name": name,
            "pct": count / total * 100,
            "color": colors.get(name) or FALLBACK_LANG_COLORS.get(name, "#9CA3AF"),
        }
        for name, count in ranked
    ]
    return langs, covered


def streaks(counts: dict[str, int], dates: list[str]):
    longest = run = 0
    for day in dates:
        run = run + 1 if counts.get(day, 0) > 0 else 0
        longest = max(longest, run)
    idx = len(dates) - 1
    if idx >= 0 and counts.get(dates[idx], 0) == 0:
        idx -= 1  # today may simply not have a commit yet
    current = 0
    while idx >= 0 and counts.get(dates[idx], 0) > 0:
        current += 1
        idx -= 1
    return current, longest


# --------------------------------------------------------------------------- #
# SVG helpers
# --------------------------------------------------------------------------- #

NARROW = set("iljIt.,:;'!|()[]")
CJK_START = 0x2E80


def text_w(text: str, size: float, bold: bool = False) -> float:
    total = 0.0
    for ch in text:
        code = ord(ch)
        if code > CJK_START:
            total += size * 1.02
        elif ch in NARROW:
            total += size * 0.31
        elif ch == " ":
            total += size * 0.30
        elif ch.isupper() or ch.isdigit():
            total += size * 0.63
        else:
            total += size * 0.545
    return total * (1.03 if bold else 1.0)


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def fmt(n) -> str:
    if n is None:
        return "—"
    return f"{n:,}"


def chip(x: float, y: float, label: str, size: float = 12.5) -> tuple[str, float]:
    pad = 13.0
    w = text_w(label, size) + pad * 2
    svg = (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="30" rx="15" '
        f'fill="#FFFFFF" fill-opacity="0.72" stroke="{LINE}" stroke-width="1"/>'
        f'<text x="{x + w / 2:.1f}" y="{y + 19.6:.1f}" font-family="{FONT}" '
        f'font-size="{size}" fill="{DEEP}" text-anchor="middle">{esc(label)}</text>'
    )
    return svg, w


def write_text_lf(path: pathlib.Path, text: str) -> None:
    """Always write LF so the repo does not churn on CRLF/LF differences."""
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def card_defs(prefix: str, stops: tuple[str, str, str] = ("#FFF9FC", "#FFF1F8", "#FFE7F2")) -> str:
    a, b, c = stops
    return f"""  <defs>
    <linearGradient id="{prefix}-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{a}"/>
      <stop offset="0.6" stop-color="{b}"/>
      <stop offset="1" stop-color="{c}"/>
    </linearGradient>
    <linearGradient id="{prefix}-accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{PINK}"/>
      <stop offset="1" stop-color="{ROSE}"/>
    </linearGradient>
  </defs>"""


def styles(extra: str = "") -> str:
    return f"""<style>
    .spin {{ animation: spin 44s linear infinite; }}
    @keyframes spin {{ to {{ transform: rotate(360deg); }} }}
    .pulse {{ animation: pulse 2.6s ease-in-out infinite; }}
    @keyframes pulse {{ 50% {{ opacity: .35; }} }}
    @media (prefers-reduced-motion: reduce) {{
      .spin, .pulse {{ animation: none !important; }}
    }}
    {extra}
  </style>"""


def fade_in(delay: float, dy: float = 9, dur: float = 0.55) -> str:
    """Entrance animation for a <g> without a transform attribute.

    Uses SMIL rather than CSS so the resting state *is* the finished state: a
    renderer that ignores or freezes animation still shows the full card.
    """
    return (
        f'<animate attributeName="opacity" from="0" to="1" begin="{delay:.2f}s" '
        f'dur="{dur:.2f}s" fill="freeze"/>'
        f'<animateTransform attributeName="transform" type="translate" from="0 {dy}" to="0 0" '
        f'begin="{delay:.2f}s" dur="{dur:.2f}s" fill="freeze"/>'
    )


def divider(width: float, y: float, delay: float = 0.1) -> str:
    return (
        f'<line x1="26" y1="{y}" x2="{26 + width}" y2="{y}" stroke="{LINE}" '
        f'stroke-width="1.4" stroke-linecap="round" '
        f'stroke-dasharray="{width}" stroke-dashoffset="{width}">'
        f'<animate attributeName="stroke-dashoffset" from="{width}" to="0" '
        f'dur=".9s" begin="{delay}s" fill="freeze" calcMode="spline" '
        f'keyTimes="0;1" keySplines="0.25 0.1 0.25 1"/></line>'
    )


# --------------------------------------------------------------------------- #
# Cards
# --------------------------------------------------------------------------- #


def render_hero(d: dict) -> str:
    w, h = 1000, 260
    sub = "工程管理在读 · SERN 全栈 · 坐标南京"
    sub_size = 18.5
    sub_w = text_w(sub, sub_size, True) * 0.98

    chips = [
        f"📦 {d['repos']} 个公开仓库",
        f"⭐ {fmt(d['stars'])} stars",
        f"💗 {d['followers']} followers",
        f"🌱 {fmt(d['contrib_total'])} 次贡献",
    ]
    cx = 64.0
    chip_parts = []
    for label in chips:
        part, chip_w = chip(cx, 194, label)
        chip_parts.append(part)
        cx += chip_w + 10

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="aeuicey — 工程管理在读，SERN 全栈开发者，坐标南京">
  <defs>
    <linearGradient id="h-bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#FFF9FC"/>
      <stop offset="0.55" stop-color="#FFF1F8"/>
      <stop offset="1" stop-color="#FFE6F1"/>
    </linearGradient>
    <linearGradient id="h-name" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="{DEEP}"/>
      <stop offset="0.45" stop-color="{ROSE}"/>
      <stop offset="1" stop-color="{LILAC}"/>
      <animate attributeName="x1" values="-0.3;1;2.3" dur="7s" repeatCount="indefinite"/>
      <animate attributeName="x2" values="0.7;2;3.3" dur="7s" repeatCount="indefinite"/>
    </linearGradient>
    <linearGradient id="h-shine" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0" stop-color="#FFFFFF" stop-opacity="0"/>
      <stop offset="0.5" stop-color="#FFFFFF" stop-opacity="0.5"/>
      <stop offset="1" stop-color="#FFFFFF" stop-opacity="0"/>
    </linearGradient>
    <filter id="h-blur" x="-50%" y="-50%" width="200%" height="200%">
      <feGaussianBlur stdDeviation="46"/>
    </filter>
    <clipPath id="h-card">
      <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="22"/>
    </clipPath>
    <clipPath id="h-type">
      <rect x="63" y="146" width="{sub_w + 4:.1f}" height="30">
        <animate attributeName="width" from="0" to="{sub_w + 4:.1f}" dur="1.6s"
                 begin=".75s" fill="freeze" calcMode="spline" keyTimes="0;1"
                 keySplines="0.35 0 0.25 1"/>
      </rect>
    </clipPath>
  </defs>
{styles()}
  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="22" fill="url(#h-bg)" stroke="{LINE}" stroke-width="2"/>

  <g clip-path="url(#h-card)">
    <g filter="url(#h-blur)" opacity="0.8">
      <circle cx="866" cy="34" r="122" fill="#FBCFE8">
        <animate attributeName="cx" values="866;830;866" dur="16s" repeatCount="indefinite"/>
        <animate attributeName="cy" values="34;62;34" dur="16s" repeatCount="indefinite"/>
      </circle>
      <circle cx="286" cy="266" r="128" fill="#E9D5FF" opacity="0.6">
        <animate attributeName="cx" values="286;338;286" dur="21s" repeatCount="indefinite"/>
      </circle>
      <circle cx="640" cy="-44" r="88" fill="#FECDD3" opacity="0.5">
        <animate attributeName="cx" values="640;598;640" dur="13s" repeatCount="indefinite"/>
      </circle>
    </g>

    <g opacity="0.55">
      <polygon points="-240,-40 40,-40 170,300 -110,300" fill="url(#h-shine)">
        <animateTransform attributeName="transform" type="translate"
          from="-340 0" to="1340 0" dur="9.5s" repeatCount="indefinite"/>
      </polygon>
    </g>

    <text x="64" y="66" font-family="{FONT}" font-size="12" letter-spacing="3.4" fill="{DEEP}" opacity="0.85">✦ HELLO, TRAVELER</text>

    <text x="62" y="132" font-family="{FONT}" font-size="56" font-weight="700" letter-spacing="-1.2" fill="url(#h-name)">aeuicey</text>
    <text x="{64 + text_w('aeuicey', 56, True) + 16:.1f}" y="124" font-family="{FONT}" font-size="34">🌸</text>

    <g clip-path="url(#h-type)">
      <text x="64" y="168" font-family="{FONT}" font-size="{sub_size}" fill="{MUTED}" font-weight="600" letter-spacing="0.3">{esc(sub)}</text>
    </g>
    <rect x="64" y="152" width="2.4" height="18" rx="1.2" fill="{PINK}">
      <animate attributeName="x" from="64" to="{64 + sub_w:.1f}" dur="1.6s" begin=".75s" fill="freeze"/>
      <animate attributeName="opacity" values="1;1;1;1;0;1;1;0;1" dur="2.1s" begin="2.2s" repeatCount="indefinite"/>
    </rect>

    {''.join(chip_parts)}

    <g transform="translate(828 126)">
      <circle r="42" fill="#FFFFFF" fill-opacity="0.55"/>
      <circle r="97" fill="none" stroke="{LINE}" stroke-width="1.4" stroke-dasharray="3 8" opacity="0.95">
        <animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="46s" repeatCount="indefinite"/>
      </circle>
      <circle r="69" fill="none" stroke="#F9C5D5" stroke-width="1.1" opacity="0.8">
        <animateTransform attributeName="transform" type="rotate" from="360" to="0" dur="34s" repeatCount="indefinite"/>
      </circle>

      <g>
        <animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="16s" repeatCount="indefinite"/>
        <circle cx="0" cy="-97" r="4.4" fill="{PINK}">
          <animate attributeName="opacity" values="1;.35;1" dur="3.4s" repeatCount="indefinite"/>
        </circle>
      </g>
      <g>
        <animateTransform attributeName="transform" type="rotate" from="360" to="0" dur="24s" repeatCount="indefinite"/>
        <circle cx="69" cy="0" r="3.6" fill="{ROSE}" opacity="0.8"/>
      </g>
      <g>
        <animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="10s" repeatCount="indefinite"/>
        <circle cx="0" cy="-118" r="2.2" fill="{DEEP}" opacity="0.55"/>
      </g>

      <text x="0" y="2" font-family="{FONT}" font-size="40" text-anchor="middle" dominant-baseline="central">🌸</text>

      <text x="70" y="-66" font-family="{FONT}" font-size="15" fill="{DEEP}">✦
        <animate attributeName="opacity" values="0.15;0.9;0.15" dur="3.2s" repeatCount="indefinite"/>
      </text>
      <text x="-88" y="46" font-family="{FONT}" font-size="10" fill="{PINK}">✦
        <animate attributeName="opacity" values="0.85;0.2;0.85" dur="4.1s" repeatCount="indefinite"/>
      </text>
    </g>

    <rect x="1" y="1" width="{w - 2}" height="3.2" fill="url(#h-name)" opacity="0.85"/>
  </g>

  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="22" fill="none" stroke="{LINE}" stroke-width="2"/>
</svg>
"""


def render_stats(d: dict) -> str:
    w, h = 495, 240
    items = [
        ("📦 公开仓库", fmt(d["repos"])),
        ("⭐ 获得 Stars", fmt(d["stars"])),
        ("🍴 被 Fork", fmt(d["forks"])),
        ("💗 Followers", fmt(d["followers"])),
        ("🫶 Following", fmt(d["following"])),
        ("🌱 近一年贡献", fmt(d["contrib_total"])),
        ("🔥 当前连续", f"{d['streak_now']} 天" if d["streak_now"] is not None else "—"),
        ("🏆 最长连续", f"{d['streak_best']} 天" if d["streak_best"] is not None else "—"),
    ]
    rows = [86, 119, 152, 185]
    body = []
    for i, (label, value) in enumerate(items):
        col = i // 4
        row = i % 4
        x_label = 26 if col == 0 else 262
        x_value = 232 if col == 0 else 469
        y = rows[row]
        body.append(
            f"<g>{fade_in(0.08 + i * 0.075)}"
            f'<text x="{x_label}" y="{y}" font-family="{FONT}" font-size="12.5" fill="{MUTED}">{esc(label)}</text>'
            f'<text x="{x_value}" y="{y}" font-family="{FONT}" font-size="15.5" font-weight="700" '
            f'fill="{DEEP}" text-anchor="end">{esc(value)}</text>'
            f"</g>"
        )

    # 只保留日期：这样每天一次的重绘才会改动文件，普通 push 触发的重跑不会凭空产生提交
    updated = dt.datetime.now(TZ).strftime("%Y-%m-%d")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="GitHub 数据：{esc(fmt(d['repos']))} 个仓库，{esc(fmt(d['stars']))} 个 star">
{styles()}
{card_defs("s")}
  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="16" fill="url(#s-bg)" stroke="{LINE}" stroke-width="2"/>

  <text x="26" y="37" font-family="{FONT}" font-size="17" font-weight="700" fill="{DEEP}">🌸 GitHub 数据</text>
  <text x="469" y="36" font-family="{FONT}" font-size="9.5" fill="{FAINT}" text-anchor="end">每日自动刷新</text>
  {divider(443, 51)}

  {''.join(body)}

  <circle cx="30" cy="213" r="2.6" fill="{PINK}" class="pulse"/>
  <text x="40" y="216" font-family="{FONT}" font-size="9.5" fill="{FAINT}">{updated} 更新 · 数据来自 GitHub API</text>
  <text x="469" y="216" font-family="{FONT}" font-size="9.5" fill="{FAINT}" text-anchor="end">since {esc(d['since'])}</text>
</svg>
"""


def render_langs(d: dict) -> str:
    w, h = 495, 240
    top = d["langs"][:5]
    rows = [84, 112, 140, 168, 196]
    bar_x, bar_max = 118, 278
    body = []
    for i, lang in enumerate(top):
        y = rows[i]
        pct = lang["pct"]
        width = max(3.0, bar_max * pct / 100)
        label = lang["name"]
        if text_w(label, 12) > 70:
            label = label[:11] + "…"
        delay = 0.18 + i * 0.12
        body.append(
            f'<circle cx="29" cy="{y - 4}" r="4.2" fill="{lang["color"]}"/>'
            f'<text x="41" y="{y}" font-family="{FONT}" font-size="12" fill="{INK}">{esc(label)}</text>'
            f'<rect x="{bar_x}" y="{y - 9}" width="{bar_max}" height="10" rx="5" fill="#FCE7F3"/>'
            f'<rect x="{bar_x}" y="{y - 9}" width="{width:.1f}" height="10" rx="5" fill="{lang["color"]}">'
            f'<animate attributeName="width" from="0" to="{width:.1f}" begin="{delay:.2f}s" dur=".95s" '
            f'fill="freeze" calcMode="spline" keyTimes="0;1" keySplines="0.25 0.1 0.25 1"/></rect>'
            f'<text x="469" y="{y}" font-family="{FONT}" font-size="12" font-weight="700" '
            f'fill="{DEEP}" text-anchor="end">{pct:.1f}%</text>'
        )

    others = [l["name"] for l in d["langs"][5:9]]
    footer = f"{d['lang_repos']} 个仓库 · 共 {len(d['langs'])} 种语言" + (
        f" · 还有 {' · '.join(others)}" if others else ""
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="最常用语言：{esc(', '.join(f'{l["name"]} {l["pct"]:.0f}%' for l in top))}">
{styles()}
{card_defs("l")}
  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="16" fill="url(#l-bg)" stroke="{LINE}" stroke-width="2"/>

  <text x="26" y="37" font-family="{FONT}" font-size="17" font-weight="700" fill="{DEEP}">🧁 常用语言</text>
  <text x="469" y="36" font-family="{FONT}" font-size="9.5" fill="{FAINT}" text-anchor="end">按仓库主力语言</text>
  {divider(443, 51)}

  {''.join(body)}

  <text x="26" y="226" font-family="{FONT}" font-size="9.5" fill="{FAINT}">{esc(footer)}</text>
</svg>
"""


def render_activity(d: dict) -> str | None:
    if not d.get("contrib"):
        return None
    w, h = 900, 200
    counts = {day["date"]: day["count"] for day in d["contrib"]["days"]}
    dates = sorted(counts)
    first = dt.date.fromisoformat(dates[0])
    last = dt.date.fromisoformat(dates[-1])
    start = first - dt.timedelta(days=(first.weekday() + 1) % 7)
    end = last + dt.timedelta(days=(6 - last.weekday()) % 7)
    cols = ((end - start).days + 1) // 7

    cell, pitch = 11.0, 14.5
    x0, y0 = 30.0, 74.0

    def level(n: int) -> int:
        if n <= 0:
            return 0
        if n <= 2:
            return 1
        if n <= 5:
            return 2
        if n <= 9:
            return 3
        return 4

    shades = ["#FCE7F3", "#FBCFE8", "#F9A8D4", "#F472B6", "#DB2777"]

    cells = []
    candidates: list[tuple[int, str]] = []
    prev_month = None
    for col in range(cols):
        week_start = start + dt.timedelta(days=col * 7)
        if prev_month is None or week_start.month != prev_month:
            candidates.append((col, week_start.strftime("%m月")))
        prev_month = week_start.month
    # A 4-character label is wider than one week column: drop the earlier of
    # any two labels that would collide, so the newest month keeps its label.
    months: list[tuple[int, str]] = []
    for index, (col, label) in enumerate(candidates):
        nxt = candidates[index + 1][0] if index + 1 < len(candidates) else None
        if nxt is not None and nxt - col < 3:
            continue
        months.append((col, label))

    for col in range(cols):
        week_start = start + dt.timedelta(days=col * 7)
        for row in range(7):
            day = week_start + dt.timedelta(days=row)
            if day > last:
                continue
            n = counts.get(day.isoformat(), 0)
            x = x0 + col * pitch
            y = y0 + row * pitch
            cells.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{cell}" height="{cell}" rx="2.6" '
                f'fill="{shades[level(n)]}"/>'
            )

    month_svg = "".join(
        f'<text x="{x0 + col * pitch:.1f}" y="60" font-family="{FONT}" font-size="9.5" fill="#9CA3AF">{label}</text>'
        for col, label in months
        if col < cols - 2
    )

    weekday_svg = "".join(
        f'<text x="{x0 - 8:.1f}" y="{y0 + row * pitch + 9.2:.1f}" font-family="{FONT}" '
        f'font-size="9" fill="#9CA3AF" text-anchor="end">{label}</text>'
        for row, label in ((1, "一"), (3, "三"), (5, "五"))
    )

    legend_x = 900 - 26 - 5 * 15 - 26
    legend_svg = "".join(
        f'<rect x="{legend_x + i * 15:.1f}" y="181" width="11" height="11" rx="2.6" fill="{shades[i]}"/>'
        for i in range(5)
    )

    total = d.get("contrib_total") or 0
    best = d.get("streak_best")
    best_svg = (
        f'<text x="872" y="34" font-family="{FONT}" font-size="10" fill="{FAINT}" text-anchor="end">'
        f"最长连续 {best} 天</text>"
        if best
        else ""
    )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="近一年 GitHub 贡献热力图，共 {total} 次贡献">
{styles()}
{card_defs("a", ("#FFFDFE", "#FFF7FB", "#FFF0F7"))}
  <rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="16" fill="url(#a-bg)" stroke="{LINE}" stroke-width="2"/>

  <text x="28" y="36" font-family="{FONT}" font-size="17" font-weight="700" fill="{DEEP}">📅 近一年贡献
    <tspan font-size="13" font-weight="400" fill="{MUTED}">  ·  {total} 次</tspan>
  </text>
  {best_svg}
  {divider(844, 48)}

  {month_svg}
  {weekday_svg}
  {''.join(cells)}

  <text x="26" y="191" font-family="{FONT}" font-size="9" fill="{FAINT}">{start.strftime('%Y.%m')} – {last.strftime('%Y.%m')}</text>
  <text x="{legend_x - 8:.1f}" y="191" font-family="{FONT}" font-size="9" fill="#9CA3AF" text-anchor="end">少</text>
  {legend_svg}
  <text x="883" y="191" font-family="{FONT}" font-size="9" fill="#9CA3AF" text-anchor="end">多</text>
</svg>
"""


# --------------------------------------------------------------------------- #
# README "recently working on" block
# --------------------------------------------------------------------------- #


def update_readme(d: dict) -> None:
    """Refresh the centered "recently working on" list between the README markers."""
    if not README_PATH.exists():
        return
    picked = []
    for repo in d["repos_data"]:
        if repo["isFork"] or repo["isArchived"]:
            continue
        if repo["name"].lower() == LOGIN.lower():
            continue
        if not repo.get("description"):
            continue
        picked.append(repo)
        if len(picked) == 3:
            break
    if not picked:
        return

    lines = []
    for repo in picked:
        desc = " ".join(repo["description"].split())
        desc = desc.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if len(desc) > 34:
            desc = desc[:33].rstrip(" 、，,。·—-") + "…"
        lang = (repo.get("primaryLanguage") or {}).get("name") or ""
        tag = f" <code>{lang}</code>" if lang else ""
        lines.append(f'  <a href="{repo["url"]}"><b>{repo["name"]}</b></a>{tag} — {desc}')

    body = "<br>\n".join(lines)
    replacement = (
        f"{README_MARKER_START}\n\n"
        f'<p align="center">\n{body}\n</p>\n\n'
        f"{README_MARKER_END}"
    )
    text = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        re.escape(README_MARKER_START) + r".*?" + re.escape(README_MARKER_END), re.S
    )
    write_text_lf(README_PATH, pattern.sub(lambda _: replacement, text))


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print("! GITHUB_TOKEN / GH_TOKEN is required", file=sys.stderr)
        return 1

    data = collect(token)
    ASSETS.mkdir(exist_ok=True)

    write_text_lf(ASSETS / "hero.svg", render_hero(data))
    write_text_lf(ASSETS / "stats.svg", render_stats(data))
    write_text_lf(ASSETS / "langs.svg", render_langs(data))

    activity = render_activity(data)
    if activity:
        write_text_lf(ASSETS / "activity.svg", activity)
    else:
        print("! skipping activity.svg (no contribution data)", file=sys.stderr)

    update_readme(data)

    print(
        f"ok: {data['repos']} repos, {data['stars']} stars, "
        f"{data['followers']} followers, {data['contrib_total']} contributions, "
        f"streak {data['streak_now']}/{data['streak_best']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
