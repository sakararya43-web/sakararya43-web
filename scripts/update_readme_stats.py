#!/usr/bin/env python3
"""Fetch real GitHub stats for sakararya43-web and regenerate profile SVGs."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "sakararya43-web")
TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

LEVEL_COLORS = {
    0: "#1b232e",
    1: "#14532d",
    2: "#166534",
    3: "#22c55e",
    4: "#4ade80",
}

CARD_FILES = {
    "OcuTrack": "card-ocutrack.svg",
    "steam-game-recommendation": "card-steam.svg",
    "Uni_Timetable": "card-unitimetable.svg",
    "Ratchet": "card-ratchet.svg",
    "DSA": "card-dsa.svg",
    "christmas-tree": "card-christmas.svg",
}


def http_get(url: str, headers: dict[str, str] | None = None) -> bytes:
    req_headers = {"User-Agent": "sakararya43-web-stats-updater/1.0"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read()


def http_get_json(url: str) -> dict | list:
    headers = {"Accept": "application/vnd.github+json"}
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    return json.loads(http_get(url, headers).decode("utf-8"))


def fetch_graphql_contributions() -> dict | None:
    if not TOKEN:
        return None
    query = """
    query($login: String!) {
      user(login: $login) {
        followers { totalCount }
        repositories(privacy: PUBLIC, isFork: false) { totalCount }
        pullRequests { totalCount }
        contributionsCollection {
          totalCommitContributions
          totalPullRequestContributions
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
                contributionLevel
              }
            }
          }
        }
      }
    }
    """
    level_map = {
        "NONE": 0,
        "FIRST_QUARTILE": 1,
        "SECOND_QUARTILE": 2,
        "THIRD_QUARTILE": 3,
        "FOURTH_QUARTILE": 4,
    }
    payload = json.dumps({"query": query, "variables": {"login": USERNAME}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": "sakararya43-web-stats-updater/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        user = data.get("data", {}).get("user")
        if not user:
            return None
        cc = user["contributionsCollection"]
        cal = cc["contributionCalendar"]
        days = []
        for week in cal["weeks"]:
            for d in week["contributionDays"]:
                days.append(
                    {
                        "date": d["date"],
                        "count": int(d["contributionCount"]),
                        "level": level_map.get(d["contributionLevel"], 0),
                    }
                )
        days.sort(key=lambda x: x["date"])
        return {
            "days": days,
            "total_year": int(cal["totalContributions"]),
            "commits": int(cc["totalCommitContributions"]) + int(cc.get("restrictedContributionsCount", 0)),
            "prs": int(user["pullRequests"]["totalCount"]),
            "followers": int(user["followers"]["totalCount"]),
            "public_repos": int(user["repositories"]["totalCount"]),
        }
    except (urllib.error.URLError, KeyError, ValueError):
        return None


def fetch_public_contributions() -> tuple[list[dict], int]:
    html = http_get(
        f"https://github.com/users/{USERNAME}/contributions",
        {"User-Agent": "Mozilla/5.0"},
    ).decode("utf-8", errors="ignore")

    total_year = 0
    m_total = re.search(r"([\d,]+)\s+contributions?\s+in", html)
    if m_total:
        total_year = int(m_total.group(1).replace(",", ""))

    days_by_date: dict[str, int] = {}
    for m in re.finditer(r'data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d)"', html):
        days_by_date[m.group(1)] = int(m.group(2))

    days = [
        {"date": d, "count": 1 if lvl > 0 else 0, "level": lvl}
        for d, lvl in sorted(days_by_date.items())
    ]
    return days, total_year


def fetch_public_pr_count() -> int:
    try:
        res = http_get_json(f"https://api.github.com/search/issues?q=author:{USERNAME}+type:pr")
        if isinstance(res, dict) and "total_count" in res:
            return int(res["total_count"])
    except Exception:
        pass
    return 0


def compute_streaks(days: list[dict]) -> tuple[int, int]:
    if not days:
        return 0, 0
    best = 0
    run = 0
    for d in days:
        if d["level"] > 0:
            run += 1
            if run > best:
                best = run
        else:
            run = 0

    # Current streak: walk backward from the latest day (allow today to be 0 if yesterday was active)
    today = dt.datetime.now(dt.timezone.utc).date()
    by_date = {dt.date.fromisoformat(d["date"]): d["level"] > 0 for d in days}

    cursor = today
    if not by_date.get(cursor, False):
        cursor = today - dt.timedelta(days=1)

    current = 0
    while by_date.get(cursor, False):
        current += 1
        cursor -= dt.timedelta(days=1)

    return current, best


def render_activity_svg(days: list[dict], current_streak: int, best_streak: int, total_year: int) -> str:
    # Build 26 columns (weeks) ending on the latest date's week (Sunday=0 .. Saturday=6)
    by_date = {dt.date.fromisoformat(d["date"]): d["level"] for d in days}
    last_date = dt.date.fromisoformat(days[-1]["date"]) if days else dt.datetime.now(dt.timezone.utc).date()

    # Align end to Saturday of the latest week (GitHub style: Sun=row 0 .. Sat=row 6)
    # Python weekday(): Mon=0 .. Sun=6 -> Sun=0, Mon=1, ..., Sat=6
    gh_weekday = (last_date.weekday() + 1) % 7
    last_saturday = last_date + dt.timedelta(days=(6 - gh_weekday))
    num_weeks = 26
    start_sunday = last_saturday - dt.timedelta(days=num_weeks * 7 - 1)

    rects: list[str] = []
    for col in range(num_weeks):
        for row in range(7):
            cell_date = start_sunday + dt.timedelta(days=col * 7 + row)
            lvl = by_date.get(cell_date, 0)
            color = LEVEL_COLORS.get(lvl, LEVEL_COLORS[0])
            x = col * 18
            y = row * 18
            rects.append(
                f'    <rect x="{x}" y="{y}" width="14" height="14" rx="2" fill="{color}"/>'
            )

    grid_xml = "\n".join(rects)
    cur_label = f"{current_streak} {'day' if current_streak == 1 else 'days'}"
    best_label = f"{best_streak} {'day' if best_streak == 1 else 'days'}"

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 228" width="960" height="228" shape-rendering="crispEdges">
  <defs>
    <style>
      .prompt {{ font-family: "Courier New", Courier, monospace; font-size: 16px; font-weight: 700; fill: #4ade80; letter-spacing: 2px; }}
      .lbl {{ font-family: "Courier New", Courier, monospace; font-size: 11px; fill: #8b949e; letter-spacing: 1.4px; }}
      .val {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; font-size: 22px; font-weight: 800; fill: #f0f6fc; }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="959" height="227" rx="14" ry="14" fill="#131921" stroke="#26303d" stroke-width="1"/>
  <text x="42" y="48" class="prompt">&gt; ACTIVITY</text>

  <!-- Real GitHub contribution grid (last 26 weeks, Sun-Sat) -->
  <g transform="translate(42, 70)">
{grid_xml}
  </g>

  <!-- Live streak stats -->
  <text x="580" y="84" class="lbl">CURRENT STREAK</text>
  <text x="580" y="108" class="val">{cur_label}</text>

  <text x="580" y="136" class="lbl">BEST STREAK</text>
  <text x="580" y="160" class="val">{best_label}</text>

  <text x="580" y="188" class="lbl">THIS YEAR</text>
  <text x="580" y="212" class="val">{total_year}</text>
</svg>
"""


def render_stats_svg(commits: int, prs: int, stars: int, best_streak: int) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 88" width="960" height="88">
  <defs>
    <style>
      .num {{ font-family: "Courier New", Courier, monospace; font-size: 28px; font-weight: 800; fill: #f0f6fc; }}
      .lbl {{ font-family: "Courier New", Courier, monospace; font-size: 12px; fill: #9aa5b1; letter-spacing: 1.5px; }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="959" height="87" rx="14" ry="14" fill="#131921" stroke="#26303d" stroke-width="1"/>

  <!-- Stat 1 -->
  <text x="44" y="44" class="num">{commits}</text>
  <text x="44" y="66" class="lbl">COMMITS</text>

  <!-- Stat 2 -->
  <text x="276" y="44" class="num">{prs}</text>
  <text x="276" y="66" class="lbl">PULL REQS</text>

  <!-- Stat 3 -->
  <text x="508" y="44" class="num">{stars}</text>
  <text x="508" y="66" class="lbl">STARS</text>

  <!-- Stat 4 -->
  <text x="740" y="44" class="num">{best_streak}D</text>
  <text x="740" y="66" class="lbl">BEST STREAK</text>
</svg>
"""


def render_about_svg(followers: int, public_repos: int, stars: int, latest_repo: str) -> str:
    star_word = "star" if stars == 1 else "stars"
    follower_word = "follower" if followers == 1 else "followers"
    repo_word = "repository" if public_repos == 1 else "repositories"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 198" width="960" height="198" shape-rendering="crispEdges">
  <defs>
    <style>
      .prompt {{ font-family: "Courier New", Courier, monospace; font-size: 15px; font-weight: 700; fill: #4ade80; letter-spacing: 1.5px; }}
      .name {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; font-size: 28px; font-weight: 800; fill: #f0f6fc; }}
      .bio {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; font-size: 16px; fill: #e6edf3; }}
      .meta {{ font-family: "Courier New", Courier, monospace; font-size: 13px; fill: #8b949e; }}
    </style>
  </defs>

  <!-- Card background -->
  <rect x="0.5" y="0.5" width="959" height="197" rx="14" ry="14" fill="#131921" stroke="#26303d" stroke-width="1"/>

  <!-- Prompt header -->
  <text x="42" y="54" class="prompt">&gt; ABOUT</text>

  <!-- Name -->
  <text x="42" y="98" class="name">Sakar Arya</text>

  <!-- Bio -->
  <text x="42" y="128" class="bio">TypeScript &amp; Python developer building web apps, ML tools &amp; systems.</text>
  <text x="42" y="150" class="bio">Recently working on {latest_repo}.</text>

  <!-- Meta line -->
  <text x="42" y="176" class="meta">{followers} {follower_word}  ·  {public_repos} {repo_word}  ·  ★ {stars} {star_word}  ·  New Delhi, India</text>

  <!-- Pixel Avatar frame -->
  <rect x="786" y="34" width="128" height="128" fill="#ffffff"/>
  <rect x="790" y="38" width="120" height="120" fill="#0d1117"/>
  <rect x="794" y="42" width="112" height="112" fill="#f8fafc"/>
  <!-- Pink pixel identicon inspired by Sakar's GitHub avatar -->
  <rect x="822" y="64" width="14" height="14" fill="#e59bb8"/>
  <rect x="864" y="64" width="14" height="14" fill="#e59bb8"/>
  <rect x="808" y="78" width="84" height="28" fill="#e59bb8"/>
  <rect x="822" y="106" width="56" height="14" fill="#e59bb8"/>
  <rect x="822" y="120" width="14" height="14" fill="#e59bb8"/>
  <rect x="864" y="120" width="14" height="14" fill="#e59bb8"/>
  <!-- Center cutout -->
  <rect x="843" y="92" width="14" height="14" fill="#f8fafc"/>
</svg>
"""


def update_card_stars(repos_by_name: dict[str, dict]) -> None:
    for repo_name, filename in CARD_FILES.items():
        path = ASSETS / filename
        if not path.exists() or repo_name not in repos_by_name:
            continue
        stars = int(repos_by_name[repo_name].get("stargazers_count", 0))
        text = path.read_text(encoding="utf-8")
        new_text = re.sub(r'class="star">★\s*\d+</text>', f'class="star">★ {stars}</text>', text)
        if new_text != text:
            path.write_text(new_text, encoding="utf-8")


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)

    user_info = http_get_json(f"https://api.github.com/users/{USERNAME}")
    repos_raw = http_get_json(f"https://api.github.com/users/{USERNAME}/repos?per_page=100&sort=pushed")
    repos = [r for r in repos_raw if isinstance(r, dict) and not r.get("fork")]
    repos_by_name = {r["name"]: r for r in repos}

    total_stars = sum(int(r.get("stargazers_count", 0)) for r in repos)
    followers = int(user_info.get("followers", 0))
    public_repos = int(user_info.get("public_repos", len(repos)))

    latest_repo = "OcuTrack"
    for r in repos:
        if r["name"].lower() != USERNAME.lower():
            latest_repo = r["name"]
            break

    gql = fetch_graphql_contributions()
    if gql:
        days = gql["days"]
        total_year = gql["total_year"]
        commits = gql["commits"]
        prs = gql["prs"]
        followers = gql["followers"]
        public_repos = gql["public_repos"]
    else:
        days, total_year = fetch_public_contributions()
        prs = fetch_public_pr_count()
        commits = max(total_year - prs, 0)

    current_streak, best_streak = compute_streaks(days)

    (ASSETS / "activity.svg").write_text(
        render_activity_svg(days, current_streak, best_streak, total_year),
        encoding="utf-8",
    )
    (ASSETS / "stats.svg").write_text(
        render_stats_svg(commits, prs, total_stars, best_streak),
        encoding="utf-8",
    )
    (ASSETS / "about.svg").write_text(
        render_about_svg(followers, public_repos, total_stars, latest_repo),
        encoding="utf-8",
    )
    update_card_stars(repos_by_name)

    print(
        f"Updated stats for {USERNAME}: "
        f"commits={commits}, prs={prs}, stars={total_stars}, repos={public_repos}, "
        f"followers={followers}, this_year={total_year}, "
        f"current_streak={current_streak}, best_streak={best_streak}, latest_repo={latest_repo}"
    )


if __name__ == "__main__":
    main()
