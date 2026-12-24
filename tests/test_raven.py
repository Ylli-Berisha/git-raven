import datetime as dt

from git_raven.data import summarize
from git_raven.render import RavenSpec, render_frame, stage_for


def test_stage_thresholds():
    assert [stage_for(n) for n in (0, 149, 150, 4000, 99999)] == [0, 0, 1, 4, 5]


def test_frame_is_transparent_768x288():
    img = render_frame(RavenSpec(stage=3), 10)
    assert img.size == (768, 288)
    assert img.getpixel((0, 0))[3] == 0
    assert img.getbbox() is not None


def test_loop_closes():
    spec = RavenSpec(stage=2)
    assert render_frame(spec, 0).tobytes() == render_frame(spec, spec.frames).tobytes()


def _user(counts):
    today = dt.date(2026, 11, 13)
    days = [{"date": (today - dt.timedelta(days=i)).isoformat(), "contributionCount": c}
            for i, c in enumerate(counts)]
    return {
        "contributionsCollection": {"contributionCalendar": {
            "totalContributions": sum(counts), "weeks": [{"contributionDays": days}]}},
        "repositories": {"nodes": [{"stargazerCount": 3, "languages": {"edges": [
            {"size": 10, "node": {"name": "C#", "color": "#178600"}}]}}]},
    }, today


def test_streak_and_yesterday():
    user, today = _user([0, 2, 5, 1, 0, 4])   # today empty, then 3 active days
    d = summarize(user, today)
    assert d["streak"] == 3 and d["yesterday"] == 2 and d["stars"] == 3
    assert d["sheen"][0] == (0x17, 0x86, 0x00)


def test_rest_pose_animates_and_loops():
    spec = RavenSpec(stage=3, yesterday=6)
    R = 34                                              # rest length for a busy day
    assert render_frame(spec, 0).tobytes() != render_frame(spec, R // 2).tobytes()
    assert render_frame(spec, 0).tobytes() == render_frame(spec, spec.frames).tobytes()


def test_no_view_switch_at_landing_and_takeoff():
    """The bird is the same side-view sprite throughout, so frames either side of the
    landing and take-off change only a little (no pop between two different drawings)."""
    from PIL import ImageChops
    spec = RavenSpec(stage=2, yesterday=6)
    n, R = spec.frames, 34

    def changed(a, b):
        d = ImageChops.difference(render_frame(spec, a).convert("RGBA"),
                                  render_frame(spec, b).convert("RGBA"))
        return sum(1 for px in d.getdata() if px != (0, 0, 0, 0))

    seam = changed(n - 1, 0)
    typical = max(changed(k, k + 1) for k in range(R + 10, R + 40))
    assert seam < typical * 1.2
    assert changed(R - 1, R) < typical * 1.2


def test_moon_and_seasons():
    from git_raven.render import _moon_phase, _season
    assert abs(_moon_phase(dt.date(2026, 12, 24)) - 0.5) < 0.04     # full moon
    assert _moon_phase(dt.date(2026, 12, 9)) < 0.04 or _moon_phase(dt.date(2026, 12, 9)) > 0.96
    assert _season(RavenSpec(date=dt.date(2026, 12, 24))) == "winter"
    assert _season(RavenSpec(date=dt.date(2026, 12, 24), south=True)) == "summer"
    assert _season(RavenSpec(date=dt.date(2026, 10, 1))) == "autumn"


def test_weather_codes():
    from git_raven.weather import kind_for
    assert kind_for(0)[0] == "clear" and kind_for(3)[0] == "overcast"
    assert kind_for(45)[0] == "fog" and kind_for(63)[0] == "rain"
    assert kind_for(75) == ("snow", 1.0) and kind_for(95)[0] == "storm"


def test_nest_holds_prs_and_releases():
    from git_raven.render import _nest_items
    items = _nest_items(RavenSpec(prs=5, releases=2))
    assert items.count("coin") == 5 and items.count("gem") == 2
    assert len(_nest_items(RavenSpec(prs=100, releases=9))) == 24


def test_everything_on_still_loops():
    """Weather, a caw, the streak loop and the nest all close the loop seamlessly."""
    for spec in (RavenSpec(stage=3, streak=9, yesterday=12, prs=7, releases=1,
                           date=dt.date(2026, 10, 3), weather="storm", wind=40),
                 RavenSpec(stage=1, yesterday=0, date=dt.date(2026, 12, 24),
                           weather="snow", intensity=0.8)):
        assert render_frame(spec, 0).tobytes() == render_frame(spec, spec.frames).tobytes()


def test_prs_and_releases_counted_for_the_past_year():
    user, today = _user([1, 2])
    user["pullRequests"] = {"nodes": [{"mergedAt": "2026-10-01T00:00:00Z"},
                                      {"mergedAt": "2024-01-01T00:00:00Z"}, {"mergedAt": None}]}
    user["repositories"]["nodes"][0]["releases"] = {"nodes": [{"createdAt": "2026-06-01T00:00:00Z"}]}
    d = summarize(user, today)
    assert d["prs"] == 1 and d["releases"] == 1
