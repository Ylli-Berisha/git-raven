"""Fetch the activity that shapes the raven from the GitHub GraphQL API."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import urllib.request
from collections import Counter

QUERY = """
query($login: String!) {
  user(login: $login) {
    location
    pullRequests(states: MERGED, first: 100, orderBy: {field: CREATED_AT, direction: DESC}) {
      nodes { mergedAt }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes {
        stargazerCount
        languages(first: 5, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
  }
}
"""

# asked separately: a token without Contents access can't read releases, and that would
# drop the whole repo (languages too) from the main answer
RELEASES = """
query($login: String!) {
  user(login: $login) {
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false,
                 orderBy: {field: PUSHED_AT, direction: DESC}) {
      nodes { releases(first: 10, orderBy: {field: CREATED_AT, direction: DESC}) {
        nodes { createdAt } } }
    }
  }
}
"""

FALLBACK = (110, 118, 129)


def _token() -> str:
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok:
        return tok
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("No token: set GITHUB_TOKEN or run `gh auth login`.")


def _hex(c: str | None, name: str):
    if c and c.startswith("#") and len(c) == 7:
        return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
    if not name:
        return FALLBACK
    d = hashlib.sha256(name.encode()).digest()
    return (80 + d[0] % 150, 80 + d[1] % 150, 80 + d[2] % 150)


def _query(query: str, login: str) -> dict:
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": login}}).encode(),
        headers={"Authorization": f"bearer {_token()}", "User-Agent": "git-raven"},
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def fetch(login: str, today: dt.date | None = None) -> dict:
    payload = _query(QUERY, login)
    user = (payload.get("data") or {}).get("user")
    if not user:
        raise SystemExit(f"GitHub API error: {payload.get('errors') or 'user not found'}")
    for e in payload.get("errors") or []:
        print(f"warning: skipped {'.'.join(map(str, e.get('path', [])))}: {e.get('message')}")
    rel = _query(RELEASES, login)
    nodes = ((((rel.get("data") or {}).get("user") or {}).get("repositories") or {}).get("nodes")) or []
    user["releaseDates"] = [r.get("createdAt") for repo in nodes if repo
                            for r in (repo.get("releases") or {}).get("nodes", []) if r]
    if rel.get("errors"):
        print(f"warning: releases unreadable in {len(rel['errors'])} repos "
              "(the token needs Contents: read for those)")
    return summarize(user, today)


def summarize(user: dict, today: dt.date | None = None) -> dict:
    today = today or dt.datetime.now(dt.timezone.utc).date()
    cal = user["contributionsCollection"]["contributionCalendar"]
    days = {d["date"]: d["contributionCount"]
            for w in cal["weeks"] for d in w["contributionDays"]}

    yesterday = days.get((today - dt.timedelta(days=1)).isoformat(), 0)

    # streak: consecutive active days, allowing today to still be empty
    day = today if days.get(today.isoformat(), 0) else today - dt.timedelta(days=1)
    streak = 0
    while days.get(day.isoformat(), 0) > 0:
        streak += 1
        day -= dt.timedelta(days=1)

    langs, colors, stars = Counter(), {}, 0
    for repo in user["repositories"]["nodes"]:
        if not repo:
            continue
        stars += repo["stargazerCount"]
        for e in repo["languages"]["edges"]:
            langs[e["node"]["name"]] += e["size"]
            colors[e["node"]["name"]] = e["node"]["color"]
    # shiny things for the nest: merged PRs and releases from the past year
    since = (today - dt.timedelta(days=365)).isoformat()
    prs = sum(1 for p in (user.get("pullRequests") or {}).get("nodes", [])
              if (p.get("mergedAt") or "") >= since)
    dates = user.get("releaseDates")
    if dates is None:
        dates = [r.get("createdAt") for repo in user["repositories"]["nodes"] if repo
                 for r in (repo.get("releases") or {}).get("nodes", []) if r]
    releases = sum(1 for d in dates if (d or "") >= since)

    top = [n for n, _ in langs.most_common(2)]
    palette = [_hex(colors.get(n), n) for n in top]
    while len(palette) < 2:
        palette.append(palette[0] if palette else FALLBACK)

    return {
        "total": cal["totalContributions"],
        "streak": streak,
        "yesterday": yesterday,
        "stars": stars,
        "languages": top,
        "sheen": palette,
        "prs": prs,
        "releases": releases,
        "location": user.get("location") or "",
    }
