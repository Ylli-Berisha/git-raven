# git-raven

A pixel-art raven drawn from your GitHub activity, as a looping GIF for your profile README.

<p align="center"><img src="docs/demo.gif" width="600" alt="A pixel-art raven in flight" /></p>

| Your activity | The raven |
|---|---|
| Top two languages | Colour of the feather sheen (iridescence blends between them) |
| Contributions in the last year | Growth, six stages from fledgling to full raven |
| Current streak | A bright sheen band on the wings for every 7 days (up to 4), and a loop-the-loop in flight once the streak reaches 7 days |
| Yesterday's activity | How it spends its loop: a quiet day means slow wingbeats and a long rest on the branch, a busy day means fast wingbeats and a short rest |
| Its mood | After a day off it dozes on the branch (head tucked, Zzz) before it wakes and flies. After a big day (8+ contributions) it caws, and its eyes glow in your top language's colour |
| Merged PRs and releases this past year | Its nest: a gold coin for every merged PR and a gem for every release, heaped up to 24 and glinting now and then |
| Stars on your repos | Shiny things twinkling around it, because ravens collect them |
| The date | The season: blossom in spring, green in summer, falling leaves in autumn, bare twigs and snow in winter (flipped in the southern hemisphere). The moon in its real phase |
| Today's forecast (optional) | The weather: clouds, rain, snow, mist, or a thunderstorm with lightning. Strong wind tilts the rain and shakes the leaves |

Each loop the raven sits on a branch of an old tree (looking around, blinking, twitching its tail), takes off (shaking loose a feather or two), swoops across the strip flapping and turning, and lands again. The flight path is fitted to the bird's size, so wings and tail never leave the frame. It is drawn in side view the whole time, so there is no cut between resting and flying.

Growth thresholds: 0, 150, 500, 1,500, 4,000 and 10,000 contributions.

## Use it on your profile

1. Make a repo named after your username (`<username>/<username>`) if you don't have one.
2. Copy `.github/workflows/example-profile.yml` into it as `.github/workflows/raven.yml`
   and keep `uses: Ylli-Berisha/git-raven@main` (or point it at your fork).
3. Add the GIF to your profile `README.md`:

```md
<img src="raven/raven.gif" width="600" alt="My raven" />
```

To get today's weather, give the action a place (looked up on
[Open-Meteo](https://open-meteo.com/), free and with no key):

```yaml
      - uses: Ylli-Berisha/git-raven@main
        with:
          weather: auto        # the location on your GitHub profile; or "Oslo", or "59.9,10.7"
```

Leave `weather` out for no weather (the season and the moon still change). If the place
can't be found or the forecast is down, the raven is drawn without weather.

### Counting private repos

Contributions to private repos already count if your profile shows private contributions
(Settings → Public profile → "Include private contributions on my profile"). But the
default Actions token can't see your private repos themselves, so their merged PRs,
releases and languages are left out. To include them, make a
[fine-grained token](https://github.com/settings/personal-access-tokens/new) with
read-only access to all your repositories (Metadata and Pull requests: read; add
Contents: read to count releases too), save it in
your profile repo as the secret `RAVEN_TOKEN`, and pass it:

```yaml
        with:
          token: ${{ secrets.RAVEN_TOKEN || github.token }}
```

Only counts and colours end up in the GIF, never repo names.

It redraws itself every night. Each drawing is saved as `raven/raven-<hash>.gif` and the
workflow points that `src` at it, because GitHub's image cache keys on the path and ignores
`?v=...`: under a fixed name, an old raven can keep showing for a long time.

## Run it locally

```bash
pip install pillow
python -m git_raven --demo -o raven.gif         # sample data, no token needed
python -m git_raven <username> -o raven.gif     # needs GITHUB_TOKEN or `gh auth login`
```

Flags `--stage`, `--streak` and `--yesterday` override the fetched values. `--weather PLACE`
draws today's forecast there, `--sky snow` (or `clear`, `clouds`, `overcast`, `fog`, `rain`,
`storm`) sets the weather by hand, and `--date 2026-10-31` picks the season and moon.

## Develop

```bash
pip install pillow pytest && pytest
```

The renderer (`git_raven/render.py`) draws on a 192x72 grid, scaled 4x to 768x288,
with flat tones and a rim light on the bird, dithered bark on the tree, a thin outline
and a transparent background.

MIT licensed.
