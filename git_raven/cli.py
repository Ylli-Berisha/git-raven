from __future__ import annotations

import argparse
import datetime as dt

from .render import RavenSpec, render_gif, stage_for

KINDS = ("clear", "clouds", "overcast", "fog", "rain", "snow", "storm")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="git-raven",
                                description="Draw a pixel-art raven from GitHub activity.")
    p.add_argument("user", nargs="?", help="GitHub username (omit with --demo)")
    p.add_argument("-o", "--output", default="raven.gif")
    p.add_argument("--demo", action="store_true", help="skip the API, use sample data")
    p.add_argument("--stage", type=int, choices=range(6), help="override growth stage")
    p.add_argument("--streak", type=int)
    p.add_argument("--yesterday", type=int)
    p.add_argument("--weather", default="",
                   help="today's forecast for a place: a city, 'lat,lon', or 'auto' for the "
                        "location on the GitHub profile (off when empty)")
    p.add_argument("--sky", choices=KINDS, help="override the weather (no forecast lookup)")
    p.add_argument("--date", type=dt.date.fromisoformat,
                   help="date for the season and moon (default: today)")
    args = p.parse_args(argv)

    if args.demo:
        d = {"total": 5000, "streak": 21, "yesterday": 6, "stars": 12, "prs": 14, "releases": 4,
             "languages": ["C#", "Python"], "sheen": [(104, 33, 122), (53, 114, 165)],
             "location": ""}
    else:
        if not args.user:
            p.error("a username is required unless --demo is used")
        from .data import fetch
        d = fetch(args.user)

    date = args.date or dt.datetime.now(dt.timezone.utc).date()
    sky = {"weather": "", "intensity": 0.0, "wind": 0.0, "south": False}
    where = d["location"] if args.weather.strip().lower() == "auto" else args.weather.strip()
    note = "no weather"
    if args.sky:
        sky.update(weather=args.sky, intensity=0.7)
        note = f"{args.sky} (set by hand)"
    elif where:
        from .weather import fetch_weather
        try:
            w = fetch_weather(where)
        except Exception as e:                      # a forecast outage must not stop the redraw
            w, note = None, f"no weather (forecast failed: {e})"
        else:
            note = "no weather (place not found)" if w is None else note
        if w:
            sky.update(weather=w["kind"], intensity=w["intensity"], wind=w["wind"], south=w["south"])
            date = args.date or w["date"]
            note = f"{w['kind']} (code {w['code']}, wind {w['wind']:.0f} km/h)"
    elif args.weather.strip().lower() == "auto":
        note = "no weather (no location on the profile)"

    spec = RavenSpec(
        stage=args.stage if args.stage is not None else stage_for(d["total"]),
        sheen_a=tuple(d["sheen"][0]), sheen_b=tuple(d["sheen"][1]),
        streak=args.streak if args.streak is not None else d["streak"],
        yesterday=args.yesterday if args.yesterday is not None else d["yesterday"],
        sparkles=min(8, d["stars"] // 3),
        prs=d.get("prs", 0), releases=d.get("releases", 0), date=date, **sky,
    )
    render_gif(spec, args.output)
    print(f"stage {spec.stage} raven -> {args.output} "
          f"({d['total']} contributions, {spec.streak}-day streak, "
          f"{', '.join(d['languages']) or 'no languages'}; "
          f"nest: {spec.prs} PRs, {spec.releases} releases; {date}, {note})")


if __name__ == "__main__":
    main()
