"""Pixel-art raven renderer.

Draws a side-view raven on a 192x72 logical grid (upscaled 4x to 768x288):
flat tones with a sheen-tinted rim light on the bird, dithered bark on the tree,
a thin outline and a transparent background.
"""
from __future__ import annotations

import datetime as dt
import math
import random
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

LOGICAL_W = 192   # canvas width in logical pixels (768px at 4x)
LOGICAL_H = 72    # canvas height in logical pixels (288px at 4x)
SCALE = 4
FRAMES = 160
FRAME_MS = 70

BAYER = [[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]]

DEEP = (10, 12, 20)
BASE = (24, 27, 42)
MID = (44, 50, 78)
OUTLINE = (104, 114, 150)
EYE = (232, 236, 255)
BEAK = (58, 62, 82)
BEAK_HI = (112, 120, 150)

# Contribution thresholds for the six growth stages.
STAGE_THRESHOLDS = (0, 150, 500, 1500, 4000, 10000)


@dataclass
class RavenSpec:
    stage: int = 5                       # 0..5 growth stage
    sheen_a: tuple = (96, 80, 220)       # primary sheen colour (top language)
    sheen_b: tuple = (40, 190, 190)      # secondary sheen colour (2nd language)
    streak: int = 0                      # current streak in days
    yesterday: int = 5                   # contributions yesterday
    sparkles: int = 0                    # shiny things collected (stars)
    prs: int = 0                         # merged PRs this past year: coins in the nest
    releases: int = 0                    # releases this past year: gems in the nest
    date: object = None                  # datetime.date: season and moon (None: summer, no moon)
    weather: str = ""                    # clear|clouds|overcast|fog|rain|snow|storm ("" = none)
    intensity: float = 0.0               # 0..1, how hard it rains or snows
    wind: float = 0.0                    # max wind today, km/h
    south: bool = False                  # southern hemisphere: seasons flip
    frames: int = FRAMES
    extras: dict = field(default_factory=dict)


def stage_for(total: int) -> int:
    stage = 0
    for i, t in enumerate(STAGE_THRESHOLDS):
        if total >= t:
            stage = i
    return stage


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _scale(c, k):
    return tuple(max(0, min(255, int(v * k))) for v in c)


def _vivid(c):
    """A language colour pushed to full brightness and strong saturation, so a dull
    colour (Java's brown, say) still reads as a bright glint on a black bird."""
    import colorsys
    h, sat, _ = colorsys.rgb_to_hsv(*(v / 255 for v in c))
    if sat < 0.08:                                      # grey languages: a cool steel sheen
        h, sat = 0.62, 0.35
    r, g, b = colorsys.hsv_to_rgb(h, max(sat, 0.75), 1.0)
    return (int(r * 255), int(g * 255), int(b * 255))


def _season(spec: RavenSpec) -> str:
    if spec.date is None:
        return "summer"
    i = (spec.date.month % 12) // 3                     # 0 winter, 1 spring, 2 summer, 3 autumn
    if spec.south:
        i = (i + 2) % 4
    return ("winter", "spring", "summer", "autumn")[i]


def _moon_phase(date) -> float:
    """0 new, 0.25 first quarter, 0.5 full, 0.75 last quarter (good to a few hours)."""
    days = (date - dt.date(2000, 1, 6)).days + 0.5 - 0.76    # a new moon: 2000-01-06 18:14 UTC
    return (days / 29.530588853) % 1.0


def _windy(spec: RavenSpec) -> float:
    return max(0.0, min(1.0, (spec.wind - 15.0) / 35.0))


def _snowy(spec: RavenSpec) -> bool:
    return _season(spec) == "winter" or spec.weather == "snow"


def _mood(spec: RavenSpec) -> str:
    """Asleep after a day off, cawing after a big day."""
    return "sleep" if spec.yesterday <= 0 else "caw" if spec.yesterday >= 8 else ""


def _pick(levels, t, x, y):
    """Ordered-dither pick from a ramp of colours for t in 0..1."""
    n = len(levels)
    b = (BAYER[y % 4][x % 4] + 0.5) / 16.0 - 0.5
    v = t * (n - 1) + b * 0.9
    return levels[max(0, min(n - 1, int(round(v))))]


def _stage_params(stage: int):
    # scale, wing half-span (in body units), tail length, sheen strength
    table = [
        (1.15, 12.5, 7.0, 0.25),
        (1.40, 14.0, 9.0, 0.45),
        (1.65, 15.5, 11.0, 0.65),
        (1.85, 16.5, 12.5, 0.85),
        (2.05, 17.0, 14.0, 1.0),
        (2.25, 17.5, 15.0, 1.0),
    ]
    return table[max(0, min(5, stage))]


def _smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _angle_lerp(a, b, t):
    d = (b - a + math.pi) % (2 * math.pi) - math.pi
    return a + d * t


def _rest_frames(spec: RavenSpec) -> int:
    """Quiet days mean a longer rest on the branch, busy days a shorter one."""
    y = spec.yesterday
    return 64 if y <= 0 else 48 if y < 4 else 34


def _lerp(a, b, t):
    return a + (b - a) * t


def _side_scale(stage: int) -> float:
    """Size of the side-view raven; capped so even adults fit in the strip."""
    return (1.45, 1.6, 1.75, 1.8, 1.85, 1.9)[max(0, min(5, stage))]


def _state(spec: RavenSpec, k: int, lam=None) -> dict:
    """Where the raven is and what it is doing at frame k.

    Loop: rest on the branch -> take off -> one big swoop -> land -> rest.
    The same side-view sprite is used throughout, so there is no cut.
    """
    n = spec.frames
    k %= n
    R = _rest_frames(spec)
    F = n - R
    s = _side_scale(spec.stage)
    cx, cy = LOGICAL_W / 2, LOGICAL_H / 2
    base_y = _branch_top(cx) + 0.3 - 7.8 * s              # body centre when perched
    C0 = (cx - 0.5 * s, base_y)
    rest_pitch = math.radians(30)
    st = dict(x=C0[0], y=C0[1], pitch=rest_pitch, face=1.0, fold=1.0, alpha=0.0,
              yaw=0.0, blink=False, wag=0.0, legs=True)

    if k < R:                                              # sitting on the branch
        t = k / R
        crouch = max(0.0, (k - (R - 4)) / 4.0)             # last frames: lean in to jump
        st["yaw"] = 0.65 * math.sin(2 * math.pi * 1.5 * t)
        st["blink"] = any(c < t < c + 3.0 / R for c in (0.42, 0.8))
        st["wag"] = 0.22 * math.sin(2 * math.pi * 2 * t)
        st["pitch"] = rest_pitch + 0.25 * crouch
        st["y"] = base_y - 0.12 * s * math.sin(2 * math.pi * 3 * t) + 1.3 * s * crouch
        mood = _mood(spec)
        if mood == "sleep":                                # dozes off, wakes, shakes, goes
            sl = _smooth(t / 0.1) * (1 - _smooth((t - 0.68) / 0.12))
            st["sleep"] = sl
            st["blink"] = st["blink"] or sl > 0.3
            st["yaw"] *= 1 - sl
            if 0.8 < t < 0.9:
                st["yaw"] = 0.8 * math.sin(2 * math.pi * (t - 0.8) / 0.05)
            st["y"] += 0.3 * s * sl * math.sin(2 * math.pi * 2 * t)    # slow, deep breaths
        elif mood == "caw":
            c = 0.0
            for c0 in (0.18, 0.52):
                if c0 < t < c0 + 0.16:
                    c = max(c, math.sin(math.pi * (t - c0) / 0.16) ** 0.6)
            st["caw"] = c
            st["yaw"] *= 1 - c
        return st

    u = (k - R) / F
    roam = 0.85 if spec.yesterday <= 0 else 1.0
    lx, ly = _fit(spec) if lam is None else lam             # shrink so the bird stays in frame
    amp_x = (LOGICAL_W / 2 - 14) * roam * lx
    amp_y = (LOGICAL_H / 2 - 8) * roam * ly

    def path(uu):
        ease = uu - math.sin(2 * math.pi * uu) / (2 * math.pi)     # slow at both ends
        a_ = 2 * math.pi * ease
        w = _smooth(min(uu, 1 - uu) / 0.2)                          # 0 at take-off / landing
        px = cx + amp_x * math.sin(a_)
        py = cy + amp_y * math.sin(2 * a_)
        return _lerp(C0[0], px, w), _lerp(C0[1], py, w)

    x, y = path(u)
    x0, y0 = path(max(0.0, u - 0.003))
    x1, y1 = path(min(1.0, u + 0.003))
    vx, vy = x1 - x0, y1 - y0
    near = _smooth(min(u, 1 - u) / 0.14)
    raw = max(-1.0, min(1.0, vx / (0.0035 * max(amp_x, 6.0))))
    face_fly = (1.0 if raw >= 0 else -1.0) * (0.5 + 0.5 * abs(raw))  # flips over, never a thin sliver
    pitch_fly = 0.6 * max(-0.6, min(0.6, math.atan2(-vy, abs(vx) + 1e-6)))
    st["face"] = _lerp(1.0, face_fly, near)
    st["pitch"] = _lerp(rest_pitch, pitch_fly, near)
    st["fold"] = max(1 - _smooth(u / 0.09), _smooth((u - 0.88) / 0.12))

    fl = 5 if spec.yesterday <= 0 else 7 if spec.yesterday < 4 else 9 if spec.yesterday < 10 else 11
    th = 2 * math.pi * fl * u
    flare = 1 + 0.1 * (1 - near)
    alpha = 0.95 * flare * (math.sin(th) - 0.18 * math.sin(2 * th))
    st["alpha"] = max(-1.15, min(1.15, alpha))
    hop = 1.3 * s * (1 - _smooth(u / 0.05))                         # springs off the branch
    st["x"] = x
    st["y"] = y + hop + 0.9 * s * st["alpha"] * (1 - st["fold"])    # body lifts on the downstroke
    st["wag"] = 0.12 * math.sin(2 * math.pi * 3 * u)
    st["legs"] = st["fold"] > 0.9
    if spec.streak >= 7:                                          # on a streak: a loop in the air
        r = (u - 0.437) / 0.085
        if abs(r) < 1:
            e = math.sin(math.pi * (r + 1) / 2)
            st["roll"] = 2 * math.pi * _smooth((r + 1) / 2)
            st["loop"] = e
            st["fold"] = max(st["fold"], 0.8 * e)
    return st


_FIT = {}


def _fit(spec: RavenSpec):
    """Largest path scale (x, y) at which every flight frame keeps the whole bird,
    plus a pixel for its outline, inside the canvas. Positions are linear in the
    scale, so each frame gives a bound; a few rounds settle pitch and facing."""
    key = (spec.stage, spec.yesterday, spec.frames, spec.streak >= 7)
    if key in _FIT:
        return _FIT[key]
    R = _rest_frames(spec)
    lam = [1.0, 1.0]
    for _ in range(12):
        best = list(lam)
        for k in range(R, spec.frames):
            st = _state(spec, k, tuple(lam))
            st0 = _state(spec, k, (0.0, 0.0))
            box = _bird_layer(spec, k, st).getbbox()
            if not box:
                continue
            for ax, (lo, hi, key_, size) in enumerate(((box[0], box[2] - 1, "x", LOGICAL_W),
                                                        (box[1], box[3] - 1, "y", LOGICAL_H))):
                if lo >= 2 and hi <= size - 3:
                    continue                                  # this frame fits, outline included
                pos, pos0 = st[key_], st0[key_]
                slope = (pos - pos0) / lam[ax] if lam[ax] > 1e-6 else 0.0
                e_lo, e_hi = lo - pos, hi - pos
                if hi > size - 3 and slope > 1e-6:
                    best[ax] = min(best[ax], 0.97 * (size - 3 - e_hi - pos0) / slope)
                if lo < 2 and slope < -1e-6:
                    best[ax] = min(best[ax], 0.97 * (pos0 + e_lo - 2) / -slope)
        if best == lam:
            break                                             # every flight frame fits
        lam = [max(0.0, b) for b in best]
    _FIT[key] = tuple(lam)
    return _FIT[key]


BRANCH_DY = 5      # the branch sits a little below the middle, leaving headroom

BARK_HI = (132, 100, 72)
BARK = (92, 67, 51)
BARK_DK = (58, 42, 36)
BARK_BLK = (34, 25, 26)
MOSS = (84, 120, 82)
MOSS_DK = (56, 88, 62)
LEAF = (82, 128, 92)
LEAF_DK = (50, 88, 68)
LEAF_HI = (132, 176, 118)


def _branch_geom(x: float):
    """(centre y, half thickness) of the branch at column x."""
    cx, cy = LOGICAL_W / 2, LOGICAL_H / 2 + BRANCH_DY
    x0, x1 = cx - 48, cx + 44
    f = max(0.0, min(1.0, (x - x0) / (x1 - x0)))
    thick = 1.5 + 3.7 * (1 - f) ** 0.8
    centre = cy + 1.3 * math.sin((x - cx) * 0.17) + 2.0 * f * f
    return centre, thick


def _branch_top(x: float) -> float:
    c, t = _branch_geom(x)
    return c - t


SEASON_LEAVES = {
    "summer": (LEAF, LEAF_DK, LEAF_HI),
    "spring": ((118, 168, 104), LEAF, (246, 176, 206)),          # pink blossom
    "autumn": ((214, 118, 46), (158, 68, 38), (242, 178, 72)),
}
SNOW = (236, 240, 252)
SNOW_SH = (184, 196, 224)


def _draw_branch(out, k: int = 0, n: int = FRAMES, spec: RavenSpec | None = None) -> None:
    """A tree trunk on the left with a gnarled branch growing out of it, dressed for the season."""
    spec = spec or RavenSpec()
    season, snowy = _season(spec), _snowy(spec)
    cx, cy = LOGICAL_W / 2, LOGICAL_H / 2
    tx0, tx1 = cx - 66, cx - 47

    def put(x, y, col):
        x, y = int(x), int(y)
        if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H:
            out[x, y] = col + (255,)

    # ---- trunk: full height, slightly wavy, shaded like a cylinder ----
    for y in range(LOGICAL_H):
        left = tx0 + 1.6 * math.sin(y * 0.16) + (0.8 if y > cy else 0)
        right = tx1 + 1.3 * math.sin(y * 0.21 + 1.0) + 2.2 * max(0.0, (y - cy - 14) / 30)  # root flare
        for x in range(int(left), int(right) + 1):
            rel = (x - left) / max(1.0, right - left)
            t = max(0.0, 1.0 - abs(rel - 0.35) * 1.9)
            col = _pick([BARK_DK, BARK, BARK_HI], t, x, y)
            ridge = (x * 3 + int(2 * math.sin(y * 0.3 + x * 0.5))) % 6
            if ridge == 0:
                col = BARK_DK
            if (x * 5 + (y // 7) * 3) % 11 == 0 and (y % 7) < 5:
                col = BARK_BLK                                   # deep cracks
            put(x, y, col)
    # knot hole on the trunk
    kx, ky = tx0 + 8, cy - 15
    for dy in range(-4, 5):
        for dx in range(-3, 4):
            r = (dx / 3.0) ** 2 + (dy / 4.2) ** 2
            if r <= 1.0:
                put(kx + dx, ky + dy, BARK_BLK if r < 0.55 else BARK_DK)

    # ---- branch: thick at the trunk, tapering and drooping a little ----
    x_start, x_end = int(tx1 - 4), int(cx + 44)
    for x in range(x_start, x_end + 1):
        c, th = _branch_geom(x)
        # flare where the branch joins the trunk
        flare = 3.5 * max(0.0, 1 - (x - x_start) / 9.0) ** 2
        y_top, y_bot = c - th - flare, c + th + flare * 0.5
        for y in range(int(y_top), int(y_bot) + 1):
            rel = (y - y_top) / max(1.0, y_bot - y_top)
            col = _pick([BARK_HI, BARK, BARK_DK], rel, x, y)
            if (x * 7 + y * 13) % 11 == 0:
                col = BARK_DK                                    # bark flecks
            if (x // 5) % 3 == 0 and (x % 5) == 0 and rel > 0.25:
                col = BARK_BLK                                   # ring cracks across the branch
            put(x, y, col)
    # moss on the top of the branch near the trunk and on the trunk's shaded side
    for x in range(x_start + 4, x_start + 30 if not snowy else x_start + 4):
        top = _branch_top(x)
        if (x * 17) % 5 < 3:
            put(x, top + 0.5, MOSS if (x % 2) else MOSS_DK)
            if (x * 11) % 4 == 0:
                put(x, top - 0.5, MOSS)
    for y in range(int(cy + 4), int(cy + 20)):
        for x in range(int(tx0 + 1), int(tx0 + 5)):
            if (x * 5 + y * 3) % 7 < 2:
                put(x, y, MOSS_DK if (x + y) % 2 else MOSS)

    by = cy + BRANCH_DY
    # ---- twigs ----
    m = Image.new("L", (LOGICAL_W, LOGICAL_H), 0)
    d = ImageDraw.Draw(m)
    twigs = [
        [(cx + 27, _branch_top(cx + 27) + 1), (cx + 31, by - 9), (cx + 37, by - 15)],
        [(cx + 31, by - 9), (cx + 27, by - 16)],
        [(cx + 39, _branch_top(cx + 39) + 1), (cx + 43, by - 5), (cx + 48, by - 8)],
        [(cx - 16, _branch_geom(cx - 16)[0] + 2), (cx - 21, by + 9), (cx - 22, by + 13)],
        [(cx + 43, _branch_geom(cx + 43)[0]), (cx + 49, by + 7)],
    ]
    for t in twigs:
        d.line(t, fill=255, width=1)
    px = m.load()
    for y in range(LOGICAL_H):
        for x in range(LOGICAL_W):
            if px[x, y]:
                put(x, y, BARK if (x + y) % 3 else BARK_HI)

    # ---- leaf clusters that sway a little ----
    clusters = [(cx + 37, by - 15, 0.0), (cx + 27, by - 16, 1.3), (cx + 48, by - 8, 2.1),
                (cx - 22, by + 13, 3.0), (cx + 49, by + 7, 4.2)]
    amp = 0.8 + 1.7 * _windy(spec)
    if season != "winter":
        lf, lf_dk, lf_hi = SEASON_LEAVES[season]
        for lx, ly, ph in clusters:
            sway = round(amp * math.sin(2 * math.pi * 2 * k / n + ph))
            for ox, oy, c in ((0, 0, lf), (-2, -1, lf_dk), (2, -1, lf_hi), (-1, 2, lf_dk),
                              (2, 2, lf), (-3, 1, lf)):
                for dx in (0, 1):
                    for dy in (0, 1):
                        put(lx + ox + dx + (sway if oy < 1 else 0), ly + oy + dy, c)
            if season == "spring":
                put(lx + 1 + sway, ly - 2, (255, 236, 244))
                put(lx - 2, ly + 1, (255, 236, 244))

    # ---- snow lying along the top of the branch, the twigs and the trunk's ledges ----
    if snowy:
        tops = {}
        for x in range(int(tx1) + 3, LOGICAL_W):
            for y in range(16, LOGICAL_H):                 # below the sky (moon and clouds)
                if out[x, y][3]:
                    tops[x] = y
                    break
        for x, y in tops.items():
            deep = 1 + ((x * 7) % 5 == 0) + (x < x_start + 25 and (x * 3) % 4 != 0)
            for j in range(deep + 1):
                put(x, y - j, SNOW if j else SNOW_SH)
        for lx, ly, _ in clusters:                     # caps where the leaves would be
            for dx in (-1, 0, 1):
                put(lx + dx, ly - 1, SNOW)
            put(lx, ly - 2, SNOW)
        for y in range(4, LOGICAL_H - 2, 9):           # snow caught in the bark
            x = int(tx0 + 3 + (y * 5) % 9)
            put(x, y, SNOW)
            put(x + 1, y, SNOW_SH)


GOLD = (234, 184, 64)
GOLD_HI = (255, 232, 140)
NEST_X = LOGICAL_W / 2 - 39          # the nest sits in the crook of the branch and trunk


def _nest_slots():
    """Places for trinkets in the heap: bottom row first, from the middle outwards."""
    slots = []
    for r, (lo, hi) in enumerate(((-8, 7), (-7, 5), (-5, 4), (-3, 2), (-1, 0))):
        row = list(range(lo, hi + 1, 2))
        row.sort(key=lambda x: abs(x + 0.5))
        slots += [(x, r) for x in row]
    return slots


def _nest_items(spec: RavenSpec):
    """'coin' for each merged PR and 'gem' for each release this past year, up to 24."""
    n_ = min(24, spec.prs + spec.releases)
    gems = min(spec.releases, n_)
    order = sorted(range(n_), key=lambda i: (i * 0.618034) % 1)
    gem_at = set(order[:gems])
    return ["gem" if i in gem_at else "coin" for i in range(n_)]


def _draw_nest(out, spec: RavenSpec) -> None:
    """A woven nest on the branch, heaped with shiny things."""
    cx = NEST_X
    rim = int(_branch_top(cx)) - 4

    def put(x, y, col):
        if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H:
            out[x, y] = col + (255,)

    straw = (150, 116, 78)
    for x in range(int(cx) - 10, int(cx) + 11):
        dx = x + 0.5 - cx
        yb = int(_branch_top(x)) + 1
        for y in range(rim, yb + 1):
            f = (y - rim) / max(1, yb - rim)
            if abs(dx) > 9.8 - 3.8 * f * f:
                continue
            col = BARK_HI if (x + 2 * y) % 4 < 2 else BARK
            if (x - 2 * y) % 5 == 0 or f > 0.75:
                col = BARK_DK
            if y == rim:
                col = SNOW if _snowy(spec) else straw
            put(x, y, col)
    for x, y in ((cx - 11, rim + 1), (cx - 10, rim), (cx + 10, rim - 1), (cx + 11, rim - 1),
                 (cx + 9, rim + 3), (cx - 9, rim + 3)):
        put(int(x), y, straw)                                     # stray twigs

    va, vb = _vivid(spec.sheen_a), _vivid(spec.sheen_b)
    for i, (kind, (sx, r)) in enumerate(zip(_nest_items(spec), _nest_slots())):
        x, y = int(cx + sx), rim - 1 - r
        if kind == "coin":
            put(x, y, GOLD_HI)
            put(x + 1, y, GOLD)
        else:
            c = va if i % 2 else vb
            put(x, y, _mix(c, (255, 255, 255), 0.55))
            put(x + 1, y, c)
            put(x, y - 1, c)                                      # gems stand a little proud


def _nest_glints(out, spec: RavenSpec, k: int) -> None:
    """A trinket catches the light now and then."""
    items = _nest_items(spec)
    if not items:
        return
    rim = int(_branch_top(NEST_X)) - 4
    slots = _nest_slots()
    n = spec.frames
    for i in range(len(items)):
        ph = (3 * (k % n) / n + i * 0.381966) % 1.0
        if ph < 0.05:
            sx, r = slots[i]
            x, y = int(NEST_X + sx), rim - 1 - r
            for dx, dy in ((0, 0), (0, -1), (0, -2), (-1, -1), (1, -1)) if ph < 0.025 else ((0, 0),):
                if 0 <= x + dx < LOGICAL_W and 0 <= y + dy < LOGICAL_H:
                    out[x + dx, y + dy] = (255, 255, 240, 255)


# night clouds lit from above by the moon: rim, top light, body, underside
CLOUDS = {
    "light": ((168, 176, 214), (112, 120, 160), (80, 88, 126), (56, 62, 94)),
    "grey": ((132, 138, 172), (90, 96, 130), (66, 72, 104), (46, 50, 78)),
    "dark": ((122, 126, 158), (84, 88, 118), (62, 66, 92), (42, 44, 66)),
    "flash": ((228, 230, 255), (176, 182, 220), (134, 140, 182), (98, 102, 146)),
}

def _flash(spec: RavenSpec, k: int) -> bool:
    if spec.weather != "storm":
        return False
    n, kk = spec.frames, k % spec.frames
    f1, f2 = int(n * 0.31), int(n * 0.77)
    return kk in (f1, f1 + 1, f1 + 4, f2, f2 + 1)


MOON_AT = (LOGICAL_W - 17, 12)
MOON_R = 6.6


def _draw_sky(out, spec: RavenSpec, k: int) -> None:
    """Today's clouds drifting by, and the moon in tonight's phase behind them. Drawn after
    the outline and only on empty sky, so both sit softly behind the tree and the bird."""
    n = spec.frames

    def put(x, y, col):
        if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H and out[x, y][3] == 0:
            out[x, y] = col + (255,)

    count, pal = {"clouds": (2, "light"), "overcast": (4, "grey"), "rain": (4, "grey"),
                  "snow": (3, "light"), "storm": (4, "dark")}.get(spec.weather, (0, None))
    if spec.weather == "rain" and spec.intensity >= 0.75:
        pal = "dark"
    if count:
        rim, light, body, under = CLOUDS["flash" if _flash(spec, k) else pal]
        rng = random.Random(7)
        wrap = LOGICAL_W + 60
        cycles = 2 if _windy(spec) > 0.5 else 1
        for i in range(count):
            w = rng.randint(30, 46)
            x0 = (i * wrap / count + rng.randint(0, 16) + cycles * wrap * (k % n) / n) % wrap - 50
            base = rng.randint(9, 17) if i % 2 == 0 else rng.randint(5, 10)
            # a flat-bottomed heap of puffs, the biggest near the middle
            puffs = [(w * 0.5, base - 1, w * 0.5, 2.6)]                       # the flat base
            for f, r in ((0.3, rng.uniform(3.5, 4.5)), (0.52, rng.uniform(5.0, 6.5)),
                         (0.72, rng.uniform(3.8, 5.0)), (0.14, 2.8), (0.88, 2.8)):
                puffs.append((w * f + rng.uniform(-2, 2), base - 1 - r * 0.45, r * 1.15, r))
            cells = set()
            for y in range(base - 12, base + 2):
                for xx in range(-2, w + 3):
                    if any(((xx - px) / rx) ** 2 + ((y - py) / ry) ** 2 <= 1 for px, py, rx, ry in puffs):
                        cells.add((xx, y))
            for (xx, y) in cells:
                x = int(x0 + xx)
                if (xx, y - 1) not in cells:
                    col = rim                                   # moonlit top edge
                elif (xx, y + 1) not in cells:
                    col = under                                 # dark flat underside
                elif (xx, y - 2) not in cells or ((xx, y - 3) not in cells and (xx + y) % 2):
                    col = light                                 # soft light falling off
                elif (xx, y + 2) not in cells and (xx + y) % 2:
                    col = under
                else:
                    col = body
                put(x, y, col)

    if spec.date is None:
        return
    gloomy = spec.weather in ("overcast", "rain", "storm", "snow", "fog")
    mx, my, rr = MOON_AT[0], MOON_AT[1], MOON_R
    p = _moon_phase(spec.date)
    kk = math.cos(2 * math.pi * p)
    lit_frac = (1 - kk) / 2
    hi, base_c, shade, mare = (246, 244, 226), (226, 222, 198), (186, 182, 166), (196, 192, 172)
    dark_c = (30, 34, 54)
    if gloomy:
        hi, base_c, shade, mare = (_mix(c, (96, 100, 124), 0.45) for c in (hi, base_c, shade, mare))
    maria = ((-0.32, -0.2, 0.3), (0.22, 0.05, 0.24), (-0.05, 0.42, 0.2), (0.38, -0.42, 0.14))
    for y in range(int(my - rr) - 4, int(my + rr) + 5):
        for x in range(int(mx - rr) - 4, int(mx + rr) + 5):
            dx, dy = (x + 0.5 - mx) / rr, (y + 0.5 - my) / rr
            d2 = dx * dx + dy * dy
            if d2 > 1:                                          # glow, brighter the fuller it is
                dist = (math.sqrt(d2) - 1) * rr
                if dist < 0.9:
                    put(x, y, (64, 70, 108))                    # soft edge: glow on dark, line on light
                elif dist < 2.0 and lit_frac > 0.4 and not gloomy and (x + y) % 2 == 0:
                    put(x, y, (40, 46, 76))
                continue
            xn = dx / max(1e-3, math.sqrt(1 - dy * dy))
            lit = xn > kk if p < 0.5 else xn < -kk
            if not lit:
                put(x, y, dark_c)                               # earthshine: barely there
                continue
            edge = abs(xn - (kk if p < 0.5 else -kk))           # distance from the terminator
            col = base_c
            if any((dx - ax) ** 2 + (dy - ay) ** 2 < ar * ar for ax, ay, ar in maria):
                col = mare
            if edge < 0.35 and lit_frac < 0.97:
                col = shade if edge < 0.18 or (x + y) % 2 else col
            elif d2 > 0.72 and (dx * (1 if p < 0.5 else -1)) > -0.2:
                col = hi                                        # bright limb on the lit side
            put(x, y, col)


def _draw_weather(out, spec: RavenSpec, k: int) -> None:
    """Rain, snow, mist and lightning. Drawn after the outline: drops behind the scene
    go only on empty sky, a third of them in front of everything."""
    n, kk = spec.frames, k % spec.frames
    wx = spec.weather
    windy = _windy(spec)
    hh = LOGICAL_H + 6
    wrap_x = LOGICAL_W + 24

    def put(x, y, col, front):
        x, y = int(x), int(y)
        if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H and (front or out[x, y][3] == 0):
            out[x, y] = col + (255,)

    rng = random.Random(11)
    if wx in ("rain", "storm"):
        inten = 1.0 if wx == "storm" else spec.intensity
        slant = 0.2 + 0.7 * windy
        for i in range(int(25 + 75 * inten)):
            x0, y0 = rng.uniform(0, wrap_x), rng.uniform(0, hh)
            c = rng.choice((6, 7, 8))
            y = (y0 + c * hh * kk / n) % hh - 3
            x = (x0 - slant * y) % wrap_x - 12
            front = i % 3 == 0
            col = (150, 180, 236) if front else (104, 126, 178)
            for j in range(2 + (i % 2)):
                put(x + slant * j, y - j, col, front)
    if wx == "snow":
        drift = round(2 * windy)
        for i in range(int(25 + 55 * spec.intensity)):
            x0, y0 = rng.uniform(0, wrap_x), rng.uniform(0, hh)
            c = rng.choice((1, 2))
            ph = rng.uniform(0, 2 * math.pi)
            y = (y0 + c * hh * kk / n) % hh - 3
            x = (x0 + 1.6 * math.sin(2 * math.pi * 3 * kk / n + ph) + drift * wrap_x * kk / n) % wrap_x - 12
            front = i % 3 == 0
            put(x, y, SNOW, front)
            put(x, y + 1, (96, 104, 136), front)                 # a shadow, so it reads on white too
            if i % 5 == 0:
                put(x + 1, y, SNOW, front)
    if wx == "fog":                                      # long wisps of mist drifting both ways
        for band, (yc, way) in enumerate(((14, 1), (30, -1), (47, 1), (62, -1))):
            for i in range(9):
                ln = rng.randint(8, 22)
                x0 = rng.uniform(0, wrap_x)
                y = yc + rng.randint(-3, 3)
                x = (x0 + way * wrap_x * kk / n) % wrap_x - 12
                for j in range(ln):
                    edge = min(j, ln - 1 - j)
                    if edge < 3 and (j + y) % 2:
                        continue                         # dithered, fading ends
                    col = (150, 158, 182) if edge > 1 else (120, 128, 154)
                    put(x + j, y, col, band % 2 == 1 and i % 4 == 0)
    if _flash(spec, k):
        f = kk if kk < int(n * 0.5) else kk + 100
        r = random.Random(f // 4)
        x, y = r.randint(120, 170), 10
        while y < LOGICAL_H - 8:
            ny = y + r.randint(3, 6)
            nx = x + r.randint(-3, 3)
            steps = max(abs(nx - x), ny - y)
            for j in range(steps + 1):
                px_, py_ = x + (nx - x) * j / steps, y + (ny - y) * j / steps
                put(px_ - 1, py_, (180, 164, 255), True)
                put(px_ + 1, py_, (180, 164, 255), True)
                put(px_, py_, (255, 255, 236), True)
            x, y = nx, ny


def _draw_drifters(out, spec: RavenSpec, k: int) -> None:
    """Autumn leaves and spring petals drifting down from the branch tips."""
    season = _season(spec)
    if season not in ("autumn", "spring"):
        return
    n, kk = spec.frames, k % spec.frames
    cols = ((236, 140, 52), (196, 84, 40), (246, 190, 80)) if season == "autumn" else \
           ((248, 186, 212), (255, 236, 244))
    hh = LOGICAL_H + 6
    windy = _windy(spec)
    for i in range(4 if season == "autumn" else 6):
        x0 = LOGICAL_W / 2 + 10 + 14 * i
        y0 = (i * hh / 4.0) % hh
        y = (y0 + hh * kk / n) % hh - 3
        x = x0 + 3 * math.sin(2 * math.pi * 2 * kk / n + i * 1.7) - (y / hh) * 20 * (0.5 + windy)
        xi, yi = int(x), int(y)
        c = cols[i % len(cols)]
        for dx, dy in ((0, 0), (1, 0)) if season == "autumn" else ((0, 0),):
            if 0 <= xi + dx < LOGICAL_W and 0 <= yi + dy < LOGICAL_H:
                out[xi + dx, yi + dy] = c + (255,)


def _draw_mood(out, spec: RavenSpec, k: int, st: dict) -> None:
    """Zzz over a sleeping raven, sound rings from a cawing one."""
    n, kk = spec.frames, k % spec.frames
    ink, shade = (222, 214, 255), (64, 66, 100)

    def put(x, y, col):
        x, y = int(x), int(y)
        if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H:
            out[x, y] = col + (255,)

    if st.get("sleep", 0) > 0.6 and "head_at" in st:
        hx, hy = st["head_at"]
        for j in range(3):
            p = (kk / 30.0 + j / 3.0) % 1.0
            if p > 0.85:
                continue
            ox, oy = hx + 3 + 7 * p + 1.5 * math.sin(p * 6), hy - 5 - 12 * p
            big = p > 0.4
            glyph = ("####", "..#.", ".#..", "####") if big else ("###", ".#.", "###")
            for gy, row in enumerate(glyph):
                for gx, ch in enumerate(row):
                    if ch == "#":
                        put(ox + gx + 1, oy + gy + 1, shade)
            for gy, row in enumerate(glyph):
                for gx, ch in enumerate(row):
                    if ch == "#":
                        put(ox + gx, oy + gy, ink)
    caw = st.get("caw", 0)
    if caw > 0.3 and "tip" in st:
        tx, ty = st["tip"]
        for i in range(2):
            r = 2.5 + 3.0 * i + 2.5 * caw
            col = ink if i == 0 else _mix(ink, shade, 0.4)
            for a in range(-45, 50, 8):
                ang = math.radians(a - 20)
                put(tx + 1 + r * math.cos(ang), ty + r * math.sin(ang), col)


def _norm(v):
    m = math.hypot(v[0], v[1]) or 1.0
    return (v[0] / m, v[1] / m)


UNDER = (70, 76, 102)       # silvery underside of the flight feathers
FINGERS = (0.44, 0.50, 0.49, 0.43, 0.35)   # primary lengths, leading to trailing


def _draw_bird(spec: RavenSpec, k: int, st: dict) -> Image.Image:
    """The raven in side view, facing right, on a transparent layer.

    Flat tones with a rim light instead of dithering; a wedge tail, slotted
    "finger" primaries, a heavy hooked beak and shaggy throat hackles.
    """
    s = _side_scale(spec.stage)
    _, wing_l, tail_l, sheen_k = _stage_params(spec.stage)
    bird = Image.new("RGBA", (LOGICAL_W, LOGICAL_H), (0, 0, 0, 0))
    out = bird.load()

    th, fold, alpha = st["pitch"], st["fold"], st["alpha"]
    yaw, blink, wag = st["yaw"], st["blink"], st["wag"]
    d = (math.cos(th), -math.sin(th))               # along the body, towards the head
    m = (math.sin(th), math.cos(th))                # across the body, towards the belly
    C = (st["x"], st["y"])

    def W(a, b):                                     # body-local -> canvas
        return (C[0] + (d[0] * a + m[0] * b) * s, C[1] + (d[1] * a + m[1] * b) * s)

    # ---- body: a teardrop, deep at the chest and tapering into the tail ----
    puff = 1 + 0.1 * st.get("sleep", 0.0)            # fluffed up while asleep
    body = []
    for i in range(32):
        ang = 2 * math.pi * i / 32
        ex, ey = math.cos(ang), math.sin(ang)
        a = 0.2 + (7.4 if ex > 0 else 8.8) * ex
        h = (4.2 if ey < 0 else 4.9) * puff
        if ex < 0:
            h *= 1 - 0.6 * ex * ex
        body.append(W(a, h * ey + (0.5 * ex * ex if ex < 0 else 0.0)))

    # ---- head: held level whatever the body does; flat crown ----
    sl, caw = st.get("sleep", 0.0), st.get("caw", 0.0)
    hx = C[0] + d[0] * 8.0 * s + 1.8 * s * yaw - 1.9 * s * sl
    hy = C[1] + d[1] * 8.0 * s - 1.6 * s - 0.5 * s * abs(yaw) + 2.0 * s * sl
    tilt = yaw * 0.35 + 0.12 + 0.4 * sl - 0.4 * caw
    ct, stl = math.cos(tilt), math.sin(tilt)

    def H(px, py):                                   # head-local -> canvas
        return (hx + (px * ct - py * stl) * s, hy + (px * stl + py * ct) * s)

    def H_inv(x, y):                                 # canvas -> head-local
        rx, ry = (x - hx) / s, (y - hy) / s
        return (rx * ct + ry * stl, -rx * stl + ry * ct)

    head = [H(3.4 * math.cos(2 * math.pi * i / 28),
              max(-2.55, 2.95 * math.sin(2 * math.pi * i / 28))) for i in range(28)]
    bk = 0.78 + 0.044 * spec.stage                   # young ravens have shorter beaks
    def BK(pts):
        return [H(1.8 + (px - 1.8) * bk, py) for px, py in pts]

    jaw = mouth = None
    if caw > 0.05:                                   # beak open: upper bill, lower jaw, mouth
        beak = BK([(1.8, -2.15), (4.0, -2.05), (6.1, -1.45), (7.8, -0.3), (8.8, 1.05),
                   (8.2, 1.35), (7.5, 0.75), (4.2, 0.6), (2.2, 0.5)])
        ang = 0.6 * caw
        ca, sa = math.cos(ang), math.sin(ang)

        def rot(px, py, h0=(2.0, 0.7)):
            dx_, dy_ = px - h0[0], py - h0[1]
            return (h0[0] + dx_ * ca - dy_ * sa, h0[1] + dx_ * sa + dy_ * ca)
        lower = [(2.2, 0.5), (7.2, 0.8), (6.0, 1.0), (4.2, 1.3), (2.2, 2.0)]
        jaw = BK([rot(*p_) for p_ in lower])
        mouth = BK([(2.0, 0.6), (7.4, 0.78), rot(7.2, 0.8), rot(4.2, 0.9)])
    else:
        beak = BK([(1.8, -2.15), (4.0, -2.05), (6.1, -1.45), (7.8, -0.3), (8.8, 1.05), (8.2, 1.35),
                   (7.5, 0.75), (6.0, 0.85), (4.2, 1.3), (2.2, 2.0)])
    st["head_at"] = (hx, hy)
    st["tip"] = H(1.8 + 7.2 * bk, 0.2)
    neck = [W(3.5, -3.6), H(-1.0, -2.4), H(1.2, 1.0), H(-1.5, 2.6), W(5.5, 3.4), W(2.5, 2.0)]
    hackles = [H(px, py) for px, py in
               [(-2.0, 1.8), (2.8, 1.6), (2.3, 3.0), (1.6, 2.5), (1.0, 3.9), (0.3, 2.8),
                (-0.4, 4.3), (-0.9, 3.0), (-1.7, 3.8), (-2.4, 2.3)]]

    # ---- tail: a wedge, the middle feathers longest ----
    ph = th + 0.28 * fold + 0.5 * wag
    td = (-math.cos(ph), math.sin(ph))
    tp = (math.sin(ph), math.cos(ph))
    B0 = W(-6.6, 0.5)
    Lt = tail_l * 0.95 * s
    E = (B0[0] + td[0] * Lt, B0[1] + td[1] * Lt)
    tail = [(B0[0] - tp[0] * 1.7 * s, B0[1] - tp[1] * 1.7 * s)]
    for f in (-1.0, -0.66, -0.33, 0.0, 0.33, 0.66, 1.0):
        w_ = (2.9 - 0.3 * fold) * s * f
        back = 2.6 * s * abs(f) ** 1.15
        tail.append((E[0] + tp[0] * w_ - td[0] * back, E[1] + tp[1] * w_ - td[1] * back))
    tail.append((B0[0] + tp[0] * 1.7 * s, B0[1] + tp[1] * 1.7 * s))

    # ---- wings: an arm with scalloped secondaries plus five slotted primaries ----
    L = wing_l * s * 1.1
    back_v, up_v = (-d[0], -d[1]), (-m[0], -m[1])

    def wing(S, a_eff):
        a_eff = max(-1.15, min(1.15, a_eff))
        if a_eff >= 0:
            phi = math.radians(25 + 45 * a_eff)          # up and swept back
        else:
            phi = math.radians(-25 + 40 * a_eff)         # down and back
        phi = _lerp(phi, math.radians(-6), fold)
        w = _norm((math.cos(phi) * back_v[0] + math.sin(phi) * up_v[0],
                   math.cos(phi) * back_v[1] + math.sin(phi) * up_v[1]))
        T = _norm((_lerp(back_v[0], m[0], fold), _lerp(back_v[1], m[1], fold)))
        dot = T[0] * w[0] + T[1] * w[1]
        n = (T[0] - dot * w[0], T[1] - dot * w[1])
        n = _norm(n) if math.hypot(*n) > 1e-3 else m
        ell = _lerp(L * (0.5 + 0.3 * min(1.0, abs(a_eff))), 13.5 * s, fold)
        chord = _lerp(6.2, 3.2, fold)

        def P(t, c):
            return (S[0] + w[0] * t * ell + n[0] * c * s, S[1] + w[1] * t * ell + n[1] * c * s)

        arm = [P(0.0, -1.0)]
        for i in range(1, 9):
            t = 0.7 * i / 8
            arm.append(P(t, -0.55 * math.sin(math.pi * t / 0.7) * (1 - fold)))
        for i in range(14, -1, -1):
            t = 0.68 * i / 14
            c = chord * (1 - 0.35 * (t / 0.7) ** 2)
            if 0.08 < t < 0.64 and i % 2 == 1:
                c *= 0.86                                         # scalloped secondaries
            arm.append(P(t, c))

        fingers = []
        spread = _lerp(1.0, 0.22, fold)
        for j, frac in enumerate(FINGERS):
            fan = j * 0.14 * (1 - fold)
            fd = _norm((w[0] * math.cos(fan) + n[0] * math.sin(fan),
                        w[1] * math.cos(fan) + n[1] * math.sin(fan)))
            fn = (-fd[1], fd[0]) if (n[0] * -fd[1] + n[1] * fd[0]) > 0 else (fd[1], -fd[0])
            B = P(0.5, (0.3 + 0.95 * j) * spread)
            ln = frac * ell
            pts = []
            for t, hw in ((0.0, -0.65), (0.8, -0.38), (1.0, 0.0), (0.8, 0.38), (0.0, 0.65)):
                pts.append((B[0] + fd[0] * ln * t + fn[0] * hw * s, B[1] + fd[1] * ln * t + fn[1] * hw * s))
            fingers.append((pts, fn))
        return arm, fingers, (S, w, n, ell, chord)

    S_near = W(3.0, -2.4)
    arm_near, fing_near, geo_near = wing(S_near, alpha)
    far = None
    if fold < 0.7:
        far = wing(W(1.2, -2.9), alpha * 0.75 - 0.22)

    def mk(pts):
        mm = Image.new("L", (LOGICAL_W, LOGICAL_H), 0)
        ImageDraw.Draw(mm).polygon(pts, fill=255)
        return mm.load()

    parts = []
    if st["legs"]:
        fy = _branch_top(LOGICAL_W / 2) + 0.3
        legw = max(1, round(0.8 * s))
        legs = Image.new("L", (LOGICAL_W, LOGICAL_H), 0)
        ld = ImageDraw.Draw(legs)
        for lx in (C[0] + 0.3 * s, C[0] + 2.8 * s):
            bottom = max(C[1] + 3.5 * s, fy + 0.6)
            ld.rectangle([lx, C[1] + 3.2 * s, lx + legw - 1, bottom], fill=255)
            ld.rectangle([lx, bottom - legw + 1, lx + legw + 1.6 * s, bottom], fill=255)  # toes
        parts.append(("legs", legs.load()))
    if far:
        for j in range(4, -1, -1):
            parts.append(("farfinger", mk(far[1][j][0])))
        parts.append(("wingfar", mk(far[0])))
    parts += [("tail", mk(tail)), ("body", mk(body)), ("neck", mk(neck))]
    for j in range(4, -1, -1):
        parts.append((f"f{j}", mk(fing_near[j][0])))
    parts += [("wing", mk(arm_near)), ("hackles", mk(hackles)), ("head", mk(head))]
    if jaw:
        parts += [("mouth", mk(mouth)), ("jaw", mk(jaw))]
    parts.append(("beak", mk(beak)))
    owner = {}
    for name, px in parts:
        for y in range(LOGICAL_H):
            for x in range(LOGICAL_W):
                if px[x, y]:
                    owner[(x, y)] = name
    # close one-pixel gaps between parts so the outline never runs through the bird
    for _ in range(2):
        holes = []
        xs = [p_[0] for p_ in owner]; ys = [p_[1] for p_ in owner]
        for y in range(min(ys), max(ys) + 1):
            for x in range(min(xs), max(xs) + 1):
                if (x, y) in owner:
                    continue
                nb = [owner.get((x + dx, y + dy)) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))]
                if sum(1 for v in nb if v) >= 3 or (nb[0] and nb[1]) or (nb[2] and nb[3]):
                    holes.append(((x, y), next(v for v in nb if v)))
        for p_, v in holes:
            owner[p_] = v

    va, vb = _vivid(spec.sheen_a), _vivid(spec.sheen_b)
    sheen_hi = _mix(va, (255, 255, 255), 0.2)
    streak_bands = min(4, spec.streak // 7)
    under = alpha < -0.15 and fold < 0.5                # we see the underside on the downstroke
    S_, w_, n_, ell_, chord_ = geo_near
    eye = (1.35, -0.75)
    glint = _mix(va, (255, 255, 255), 0.5)
    pulse = spec.yesterday >= 8 and (k // 3) % 4 < 2      # big day: the eyes glow and pulse
    if pulse:
        glint = _mix(va, (255, 255, 255), 0.15)

    def sheen_at(x, y):
        a = ((x + 0.5 - C[0]) * d[0] + (y + 0.5 - C[1]) * d[1]) / s
        return _mix(va, vb, 0.5 + 0.5 * math.sin(a * 0.35))

    def tint(base, x, y, k_):
        return _mix(base, _scale(sheen_at(x, y), 0.42), min(1.0, k_ * (0.2 + 0.2 * sheen_k)))

    for (x, y), name in owner.items():
        top = max(0.0, min(1.0, (C[1] + 4.6 * s - y) / (9.2 * s)))
        if name == "legs":
            col = BEAK
        elif name == "jaw":
            col = _scale(BEAK, 0.85) if owner.get((x, y + 1)) == "jaw" else DEEP
        elif name == "mouth":
            col = (110, 36, 52)
        elif name == "beak":
            lx, ly = H_inv(x + 0.5, y + 0.5)
            gape = 0.38 + 0.05 * lx
            if lx < 1.8 + 1.2 * bk and ly < -0.3:
                col = BASE                                         # nasal bristles
            elif abs(ly - gape) < 0.5 / s + 0.12 and lx < 1.8 + 5.8 * bk:
                col = DEEP                                         # the gape line
            elif owner.get((x, y - 1)) != "beak":
                col = BEAK_HI                                      # culmen highlight
            else:
                col = BEAK if ly < gape else _scale(BEAK, 0.8)
        elif name == "head":
            lx, ly = H_inv(x + 0.5, y + 0.5)
            col = tint(MID, x, y, 0.7) if ly < -1.3 else tint(BASE, x, y, 0.3) if ly < 1.2 else DEEP
            ex, ey = lx - eye[0], ly - eye[1]
            if blink:
                if abs(ey) < 0.45 and abs(ex) < 0.9:
                    col = DEEP
            elif abs(ex) < 0.75 and abs(ey) < 0.75:
                col = DEEP
            elif pulse and abs(ex) < 1.2 and abs(ey) < 1.15:
                col = _mix(DEEP, va, 0.55)                         # glow around the eye
            gx, gy = H(eye[0] + 0.3, eye[1] - 0.3)
            if not blink and x == int(gx) and y == int(gy):
                col = glint
        elif name == "hackles":
            col = BASE if (x + y) % 3 else DEEP
        elif name in ("body", "neck"):
            col = (tint(MID, x, y, 0.7) if top > 0.72 else tint(BASE, x, y, 0.3) if top > 0.4
                   else BASE if top > 0.22 else DEEP)
        elif name == "tail":
            rx, ry = x + 0.5 - B0[0], y + 0.5 - B0[1]
            along = (rx * td[0] + ry * td[1]) / max(Lt, 1)
            across = (rx * tp[0] + ry * tp[1]) / s
            col = BASE if along < 0.55 else tint(BASE, x, y, 0.35)
            if any(abs(across - v) < 0.3 for v in (-1.0, 1.0)) and along > 0.4:
                col = DEEP                                         # feather separations
        elif name in ("wingfar", "farfinger"):
            col = DEEP if name == "farfinger" or not under else BASE
        elif name.startswith("f"):                                 # near primaries
            j = int(name[1])
            fn = fing_near[j][1]
            nx_, ny_ = round(x + fn[0] * 0.9), round(y + fn[1] * 0.9)
            col = UNDER if under else BASE
            if owner.get((nx_, ny_)) != name:
                col = DEEP                                         # slot between fingers
            elif not under and j == 0:
                col = tint(BASE, x, y, 0.6)
        else:                                                      # near arm
            rx, ry = x + 0.5 - S_[0], y + 0.5 - S_[1]
            t = (rx * w_[0] + ry * w_[1]) / max(ell_, 1.0)
            c = (rx * n_[0] + ry * n_[1]) / s
            cov = 1.6 + 0.6 * (1 - fold)
            if c < cov:                                            # coverts
                col = tint(MID, x, y, 0.75)
                row = math.floor(c / 0.9)
                if (c / 0.9) % 1 > 0.62 and (t * ell_ / s / 1.5 + 0.5 * row) % 1 < 0.5:
                    col = _mix(tint(MID, x, y, 1.0), sheen_hi, 0.45)  # scale-like sheen
            else:                                                  # secondaries
                col = BASE
                if (t * ell_ / (2.2 * s)) % 1 < 0.14 and c > cov + 0.8:
                    col = DEEP
            for b_ in range(streak_bands):
                if abs(t * ell_ / s - (2.5 + 2.2 * b_)) < 0.45 / s + 0.2 and c < cov:
                    col = _mix(tint(MID, x, y, 1.0), sheen_hi, 0.6)
        out[x, y] = col + (255,)

    # rim light: a sheen-tinted top edge on everything but the far wing and legs
    lit = {"body", "neck", "head", "wing", "tail", "hackles", "f0", "f1", "f2", "f3", "f4"}
    for (x, y), name in owner.items():
        if name in lit and owner.get((x, y - 1)) in (None, "wingfar", "farfinger", "legs"):
            out[x, y] = _mix(_mix(sheen_at(x, y), (255, 255, 255), 0.15), MID, 0.45 - 0.35 * sheen_k) + (255,)
    return bird


def _turn(bird: Image.Image, cx: float, face: float) -> Image.Image:
    """Flip / squash the bird horizontally about its centre (a turn-around)."""
    f = face if abs(face) >= 0.18 else (0.18 if face >= 0 else -0.18)
    return bird.transform(bird.size, Image.AFFINE, (1 / f, 0, cx - cx / f, 0, 1, 0), Image.NEAREST)


def _bird_layer(spec: RavenSpec, k: int, st: dict) -> Image.Image:
    bird = _draw_bird(spec, k, st)
    if abs(st["face"] - 1.0) > 1e-6:
        bird = _turn(bird, st["x"], st["face"])
    if st.get("roll"):          # the loop: spin nose-up about the bird's middle, held mid-height,
        e = st["loop"]          # a little smaller at the top as if it climbs away
        box = bird.getbbox()
        if box:
            th = st["roll"] * (1 if st["face"] >= 0 else -1)
            sc = 1 - 0.14 * e
            ix, iy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
            ox, oy = ix, _lerp(iy, LOGICAL_H / 2, e)
            a, b = math.cos(th) / sc, -math.sin(th) / sc
            c_, d_ = math.sin(th) / sc, math.cos(th) / sc
            bird = bird.transform(bird.size, Image.AFFINE,
                                  (a, b, ix - a * ox - b * oy, c_, d_, iy - c_ * ox - d_ * oy),
                                  Image.NEAREST)
    return bird


def _draw_feathers(out, spec: RavenSpec, k: int) -> None:
    """A few feathers shaken loose at take-off, see-sawing down and gone well before the loop ends."""
    n = spec.frames
    R = _rest_frames(spec)
    age = (k % n) - R
    life = 64
    if not 0 <= age < life:
        return
    st0 = _state(spec, R - 1)
    s = _side_scale(spec.stage)
    sheen = _vivid(spec.sheen_a)
    for i, (ox, vx, ph) in enumerate(((-3.0, -0.35, 0.0), (1.5, 0.25, 2.1), (-0.5, -0.1, 4.0))):
        if i >= 1 + min(2, spec.stage // 2):
            break
        t = age / life
        x = st0["x"] + ox * s + vx * age + 2.2 * math.sin(age * 0.35 + ph)
        y = st0["y"] + 2.5 * s + 0.5 * age - 4.0 * t * t
        ang = 0.9 * math.sin(age * 0.35 + ph + 1.2)
        dx, dy = math.cos(ang), math.sin(ang)
        ln = 2 + (spec.stage >= 3)
        for j in range(-ln, ln + 1):
            px_, py_ = int(round(x + dx * j * 0.8)), int(round(y + dy * j * 0.8))
            if 0 <= px_ < LOGICAL_W and 0 <= py_ < LOGICAL_H:
                out[px_, py_] = (sheen if j == ln else _mix(MID, sheen, 0.45)) + (255,)


def render_frame(spec: RavenSpec, k: int) -> Image.Image:
    st = _state(spec, k)
    img = Image.new("RGBA", (LOGICAL_W, LOGICAL_H), (0, 0, 0, 0))
    out = img.load()
    _draw_branch(out, k % spec.frames, spec.frames, spec)
    _draw_nest(out, spec)
    img.alpha_composite(_bird_layer(spec, k, st))
    _draw_feathers(img.load(), spec, k)
    return _finish(img, spec, k, st)


def _finish(img, spec, k, st=None):
    """Outline, then the unoutlined overlays (weather, moods, glints, sparkles), then upscale."""
    out = img.load()
    n = spec.frames
    # outline: opaque pixels neighbouring transparent ones get a thin rim
    rim = []
    for y in range(LOGICAL_H):
        for x in range(LOGICAL_W):
            if out[x, y][3] == 0:
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < LOGICAL_W and 0 <= ny < LOGICAL_H and out[nx, ny][3]:
                        rim.append((x, y))
                        break
    line = (226, 228, 255) if _flash(spec, k) else OUTLINE
    for x, y in rim:
        out[x, y] = line + (255,)

    _draw_sky(out, spec, k)
    _draw_weather(out, spec, k)
    _draw_drifters(out, spec, k)
    _nest_glints(out, spec, k)
    if st:
        _draw_mood(out, spec, k, st)

    # sparkles: tiny twinkling "shiny things" for starred repos
    for i in range(min(spec.sparkles, 8)):
        a = 2 * math.pi * i / 8 + 0.7
        sx = int(LOGICAL_W / 2 + LOGICAL_W * 0.4 * math.cos(a))
        sy = int(LOGICAL_H / 2 + LOGICAL_H * 0.4 * math.sin(a))
        phase = (k / n * 4 + i / 8.0) % 1.0
        if phase < 0.5:
            for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)) if phase < 0.25 else ((0, 0),):
                if 0 <= sx + dx < LOGICAL_W and 0 <= sy + dy < LOGICAL_H:
                    out[sx + dx, sy + dy] = (255, 226, 140, 255)

    return img.resize((LOGICAL_W * SCALE, LOGICAL_H * SCALE), Image.NEAREST)


def render_gif(spec: RavenSpec, path: str) -> None:
    frames = [render_frame(spec, k) for k in range(spec.frames)]
    first, rest = frames[0], frames[1:]
    first.save(path, save_all=True, append_images=rest, duration=FRAME_MS,
               loop=0, disposal=2, optimize=False, transparency=0)
