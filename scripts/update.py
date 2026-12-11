#!/usr/bin/env python3
"""
Profile builder for github.com/SidhaarthShree07

  python scripts/update.py            fetch GitHub + Kaggle, then render
  python scripts/update.py --offline  render from data/*.json only

Fetching is best-effort: if a source fails, the last good data in data/ is kept
and the cards are rendered from it, so the profile never breaks.

Needs: Python 3.9+, Pillow.  Env: GH_TOKEN (optional but recommended).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import http.cookiejar
import json
import math
import os
import re
import sys
import textwrap
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ASSETS = ROOT / "assets"
FONT_BOLD = ROOT / "scripts" / "fonts" / "DejaVuSansMono-Bold.ttf"
FONT_REG = ROOT / "scripts" / "fonts" / "DejaVuSansMono.ttf"

# ── palette ────────────────────────────────────────────────────────────────
BG = "#0e0e0d"
PANEL = "#121211"
EDGE = "#232321"
FG = "#ecebe6"
MID = "#b9b8b2"
DIM = "#7d7c77"
FAINT = "#3b3b38"
GHOST = "#1b1b1a"
BRONZE = "#b08d57"
MONO = "ui-monospace,'SF Mono','JetBrains Mono',Menlo,Consolas,'Liberation Mono','DejaVu Sans Mono',monospace"

BASE_CSS = f"""
text{{font-family:{MONO};fill:{FG};}}
.dim{{fill:{DIM}}} .mid{{fill:{MID}}} .faint{{fill:{FAINT}}}
.t11{{font-size:11px;letter-spacing:1.6px}} .t13{{font-size:13px;letter-spacing:1.8px}}
.t15{{font-size:15px;letter-spacing:1.2px}} .t18{{font-size:18px;letter-spacing:1px}}
.in{{animation:in .7s ease-out both}}
@keyframes in{{from{{opacity:0}}to{{opacity:1}}}}
.wave{{animation:wave 3.4s ease-in-out infinite both}}
@keyframes wave{{0%,100%{{opacity:.22}}50%{{opacity:1}}}}
.blink{{animation:blink 2.4s steps(1) infinite}}
@keyframes blink{{0%,100%{{opacity:1}}50%{{opacity:.15}}}}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}
"""


# ── small helpers ──────────────────────────────────────────────────────────
def esc(s) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def f1(v: float) -> str:
    s = f"{v:.1f}"
    return s[:-2] if s.endswith(".0") else s


def num(n) -> str:
    return f"{int(n):,}" if n is not None else "—"


def load(name: str, default=None):
    p = DATA / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def save(name: str, obj) -> None:
    (DATA / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def svg_doc(w: int, h: int, body: str, css: str = "", title: str = "") -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            f'width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}">'
            f"<title>{esc(title)}</title><style>{BASE_CSS}{css}</style>"
            f'<rect width="{w}" height="{h}" rx="14" fill="{BG}"/>'
            f'<rect x=".5" y=".5" width="{w-1}" height="{h-1}" rx="13.5" fill="none" stroke="{EDGE}"/>'
            f"{body}</svg>\n")


def text(x, y, s, cls="t13", anchor="start", extra="") -> str:
    a = "" if anchor == "start" else f' text-anchor="{anchor}"'
    return f'<text x="{f1(x)}" y="{f1(y)}" class="{cls}"{a}{extra}>{esc(s)}</text>'


# ── dot-matrix type ────────────────────────────────────────────────────────
_font_cache: dict = {}


def _font(path: Path, size: int):
    key = (str(path), size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(str(path), size)
    return _font_cache[key]


def dot_text(s: str, cap: float, pitch: float, bold: bool = True, rmax: float | None = None,
             slash_zero: bool = False):
    """Rasterise text and resample it on a square dot grid.
    Returns (dots[(x, y, r)], width, height) with (0,0) at the top-left of the caps."""
    path = FONT_BOLD if bold else FONT_REG
    size = int(cap / 0.73)  # DejaVu cap height ≈ 0.73 em
    f = _font(path, size)
    l, t, r, b = f.getbbox(s)
    img = Image.new("L", (r - l + 4, b - t + 4), 0)
    drw = ImageDraw.Draw(img)
    drw.text((2 - l, 2 - t), s, font=f, fill=255)
    if slash_zero:
        stroke = max(2, int(size * (0.13 if bold else 0.085)))
        for k, ch in enumerate(s):
            if ch != "0":
                continue
            x0 = 2 - l + f.getlength(s[:k])
            zl, zt, zr, zb = f.getbbox("0")
            bx0, by0, bx1, by1 = x0 + zl, 2 - t + zt, x0 + zr, 2 - t + zb
            # clear the counter, then draw a diagonal slash
            pad = stroke * 1.05
            drw.ellipse((bx0 + pad, by0 + pad, bx1 - pad, by1 - pad), fill=0)
            drw.line((bx0 + pad * 0.9, by1 - pad * 1.25, bx1 - pad * 0.9, by0 + pad * 1.25), fill=255, width=stroke)
    W, H = img.size
    px = img.load()
    rmax = rmax or pitch * 0.42
    dots = []
    rows, cols = int(H / pitch) + 1, int(W / pitch) + 1
    for j in range(rows):
        for i in range(cols):
            x0, y0 = int(i * pitch), int(j * pitch)
            x1, y1 = min(W, int((i + 1) * pitch)), min(H, int((j + 1) * pitch))
            if x1 <= x0 or y1 <= y0:
                continue
            tot = sum(px[x, y] for x in range(x0, x1) for y in range(y0, y1))
            cov = tot / (255 * (x1 - x0) * (y1 - y0))
            if cov > 0.18:
                dots.append((i * pitch + pitch / 2, j * pitch + pitch / 2, rmax * min(1, cov * 1.25) ** 0.6))
    return dots, cols * pitch, rows * pitch


def dots_svg(dots, ox, oy, fill=FG, col_groups: float | None = None, cls="in", delay0=0.0, step=0.012):
    """Emit dots. With col_groups, dots are grouped in vertical strips that fade in left→right."""
    if not col_groups:
        return f'<g fill="{fill}">' + "".join(
            f'<circle cx="{f1(ox+x)}" cy="{f1(oy+y)}" r="{f1(r)}"/>' for x, y, r in dots) + "</g>"
    strips: dict[int, list] = {}
    for d in dots:
        strips.setdefault(int(d[0] // col_groups), []).append(d)
    out = [f'<g fill="{fill}">']
    for k in sorted(strips):
        out.append(f'<g class="{cls}" style="animation-delay:{delay0 + k*step:.3f}s">')
        out += [f'<circle cx="{f1(ox+x)}" cy="{f1(oy+y)}" r="{f1(r)}"/>' for x, y, r in strips[k]]
        out.append("</g>")
    out.append("</g>")
    return "".join(out)


def scan_band(clip_id: str, x0, x1, y, h, w=46, dur=7.0, begin=0.0, vertical=True) -> str:
    """clipPath whose rect sweeps across x0→x1; use with <use> to brighten a band."""
    return (f'<clipPath id="{clip_id}"><rect x="{f1(x0-w)}" y="{f1(y)}" width="{w}" height="{f1(h)}">'
            f'<animate attributeName="x" values="{f1(x0-w)};{f1(x1)}" dur="{dur}s" begin="{begin}s" '
            f'repeatCount="indefinite"/></rect></clipPath>')


# ── HTTP ───────────────────────────────────────────────────────────────────
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


def http_json(url, body=None, headers=None, opener=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, **(headers or {})})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with (opener or urllib.request.build_opener()).open(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


# ── GitHub ─────────────────────────────────────────────────────────────────
GQL = """
query($login:String!){ user(login:$login){
  followers{ totalCount }
  pinnedItems(first:6, types:REPOSITORY){ nodes{ ... on Repository{
    name nameWithOwner description url stargazerCount owner{ login } primaryLanguage{ name } } } }
  repositories(ownerAffiliations:OWNER, isFork:false, privacy:PUBLIC, first:100,
               orderBy:{field:PUSHED_AT, direction:DESC}){
    totalCount
    nodes{ name description url stargazerCount primaryLanguage{ name }
           languages(first:10, orderBy:{field:SIZE, direction:DESC}){ edges{ size node{ name } } } }
  }
  contributionsCollection{ contributionCalendar{ totalContributions
    weeks{ contributionDays{ date contributionCount contributionLevel } } } }
}}"""
LEVEL = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


def fetch_github(cfg) -> None:
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("· github: no token, keeping cached data")
        return
    try:
        res = http_json("https://api.github.com/graphql",
                        {"query": GQL, "variables": {"login": cfg["github_user"]}},
                        {"Authorization": f"bearer {token}"})
        u = res["data"]["user"]
    except Exception as e:  # noqa: BLE001
        print(f"! github fetch failed ({e}); keeping cached data")
        return
    ignore = set(cfg.get("ignore_languages", []))
    langs: dict[str, int] = {}
    repos = {}
    for n in u["repositories"]["nodes"]:
        for e in n["languages"]["edges"]:
            if e["node"]["name"] not in ignore:
                langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
        repos[n["name"]] = {"description": n["description"] or "", "url": n["url"],
                            "language": (n["primaryLanguage"] or {}).get("name", ""),
                            "stars": n["stargazerCount"]}
    pinned = [{"repo": n["name"], "owner": n["owner"]["login"], "url": n["url"],
               "description": n["description"] or "", "stars": n["stargazerCount"],
               "language": (n["primaryLanguage"] or {}).get("name", "")}
              for n in u["pinnedItems"]["nodes"] if n]
    cal = u["contributionsCollection"]["contributionCalendar"]
    days = [{"date": d["date"], "count": d["contributionCount"], "level": LEVEL.get(d["contributionLevel"], 0)}
            for w in cal["weeks"] for d in w["contributionDays"]]
    save("github.json", {
        "source": "github graphql", "updated": dt.date.today().isoformat(), "user": cfg["github_user"],
        "followers": u["followers"]["totalCount"], "public_repos": u["repositories"]["totalCount"],
        "source_repos": u["repositories"]["totalCount"], "stars": sum(r["stars"] for r in repos.values()),
        "contributions_year": cal["totalContributions"],
        "languages": [{"name": k, "weight": v} for k, v in sorted(langs.items(), key=lambda kv: -kv[1])],
        "language_basis": "bytes", "calendar": days, "repos": repos, "pinned": pinned})
    print("· github: updated")


# ── Kaggle (public profile endpoints used by kaggle.com itself) ────────────
def parse_kaggle_text(text: str) -> dict:
    """Pull the headline numbers out of the visible text of a kaggle.com/<user> page."""
    out: dict = {}
    m = re.search(r"(Notebooks|Competitions|Datasets|Discussion)\s+(Novice|Contributor|Expert|Master|Grandmaster)", text)
    if m:
        out["category"], out["tier"] = m.group(1).upper(), m.group(2).upper()
    m = re.search(r"([\d,]+)\s+of\s+([\d,]+)", text)
    if m:
        out["rankCurrent"], out["rankOutOf"] = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
    m = re.search(r"([\d,]+)\s+highest ever", text)
    if m:
        out["rankHighest"] = int(m.group(1).replace(",", ""))
    for key, label in (("followers", "Followers"), ("totalKernels", "Code"), ("totalDatasets", "Datasets")):
        m = re.search(label + r"\s*\((\d+)\)", text)
        if m:
            out[key] = int(m.group(1))
    return out


def fetch_kaggle_page(cfg, old: dict) -> bool:
    """Fallback: open the public profile in a headless browser and read what a visitor sees."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("· playwright not installed; keeping cached kaggle data")
        return False
    user = cfg["kaggle_user"]
    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch()
            pg = br.new_page()
            pg.goto(f"https://www.kaggle.com/{user}", wait_until="networkidle", timeout=60000)
            pg.wait_for_selector("text=Pinned Work", timeout=30000)
            text = pg.inner_text("body")
            pins = pg.eval_on_selector_all(
                f'a[href^="/code/{user}/"]',
                "els => els.map(a => ({href: a.getAttribute('href'), text: a.innerText}))")
            br.close()
    except Exception as e:  # noqa: BLE001
        print(f"! kaggle page read failed ({e}); keeping cached data")
        return False
    got = parse_kaggle_text(text)
    if not got.get("rankCurrent"):
        print("! kaggle page not recognised; keeping cached data")
        return False
    medals = {p["url"]: p.get("medal") for p in old.get("pins", [])}
    new = dict(old)
    new.update({"source": "kaggle.com profile page", "updated": dt.date.today().isoformat()})
    for k in ("followers", "totalKernels", "totalDatasets"):
        if k in got:
            new[k] = got[k]
    h = dict(old.get("headline", {}))
    for k in ("category", "tier", "rankCurrent", "rankHighest", "rankOutOf"):
        if k in got:
            h[k] = got[k]
    new["headline"] = h
    hist = {d: r for d, r in old.get("rankHistory", [])}
    hist[new["updated"]] = got["rankCurrent"]
    new["rankHistory"] = sorted(hist.items())[-90:]
    found = []
    for a in pins:
        m = re.search(r"(\d+)\s+upvotes?", a["text"])
        title = a["text"].strip().split("\n")[0].strip()
        url = "https://www.kaggle.com" + a["href"]
        if title and url not in [f["url"] for f in found]:
            found.append({"title": title, "url": url, "votes": int(m.group(1)) if m else 0,
                          "medal": medals.get(url)})
    if found:
        new["pins"] = found[:3]
    save("kaggle.json", new)
    print("· kaggle: updated from profile page")
    return True


def fetch_kaggle(cfg) -> None:
    user = cfg["kaggle_user"]
    old = load("kaggle.json", {}) or {}
    try:
        jar = http.cookiejar.CookieJar()
        op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        op.open(urllib.request.Request(f"https://www.kaggle.com/{user}", headers={"User-Agent": UA}), timeout=30).read()
        xsrf = next((c.value for c in jar if c.name in ("XSRF-TOKEN", "CSRF-TOKEN")), "")
        hdr = {"x-xsrf-token": xsrf, "Origin": "https://www.kaggle.com", "Referer": f"https://www.kaggle.com/{user}"}
        page = http_json("https://www.kaggle.com/api/i/routing.RoutingService/GetPageDataByUrl",
                         {"relativeUrl": f"/{user}"}, hdr, op)
        p = page["userProfile"]
    except Exception as e:  # noqa: BLE001
        print(f"! kaggle api failed ({e}); reading the public profile page instead")
        fetch_kaggle_page(cfg, old)
        return
    sums = {a["summaryType"].replace("USER_ACHIEVEMENT_TYPE_", ""): a for a in p.get("achievementSummaries", [])}
    order = {"GRANDMASTER": 5, "MASTER": 4, "EXPERT": 3, "CONTRIBUTOR": 2, "NOVICE": 1}
    cat = p.get("performanceTierCategory", "").replace("USER_ACHIEVEMENT_TYPE_", "") or \
        max(sums, key=lambda k: (order.get(sums[k].get("tier"), 0), -(sums[k].get("rankCurrent") or 1e9)))
    a = sums.get(cat, {})
    new = dict(old)
    new.update({
        "source": "kaggle.com profile", "updated": dt.date.today().isoformat(), "userName": user,
        "userId": p.get("userId", old.get("userId")), "displayName": p.get("displayName", old.get("displayName")),
        "tagline": p.get("tagline", old.get("tagline", "")), "occupation": p.get("occupation", ""),
        "organization": p.get("organization", ""), "city": p.get("city", ""), "country": p.get("country", ""),
        "joined": (p.get("userJoinDate") or old.get("joined", ""))[:10],
        "followers": p.get("totalUsersFollowingMe", 0), "totalKernels": p.get("totalKernels", 0),
        "totalDatasets": p.get("totalDatasets", 0), "totalCompetitions": p.get("totalCompetitions", 0),
        "totalDiscussions": p.get("totalDiscussions", 0), "badges": len(p.get("badges", [])) or old.get("badges", 0),
        "headline": {"category": cat, "tier": a.get("tier", p.get("performanceTier", "")),
                     "rankCurrent": a.get("rankCurrent"), "rankHighest": a.get("rankHighest"),
                     "rankOutOf": a.get("rankOutOf"), "gold": a.get("totalGoldMedals", 0),
                     "silver": a.get("totalSilverMedals", 0), "bronze": a.get("totalBronzeMedals", 0)},
    })
    # rank history: ask Kaggle, then merge with what we have so the trend grows over time
    hist = {d: r for d, r in old.get("rankHistory", [])}
    try:
        rh = http_json("https://www.kaggle.com/api/i/users.RankingService/GetUserRankingHistory",
                       {"userId": new["userId"]}, hdr, op)
        key = {"NOTEBOOKS": "kernelsRanking", "COMPETITIONS": "competitionsRanking",
               "DATASETS": "datasetsRanking", "DISCUSSION": "discussionsRanking"}.get(cat, "kernelsRanking")
        for pos in rh.get("rankingPositions", []):
            if pos.get(key):
                hist[pos["achievementTime"][:10]] = pos[key]
    except Exception as e:  # noqa: BLE001
        print(f"· kaggle rank history unavailable ({e})")
    if new["headline"]["rankCurrent"]:
        hist.setdefault(new["updated"], new["headline"]["rankCurrent"])
    new["rankHistory"] = sorted(hist.items())[-90:]
    # pinned work, best effort: keep the cached list if the shape isn't recognised
    try:
        pr = http_json("https://www.kaggle.com/api/i/users.ProfileService/ListProfilePins",
                       {"userId": new["userId"]}, hdr, op)
        found = []

        def walk(o):
            if isinstance(o, dict):
                t, u = o.get("title"), o.get("url") or o.get("scriptUrl")
                if t and u:
                    medal = (o.get("medal") or "").lower().replace("medal_", "") or None
                    found.append({"title": t, "url": u if u.startswith("http") else "https://www.kaggle.com" + u,
                                  "votes": o.get("totalVotes") or o.get("voteCount") or 0,
                                  "medal": medal if medal in ("gold", "silver", "bronze") else None})
                    return
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(pr)
        if found:
            new["pins"] = found[:3]
    except Exception as e:  # noqa: BLE001
        print(f"· kaggle pins unavailable ({e}); keeping cached pins")
    save("kaggle.json", new)
    print("· kaggle: updated")


# ── derived numbers ────────────────────────────────────────────────────────
def streaks(days):
    act = [d["level"] > 0 or (d.get("count") or 0) > 0 for d in sorted(days, key=lambda d: d["date"])]
    longest = run = 0
    for a in act:
        run = run + 1 if a else 0
        longest = max(longest, run)
    i = len(act) - 1
    if i >= 0 and not act[i]:  # today not over yet
        i -= 1
    cur = 0
    while i >= 0 and act[i]:
        cur += 1
        i -= 1
    return cur, longest, sum(act)


def kaggle_rank(k):
    h = k["headline"]
    cur = h.get("rankCurrent")
    if k.get("rankHistory"):
        last_d, last_r = k["rankHistory"][-1]
        if last_d >= k.get("updated", "") or cur is None:
            cur = last_r
    peak = min([x for x in [h.get("rankHighest"), cur] if x] or [None]) if cur else h.get("rankHighest")
    return cur, peak, h.get("rankOutOf")


# ── renderers ──────────────────────────────────────────────────────────────
def render_header(cfg, gh, kg) -> str:
    W, H = 1200, 700
    idt = cfg["identity"]
    year = (gh.get("updated") or dt.date.today().isoformat())[:4]
    b = []
    # faint background lattice
    b.append(f'<g fill="{GHOST}">' + "".join(
        f'<circle cx="{x}" cy="{y}" r="1"/>' for x in range(40, W - 20, 24) for y in range(40, H - 20, 24)) + "</g>")

    # big file number
    dots, gw, gh_ = dot_text(idt.get("file_no", "07"), cap=150, pitch=10.5, bold=False, rmax=4.6,
                             slash_zero=True)
    ox, oy = 58, 62
    b.append(dots_svg(dots, ox, oy, FG, col_groups=10.5, step=0.018, delay0=0.15))
    # decaying signal trailing from the numerals
    sx = ox + gw + 14
    rows = [(oy + 6, 28), (oy + 24, 20), (oy + 42, 12), (oy + 60, 6)]
    seed = 7
    for ry, n in rows:
        grp = []
        for i in range(n):
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            if i > 4 and seed % 7 == 0:
                continue
            r = max(1.0, 4.2 * (1 - i / (n + 10)))
            grp.append(f'<circle class="wave" style="animation-delay:{i*0.07:.2f}s" cx="{f1(sx + i*14)}" cy="{f1(ry)}" r="{f1(r)}"/>')
        b.append(f'<g fill="{MID}">' + "".join(grp) + "</g>")

    # right-hand file block
    rx = W - 60
    b.append(text(rx, 84, f"№ {idt.get('file_no','07')}", "t18", "end", ' style="font-size:24px"'))
    for i, line in enumerate(idt["lines"]):
        b.append(text(rx, 116 + i * 19, line, "t11 mid", "end"))
    # dot code: SS07 as a two-row binary strip
    bits = "".join(f"{ord(c):08b}" for c in "SS07")
    code = []
    for i in range(16):
        for row in range(2):
            on = bits[i * 2 + row] == "1"
            code.append(f'<circle cx="{rx - 15*8 + i*8}" cy="{204 + row*9}" r="{2.6 if on else 1.1}" '
                        f'fill="{FG if on else FAINT}"' + (' class="blink"' if i == 13 and row == 0 else "") + "/>")
    b.append("".join(code))

    # coordinates
    for i, c in enumerate(idt.get("coords", [])):
        b.append(text(60, 262 + i * 38, c, "t18", extra=' style="font-size:30px;letter-spacing:1px;font-weight:300"'))

    # loop list with cycling highlight
    loop = idt.get("loop", [])
    n = max(1, len(loop))
    css_loop = "".join(
        f".lp{i}{{animation:lp {2*n}s steps(1) infinite;animation-delay:{i*2}s}}" for i in range(n))
    for i, w in enumerate(loop):
        y = 342 + i * 18
        b.append(f'<circle class="lp{i}" cx="64" cy="{y-4}" r="2.2" fill="{FG}"/>')
        b.append(f'<text x="76" y="{y}" class="t11 lpt{i}">{esc(w)}</text>')
    css_loop += "".join(
        f".lpt{i}{{fill:{DIM};animation:lpt {2*n}s steps(1) infinite;animation-delay:{i*2}s}}" for i in range(n))
    p = 100 / n
    css_loop += (f"@keyframes lp{{0%{{opacity:1}}{p:.2f}%,100%{{opacity:.08}}}}"
                 f"@keyframes lpt{{0%{{fill:{FG}}}{p:.2f}%,100%{{fill:{DIM}}}}}")

    # halftone sphere
    cx, cy, R, pitch = 780, 262, 172, 7.6
    L = (-0.55, -0.62, 0.56)
    ln = math.sqrt(sum(v * v for v in L))
    L = tuple(v / ln for v in L)
    tilt = math.radians(18)
    sph = []
    j = -R
    while j <= R:
        i = -R
        while i <= R:
            x, y = i / R, j / R
            rr = x * x + y * y
            if rr <= 1:
                z = math.sqrt(1 - rr)
                lum = max(0.0, x * L[0] + y * L[1] + z * L[2])
                # graticule, rotated so it reads as a globe
                yr = y * math.cos(tilt) - z * math.sin(tilt)
                zr = y * math.sin(tilt) + z * math.cos(tilt)
                lat = math.degrees(math.asin(max(-1, min(1, -yr))))
                lon = math.degrees(math.atan2(x, zr)) + 25
                g = 0.0
                if abs((lat + 90) % 20 - 10) > 8.6:
                    g = 0.5
                if abs((lon + 180) % 24 - 12) > 10.9:
                    g = max(g, 0.42)
                v = 0.10 + 0.78 * lum ** 1.15 + g * (0.35 + 0.65 * lum)
                v *= 0.55 + 0.45 * z ** 0.35  # limb darkening
                r = pitch * 0.5 * min(1, v) ** 0.75
                if r > 0.55:
                    sph.append(f'<circle cx="{f1(cx+i)}" cy="{f1(cy+j)}" r="{f1(r)}"/>')
            i += pitch
        j += pitch
    # orbit (back half behind the sphere, front half over it)
    ox_, oy_, orx, ory, rot = cx, cy + 10, 236, 56, -16
    def orbit_pts(a0, a1, step):
        out = []
        a = a0
        while a < a1:
            out.append((ox_ + orx * math.cos(math.radians(a)), oy_ + ory * math.sin(math.radians(a))))
            a += step
        return out
    back = "".join(f'<circle cx="{f1(x)}" cy="{f1(y)}" r="1.3"/>' for x, y in orbit_pts(180, 360, 3.2))
    front = "".join(f'<circle cx="{f1(x)}" cy="{f1(y)}" r="1.5"/>' for x, y in orbit_pts(0, 180, 3.2))
    g_rot = f'transform="rotate({rot} {ox_} {oy_})"'
    b.append(f'<g fill="{FAINT}" {g_rot}>{back}</g>')
    b.append(f'<defs><g id="sph">{"".join(sph)}</g>'
             f'{scan_band("scanS", cx-R, cx+R+40, cy-R-4, 2*R+8, w=90, dur=8)}</defs>')
    b.append(f'<g class="in" style="animation-delay:.6s;animation-duration:1.6s">'
             f'<use href="#sph" xlink:href="#sph" fill="#a3a29c"/>'
             f'<use href="#sph" xlink:href="#sph" fill="#d9d8d2" clip-path="url(#scanS)"/></g>')
    b.append(f'<g fill="{DIM}" {g_rot}>{front}</g>')
    # satellite on the front arc
    path = (f"M {ox_-orx} {oy_} A {orx} {ory} 0 0 0 {ox_+orx} {oy_} "
            f"A {orx} {ory} 0 0 0 {ox_-orx} {oy_}")
    b.append(f'<g {g_rot}><circle r="3.6" fill="{FG}">'
             f'<animateMotion dur="14s" repeatCount="indefinite" path="{path}"/>'
             f'<animate attributeName="opacity" dur="14s" repeatCount="indefinite" '
             f'values="0;1;1;0;0" keyTimes="0;0.04;0.46;0.5;1"/></circle></g>')
    # reticle that settles on a few points of the sphere
    pts = [(cx - 64, cy - 60), (cx + 48, cy - 10), (cx - 16, cy + 68), (cx - 64, cy - 60)]
    vals = ";".join(f"{f1(x)} {f1(y)}" for x, y in pts)
    s = 20
    corners = (f"M{-s} {-s+8}V{-s}H{-s+8} M{s-8} {-s}H{s}V{-s+8} "
               f"M{s} {s-8}V{s}H{s-8} M{-s+8} {s}H{-s}V{s-8}")
    b.append(f'<g><animateTransform attributeName="transform" type="translate" dur="12s" repeatCount="indefinite" '
             f'values="{vals}" keyTimes="0;0.33;0.66;1" calcMode="spline" '
             f'keySplines=".7 0 .2 1;.7 0 .2 1;.7 0 .2 1"/>'
             f'<path d="{corners}" fill="none" stroke="{FG}" stroke-width="1.4"/>'
             f'<circle r="1.6" fill="{FG}"/>'
             f'<text x="{s+8}" y="{-s+8}" class="t11 blink" style="font-size:10px">LOCK</text></g>')

    # side figure label
    b.append(text(rx, 252, "FIG. 07", "t11 dim", "end", ' style="font-size:10px"'))
    b.append(text(rx, 266, "SUBJECT / DATA", "t11 dim", "end", ' style="font-size:10px"'))
    # year stacked
    b.append(text(rx, 338, year[:2], "t18", "end", ' style="font-size:30px;font-weight:300"'))
    b.append(text(rx, 376, year[2:], "t18", "end", ' style="font-size:30px;font-weight:300"'))

    # name in dot type
    nd, nw, nh = dot_text(idt["name"], cap=42, pitch=4.5)
    NY = 424
    b.append(dots_svg(nd, 58, NY, FG, col_groups=30, step=0.03, delay0=1.0))
    # motto, bottom right
    words = textwrap.wrap(idt.get("motto", ""), 28)
    lines = [idt.get("role", "")] + words
    for i, line in enumerate(lines):
        b.append(text(rx, NY + nh - (len(lines) - 1 - i) * 17, line, "t11 mid" if i else "t11", "end"))

    # brief, folded into the same card
    by = NY + nh + 44
    b.append(f'<g fill="{FAINT}">' + "".join(f'<circle cx="{x}" cy="{by}" r="1"/>' for x in range(60, W - 58, 8)) + "</g>")
    bd, bb = brief_parts(cfg, by + 36)
    b.append(f"<defs>{bd}</defs>" + bb)
    return seg_doc(W, H, "".join(b), f"{idt['name']} — file {idt.get('file_no','07')}", top=True, bottom=False, css=css_loop)  #'name']} — file {idt.get('file_no','07')}")


def render_section(no: int, label: str, note: str = "") -> str:
    W, H = 1200, 76
    d, w, h = dot_text(f"{no:02d}", cap=22, pitch=3.3)
    b = [dots_svg(d, 60, (H - h) / 2 + 1, "#8f8e88")]
    tx = 60 + w + 18
    b.append(text(tx, H / 2 + 5, label, "t15", extra=' style="letter-spacing:4px"'))
    lx0 = tx + len(label) * 13.2 + 26
    lx1 = W - 60 - (len(note) * 8.4 + 18 if note else 0)
    if note:
        b.append(text(W - 60, H / 2 + 4, note, "t11 dim", "end"))
    xs = list(range(int(lx0), int(lx1), 9))
    b.append(f'<g fill="{FAINT}">' + "".join(f'<circle cx="{x}" cy="{H/2}" r="1.2"/>' for x in xs) + "</g>")
    if xs:
        b.append(f'<circle cy="{H/2}" r="2.4" fill="{FG}"><animate attributeName="cx" values="{xs[0]};{xs[-1]}" '
                 f'dur="9s" repeatCount="indefinite"/><animate attributeName="opacity" values="0;1;1;0" '
                 f'keyTimes="0;.1;.9;1" dur="9s" repeatCount="indefinite"/></circle>')
    return blk_doc(W, H, "".join(b), label, css="text{fill:#8f8e88}", hair_top=True)


def render_github(cfg, gh) -> str:
    W, H = 1200, 600
    b = []
    days = sorted(gh["calendar"], key=lambda d: d["date"])
    cur, longest, active = streaks(days)
    b.append(text(60, 58, f"GITHUB / {gh['user'].upper()}", "t11 dim"))
    b.append(text(W - 60, 58, f"UPDATED {gh.get('updated','')}", "t11 dim", "end"))

    # headline number
    dd, dw, dh = dot_text(num(gh.get("contributions_year")), cap=92, pitch=7)
    b.append(dots_svg(dd, 56, 86, FG, col_groups=7, step=0.02))
    b.append(text(60, 86 + dh + 18, "CONTRIBUTIONS · LAST 12 MONTHS", "t11 mid"))

    # stat grid
    stats = [("ACTIVE DAYS", num(active)), ("CURRENT STREAK", f"{cur} d"), ("LONGEST STREAK", f"{longest} d"),
             ("STARS EARNED", num(gh.get("stars"))), ("REPOSITORIES", num(gh.get("public_repos"))),
             ("FOLLOWERS", num(gh.get("followers")))]
    gx, gy = max(430, 60 + dw + 50), 104
    for i, (k, v) in enumerate(stats):
        x, y = gx + (i % 3) * 150, gy + (i // 3) * 74
        b.append(f'<g class="in" style="animation-delay:{0.3 + i*0.08:.2f}s">'
                 + text(x, y, k, "t11 dim", extra=' style="font-size:10px"')
                 + text(x, y + 32, v, "t18", extra=' style="font-size:26px;letter-spacing:0"') + "</g>")

    # languages
    langs = gh.get("languages", [])[:5]
    tot = sum(l["weight"] for l in gh.get("languages", [])) or 1
    lx = 880
    b.append(text(lx, 104, "LANGUAGES", "t11 dim", extra=' style="font-size:10px"'))
    for i, l in enumerate(langs):
        y = 132 + i * 24
        share = l["weight"] / tot
        n_on = max(1, round(share * 16))
        b.append(text(lx, y + 4, l["name"].upper()[:12], "t11 mid"))
        b.append(f'<g class="in" style="animation-delay:{0.5 + i*0.1:.2f}s">' + "".join(
            f'<circle cx="{lx + 114 + k*6.2:.1f}" cy="{y}" r="{2.1 if k < n_on else 1}" '
            f'fill="{FG if k < n_on else FAINT}"/>' for k in range(16)) + "</g>")
        b.append(text(W - 60, y + 4, f"{share*100:.0f}%", "t11 dim", "end"))

    # contribution field as halftone
    top, left, pitch = 330, 64, 20.4
    weeks: list[list] = []
    for d in days:
        wd = (dt.date.fromisoformat(d["date"]).weekday() + 1) % 7  # Sunday = 0
        if not weeks or wd == 0:
            weeks.append([None] * 7)
        weeks[-1][wd] = d
    weeks = weeks[-53:]
    cal = []
    months = []
    last_m = None
    for wi, wk in enumerate(weeks):
        for wd, d in enumerate(wk):
            if not d:
                continue
            lv = d["level"]
            r = [1.4, 3.2, 4.8, 6.3, 7.8][lv]
            op = [0.22, 0.6, 0.78, 0.9, 1][lv]
            cal.append(f'<circle cx="{f1(left + wi*pitch)}" cy="{f1(top + wd*pitch)}" r="{r}" opacity="{op}"/>')
            m = d["date"][:7]
            if wd == 0 and m != last_m and int(d["date"][8:]) <= 7:
                months.append((wi, dt.date.fromisoformat(d["date"]).strftime("%b").upper()))
                last_m = m
    for wi, m in months:
        if wi > len(weeks) - 3:
            continue
        b.append(text(left + wi * pitch - 4, top - 22, m, "t11 dim", extra=' style="font-size:10px"'))
    calw = len(weeks) * pitch
    b.append(f'<defs><g id="cal">{"".join(cal)}</g>'
             f'{scan_band("scanC", left - 10, left + calw, top - 12, 7*pitch + 10, w=70, dur=9)}</defs>')
    b.append(f'<g class="in" style="animation-delay:.4s;animation-duration:1.4s">'
             f'<use href="#cal" xlink:href="#cal" fill="#cfcec8"/>'
             f'<use href="#cal" xlink:href="#cal" fill="#ffffff" clip-path="url(#scanC)"/></g>')
    # legend
    ly = top + 7 * pitch + 22
    b.append(text(60, ly + 4, "LESS", "t11 dim", extra=' style="font-size:10px"'))
    for i, r in enumerate([1.4, 3.2, 4.8, 6.3, 7.8]):
        b.append(f'<circle cx="{110 + i*20}" cy="{ly}" r="{r}" fill="#cfcec8" opacity="{[0.22,0.6,0.78,0.9,1][i]}"/>')
    b.append(text(212, ly + 4, "MORE", "t11 dim", extra=' style="font-size:10px"'))
    basis = "BY CODE VOLUME" if gh.get("language_basis") == "bytes" else "BY REPOSITORY"
    b.append(text(W - 60, ly + 4, f"PUBLIC ACTIVITY · LANGUAGES {basis}", "t11 dim", "end",
                  ' style="font-size:10px"'))
    return seg_doc(W, H, "".join(b), "GitHub activity", top=False, bottom=False)


def blk_doc(w, h, body, title, css="", tl=0, tr=0, bl=0, br=0, left=True, right=True,
            hair_top=False, hair_bottom=False) -> str:
    """One slice of the big black block. Only the outer edge is stroked; hairlines divide sections."""
    fill = (f"M{tl} 0 H{w-tr} " + (f"A{tr} {tr} 0 0 1 {w} {tr} " if tr else "") + f"V{h-br} "
            + (f"A{br} {br} 0 0 1 {w-br} {h} " if br else "") + f"H{bl} "
            + (f"A{bl} {bl} 0 0 1 0 {h-bl} " if bl else "") + f"V{tl} "
            + (f"A{tl} {tl} 0 0 1 {tl} 0 " if tl else "") + "Z")
    e = []
    if left:
        e.append(f"M.5 {tl} V{h-bl}")
    if right:
        e.append(f"M{w-.5} {tr} V{h-br}")
    if tl:
        e.append(f"M.5 {tl} A{tl-.5} {tl-.5} 0 0 1 {tl} .5")
    if tr:
        e.append(f"M{w-tr} .5 A{tr-.5} {tr-.5} 0 0 1 {w-.5} {tr}")
    if bl:
        e.append(f"M.5 {h-bl} A{bl-.5} {bl-.5} 0 0 0 {bl} {h-.5}")
    if br:
        e.append(f"M{w-br} {h-.5} A{br-.5} {br-.5} 0 0 0 {w-.5} {h-br}")
    if tl or tr:
        e.append(f"M{tl} .5 H{w-tr}")
    if bl or br:
        e.append(f"M{bl} {h-.5} H{w-br}")
    if hair_top:
        e.append(f"M0 .5 H{w}")
    if hair_bottom:
        e.append(f"M0 {h-.5} H{w}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{w}" height="{h}" '
            f'viewBox="0 0 {w} {h}" role="img" aria-label="{esc(title)}"><title>{esc(title)}</title>'
            f'<style>{BASE_CSS}{css}</style><path d="{fill}" fill="{BG}"/>'
            f'<path d="{" ".join(e)}" stroke="{EDGE}" stroke-width="1" fill="none"/>{body}</svg>\n')


def seg_doc(w, h, body, title, top=True, bottom=True, css="") -> str:
    r = 14
    return blk_doc(w, h, body, title, css, tl=r if top else 0, tr=r if top else 0,
                   bl=r if bottom else 0, br=r if bottom else 0)


def tile_doc(w, h, body, title, round_left, round_right) -> str:
    r = 14
    return blk_doc(w, h, body, title, bl=r if round_left else 0, br=r if round_right else 0,
                   left=round_left, right=round_right, hair_bottom=True)


def render_pin(i: int, n: int, p: dict) -> str:
    W, H = 1200, 54
    b = [text(60, 33, f"{i:02d}", "t13 dim"), text(104, 33, p["title"][:62], "t15")]
    if p.get("medal"):
        col = {"gold": "#d4af37", "silver": "#c0c0c0"}.get(p["medal"], BRONZE)
        b.append(f'<circle cx="{W-176}" cy="28" r="5" fill="{col}"/>')
    b.append(text(W - 60, 33, f"{p.get('votes',0)} UPVOTES", "t11 mid", "end"))
    b.append(text(W - 28, 33, "↗", "t13 dim", "end"))
    return seg_doc(W, H, "".join(b), p["title"], top=False, bottom=False)


def render_kaggle(cfg, kg) -> str:
    W, H = 1200, 456
    h = kg["headline"]
    cur, peak, out_of = kaggle_rank(kg)
    pct = (cur / out_of * 100) if cur and out_of else None
    b = []
    b.append(text(60, 58, f"KAGGLE / {kg['userName'].upper()}", "t11 dim"))
    b.append(text(W - 60, 58, f"UPDATED {kg.get('updated','')}", "t11 dim", "end"))

    b.append(text(60, 104, h.get("category", "").upper(), "t13 mid", extra=' style="letter-spacing:5px"'))
    td, tw, th = dot_text(h.get("tier", "").upper(), cap=78, pitch=6.4)
    b.append(dots_svg(td, 56, 122, FG, col_groups=6.4, step=0.012, delay0=0.1))
    y0 = 122 + th + 34
    rank_line = f"RANK {num(cur)} OF {num(out_of)}" + (f"  ·  PEAK {num(peak)}" if peak else "")
    b.append(text(60, y0, rank_line, "t15"))

    # percentile strip: 100 dots, best on the left
    sy = y0 + 42
    lit = max(1, math.ceil(pct)) if pct else 0
    strip = []
    for k in range(100):
        on = k < lit
        strip.append(f'<circle cx="{f1(64 + k*5.5)}" cy="{sy}" r="{2.3 if on else 1.15}" fill="{FG if on else FAINT}"'
                     + (f' class="blink"' if on and k == lit - 1 else "") + "/>")
    b.append(f'<g class="in" style="animation-delay:.6s">{"".join(strip)}</g>')
    if pct:
        b.append(text(60, sy + 26, f"TOP {pct:.1f}% OF RANKED {h.get('category','').upper()} AUTHORS", "t11 mid"))

    # counters
    counters = [("NOTEBOOKS", num(kg.get("totalKernels"))),
                ("MEDALS", None),
                ("DATASETS", num(kg.get("totalDatasets"))),
                ("BADGES", num(kg.get("badges"))),
                ("FOLLOWERS", num(kg.get("followers"))),
                ("ON KAGGLE SINCE", (kg.get("joined") or "")[:4])]
    gx, gy = 700, 104
    for i, (k, v) in enumerate(counters):
        x, y = gx + (i % 3) * 150, gy + (i // 3) * 74
        g = [text(x, y, k, "t11 dim", extra=' style="font-size:10px"')]
        if k == "MEDALS":
            mx = x
            for col, n_ in (("#d4af37", h.get("gold", 0)), ("#c0c0c0", h.get("silver", 0)), (BRONZE, h.get("bronze", 0))):
                if n_:
                    g.append(f'<circle cx="{mx+7}" cy="{y+23}" r="6" fill="{col}"/>')
                    g.append(text(mx + 20, y + 32, str(n_), "t18", extra=' style="font-size:26px;letter-spacing:0"'))
                    mx += 64
        else:
            g.append(text(x, y + 32, v, "t18", extra=' style="font-size:26px;letter-spacing:0"'))
        b.append(f'<g class="in" style="animation-delay:{0.3 + i*0.08:.2f}s">{"".join(g)}</g>')

    # rank trend
    hist = kg.get("rankHistory", [])[-30:]
    tx0, ty0, tw_, th_ = 704, 284, 440, 64
    b.append(text(700, 268, f"RANK · LAST {len(hist)} DAYS", "t11 dim", extra=' style="font-size:10px"'))
    if len(hist) >= 2:
        rs = [r for _, r in hist]
        lo, hi = min(rs), max(rs)
        span = max(1, hi - lo)
        pts = [(tx0 + i * tw_ / (len(hist) - 1), ty0 + (r - lo) / span * th_) for i, (_, r) in enumerate(hist)]
        b.append(f'<polyline points="{" ".join(f"{f1(x)},{f1(y)}" for x, y in pts)}" fill="none" '
                 f'stroke="{FAINT}" stroke-width="1" stroke-dasharray="2 4"/>')
        for i, (x, y) in enumerate(pts):
            last = i == len(pts) - 1
            b.append(f'<circle class="in" style="animation-delay:{0.8 + i*0.06:.2f}s" cx="{f1(x)}" cy="{f1(y)}" '
                     f'r="{3.6 if last else 2.2}" fill="{FG if last else MID}"/>')
        delta = rs[0] - rs[-1]
        if delta > 0:
            b.append(text(W - 60, 268, f"+{delta:,} PLACES", "t11", "end", ' style="font-size:10px"'))

    # pinned work
    py = 424
    b.append(f'<g fill="{FAINT}">' + "".join(f'<circle cx="{x}" cy="{py-26}" r="1"/>' for x in range(60, W - 58, 8)) + "</g>")
    b.append(text(60, py, "PINNED WORK", "t11 dim", extra=' style="font-size:10px"'))
    return seg_doc(W, H, "".join(b), "Kaggle profile", top=False, bottom=False)


def fingerprint(seed: str, cx, cy, size=124, pitch=9.5):
    h = hashlib.sha256(seed.encode()).digest()
    fx, fy = 2 + h[0] % 5, 2 + h[1] % 5
    ph = h[2] / 255 * math.tau
    out = []
    n = int(size / pitch)
    for j in range(n):
        for i in range(n):
            x = (i - (n - 1) / 2) / ((n - 1) / 2)
            y = (j - (n - 1) / 2) / ((n - 1) / 2)
            rr = math.hypot(x, y)
            if rr > 1.02:
                continue
            v = 0.5 + 0.5 * math.sin(fx * x * 2.2 + ph) * math.cos(fy * y * 2.2 - ph)
            v = v * (1 - rr ** 3 * 0.75)
            r = pitch * 0.46 * max(0, v) ** 0.8
            if r > 0.5:
                out.append(f'<circle cx="{f1(cx + x*size/2)}" cy="{f1(cy + y*size/2)}" r="{f1(r)}"/>')
    return "".join(out)


def render_project(i: int, p: dict, me: str) -> str:
    W, H = 580, 236
    b = []
    repo = p
    title = p.get("title") or p["repo"]
    desc = p.get("description") or "No description yet."
    lang = p.get("language") or ""
    b.append(text(28, 40, f"OP-{i:02d}", "t11 dim"))
    tags = " · ".join(p.get("tags", []))
    if p.get("owner") and p["owner"].lower() != me.lower():
        tags = (tags + " · " if tags else "") + f"TEAM / {p['owner'].upper()}"
    if tags:
        b.append(text(92, 40, tags, "t11 dim", extra=' style="font-size:10px"'))
    fs = 26 if len(title) <= 22 else max(18, int(26 * 22 / len(title)))
    if len(title) > 30:
        title = title[:29] + "…"
    b.append(text(28, 84, title, "t18", extra=f' style="font-size:{fs}px;font-weight:700;letter-spacing:.5px"'))
    wrapped = textwrap.wrap(desc, 46)
    if len(wrapped) > 4:
        wrapped = wrapped[:4]
        wrapped[3] = wrapped[3][:43].rstrip(" ,.;:—-") + "…"
    for k, line in enumerate(wrapped):
        b.append(text(28, 116 + k * 20, line, "t13 mid", extra=' style="font-size:13px;letter-spacing:.3px"'))
    meta = []
    if lang:
        meta.append(lang.upper())
    if repo.get("stars") is not None:
        meta.append(f"★ {repo['stars']}")
    b.append(f'<circle class="blink" cx="32" cy="{H-30}" r="3" fill="{FG}"/>')
    b.append(text(44, H - 26, "   ".join(meta), "t11 mid"))
    fid = f"fp{i}"
    b.append(f'<defs><g id="{fid}">{fingerprint(p["repo"], W-92, 104)}</g>'
             f'{scan_band("sc"+fid, W-160, W-20, 36, 140, w=30, dur=5 + i*0.7, begin=i*0.6)}</defs>')
    b.append(f'<use href="#{fid}" xlink:href="#{fid}" fill="#6f6e69"/>'
             f'<use href="#{fid}" xlink:href="#{fid}" fill="{FG}" clip-path="url(#sc{fid})"/>')
    return svg_doc(W, H, "".join(b), "", f"{title} — {desc[:80]}")


def render_toolkit(cfg) -> str:
    W = 1200
    rows = []
    for cat, items in cfg.get("toolkit", []):
        lines, cur = [], ""
        for it in items:
            nxt = (cur + "  ·  " + it) if cur else it
            if len(nxt) > 82:
                lines.append(cur)
                cur = it
            else:
                cur = nxt
        lines.append(cur)
        rows.append((cat, lines))
    H = 60 + sum(len(l) for _, l in rows) * 26 + len(rows) * 16 + 24
    b = []
    y = 66
    for i, (cat, lines) in enumerate(rows):
        g = [text(60, y, cat, "t11 dim")]
        for k, line in enumerate(lines):
            g.append(text(250, y + k * 26, line, "t15", extra=' style="font-size:16px;letter-spacing:.4px"'))
        b.append(f'<g class="in" style="animation-delay:{i*0.09:.2f}s">{"".join(g)}</g>')
        y += len(lines) * 26 + 16
        if i < len(rows) - 1:
            b.append(f'<g fill="{GHOST}">' + "".join(
                f'<circle cx="{x}" cy="{y-21}" r="1"/>' for x in range(60, W - 58, 8)) + "</g>")
    return seg_doc(W, H, "".join(b), "Toolkit", top=False, bottom=False)


def brief_parts(cfg, y0: int):
    W = 1200
    lines = cfg["identity"].get("brief", [])
    b = [text(60, y0, "BRIEF", "t11 dim"), text(W - 60, y0, "TRANSMISSION 01", "t11 dim", "end")]
    t0, cw = 0.6, 11.4  # start time, approx glyph advance at 19px
    defs = []
    for k, line in enumerate(lines):
        y = y0 + 44 + k * 32
        w = len(line) * cw + 6
        dur = max(0.6, len(line) * 0.028)
        cid = f"ty{k}"
        defs.append(f'<clipPath id="{cid}"><rect x="56" y="{y-24}" height="34" width="0">'
                    f'<animate attributeName="width" from="0" to="{f1(w)}" begin="{t0:.2f}s" dur="{dur:.2f}s" '
                    f'fill="freeze" calcMode="discrete" values="{";".join(f1(w*j/len(line)) for j in range(len(line)+1))}"/>'
                    f'</rect></clipPath>')
        b.append(f'<g clip-path="url(#{cid})">' + text(60, y, line, "t18", extra=' style="font-size:19px;letter-spacing:0"') + "</g>")
        # caret travels with the text, then rests on the last line
        last = k == len(lines) - 1
        b.append(f'<rect x="60" y="{y-17}" width="10" height="21" fill="{FG}" opacity="0">'
                 f'<set attributeName="opacity" to="1" begin="{t0:.2f}s"/>'
                 f'<animate attributeName="x" values="{";".join(f1(60 + cw*j) for j in range(len(line)+1))}" '
                 f'calcMode="discrete" begin="{t0:.2f}s" dur="{dur:.2f}s" fill="freeze"/>'
                 + (f'<animate attributeName="opacity" values="1;0;1" dur="1.1s" begin="{t0+dur:.2f}s" repeatCount="indefinite" calcMode="discrete"/>'
                    if last else f'<set attributeName="opacity" to="0" begin="{t0+dur:.2f}s"/>')
                 + "</rect>")
        t0 += dur + 0.25
    return "".join(defs), "".join(b)


def render_channel(i: int, ch: dict, n: int = 4) -> str:
    W, H = 300, 132
    first, last = i == 1, i == n
    b = []
    if not last:
        b.append(f'<path d="M{W-.5} 22 V{H-22}" stroke="{FAINT}" stroke-dasharray="1 5" stroke-linecap="round" fill="none"/>')
    b += [text(24, 38, f"{i:02d}", "t11 dim"), text(56, 38, ch["label"].upper(), "t11 mid"),
          text(W - 24, 40, "↗", "t18", "end", ' style="font-size:18px"'),
          text(24, 96, ch["handle"], "t18", extra=' style="font-size:17px;letter-spacing:0"')]
    xs = list(range(24, W - 22, 7))
    b.append(f'<g fill="{FAINT}">' + "".join(f'<circle cx="{x}" cy="112" r=".9"/>' for x in xs) + "</g>")
    b.append(f'<circle cy="112" r="2" fill="{FG}"><animate attributeName="cx" values="{xs[0]};{xs[-1]}" '
             f'dur="{4 + i*0.6:.1f}s" begin="{i*0.4:.1f}s" repeatCount="indefinite"/></circle>')
    return tile_doc(W, H, "".join(b), f"{ch['label']}: {ch['handle']}", first, last)


def channels_block(cfg) -> str:
    chans = cfg.get("channels", [])
    w = f"{100 / max(1, len(chans)):.2f}%"
    imgs = "".join(f'<a href="{ch["url"]}"><img src="assets/channels/{i:02d}.svg" width="{w}" '
                   f'alt="{esc(ch["label"])}: {esc(ch["handle"])}"/></a>' for i, ch in enumerate(chans, 1))
    return imgs


def render_footer(cfg, gh) -> str:
    W, H = 1200, 96
    b = [f'<g fill="{FAINT}">' + "".join(f'<circle cx="{x}" cy="30" r="1"/>' for x in range(2, W - 2, 8)) + "</g>"]
    b.append(text(2, 66, "END OF FILE", "t11", extra=f' style="fill:#8f8e88"'))
    xs = [W / 2 - 60 + k * 12 for k in range(11)]
    b.append("".join(f'<circle class="wave" style="animation-delay:{k*0.12:.2f}s" cx="{f1(x)}" cy="62" r="{2.4 - abs(k-5)*0.3:.1f}" fill="#8f8e88"/>'
                     for k, x in enumerate(xs)))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" '
            f'aria-label="end of file"><title>end of file</title><style>{BASE_CSS}</style>{"".join(b)}</svg>\n')


# ── README projects block ──────────────────────────────────────────────────
def projects_block(cfg, gh) -> str:
    out = ['<p align="center">']
    for i, p in enumerate(resolve_projects(cfg, gh), 1):
        url = p["url"]
        out.append(f'  <a href="{url}"><img src="assets/projects/{i:02d}.svg" width="49%" '
                   f'alt="{esc(p.get("title") or p["repo"])}"/></a>')
    out.append("</p>")
    return "\n".join(out)


def pins_block(kg) -> str:
    pins = kg.get("pins", [])[:3]
    return "<br/>".join(f'<a href="{p["url"]}"><img src="assets/pins/{i:02d}.svg" width="100%" alt="{esc(p["title"])}"/></a>'
                        for i, p in enumerate(pins, 1))


def patch_readme(cfg, gh, kg) -> None:
    readme = ROOT / "README.md"
    if not readme.exists():
        return
    s = readme.read_text(encoding="utf-8")
    s = re.sub(r"(<!-- CHANNELS:START -->).*?(<!-- CHANNELS:END -->)",
               lambda m: f"{m.group(1)}\n{channels_block(cfg)}\n{m.group(2)}", s, flags=re.S)
    s = re.sub(r"(<!-- PINS:START -->).*?(<!-- PINS:END -->)",
               lambda m: f"{m.group(1)}\n{pins_block(kg)}\n{m.group(2)}", s, flags=re.S)
    def bust(m):
        f = ROOT / "assets" / m.group(1)
        v = hashlib.md5(f.read_bytes()).hexdigest()[:8] if f.exists() else "0"
        return f"assets/{m.group(1)}?v={v}"
    s = re.sub(r"assets/([\w/\-]+\.svg)(?:\?v=\w+)?", bust, s)
    readme.write_text(s, encoding="utf-8")


# ── main ───────────────────────────────────────────────────────────────────
def main() -> None:
    cfg = json.loads((ROOT / "profile.json").read_text(encoding="utf-8"))
    if "--offline" not in sys.argv:
        fetch_github(cfg)
        fetch_kaggle(cfg)
    gh, kg = load("github.json"), load("kaggle.json")
    for sub in ("pins", "channels"):
        (ASSETS / sub).mkdir(parents=True, exist_ok=True)
        for old in (ASSETS / sub).glob("*.svg"):
            old.unlink()
    files = {
        "header.svg": render_header(cfg, gh, kg),
        "github.svg": render_github(cfg, gh),
        "kaggle.svg": render_kaggle(cfg, kg),
        "toolkit.svg": render_toolkit(cfg),
    }
    for n, (label, note) in enumerate([("FIELD RECORD", "GITHUB"), ("KAGGLE", "DATA SCIENCE"),
                                       ("TOOLKIT", "STACK"), ("CHANNELS", "CONTACT")], 1):
        files[f"section-{n:02d}.svg"] = render_section(n, label, note)
    pins = kg.get("pins", [])[:3]
    for i, p in enumerate(pins, 1):
        files[f"pins/{i:02d}.svg"] = render_pin(i, len(pins), p)
    for i, ch in enumerate(cfg.get("channels", []), 1):
        files[f"channels/{i:02d}.svg"] = render_channel(i, ch, len(cfg["channels"]))
    for name, svg in files.items():
        (ASSETS / name).write_text(svg, encoding="utf-8")
    patch_readme(cfg, gh, kg)
    print(f"· rendered {len(files)} svgs")


if __name__ == "__main__":
    main()
