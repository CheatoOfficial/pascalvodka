# bench: unattended benchmark series with vodka-bench

`scripts/bench.ps1` measures 45 seconds where the player stands, in a game already running. This folder is for the other case: comparing settings or builds with nobody at the PC. It runs [vodka-bench](https://github.com/vp-fraps/vodka-bench), a separate GPL-3.0-or-later program derived from Kiloutre's open-source benchmark: it starts the game itself on 26 views along set camera paths (time of day held; the weather is the save's), runs several configurations against a base in alternating order after a warm-up pass, measures each frame from the layer's own log (`LARP_HITCH_MS=1`), compares the pictures with the base's, and writes a report. Authors and changes: `NOTICE`; the exact source of the shipped exe: `SOURCE.txt`.

The folder is filled when the package is built with `-BenchRepo <vodka-bench checkout>` (`scripts\build-release.ps1`), or put into an install with `scripts\package-bench.ps1 -BenchRepo <checkout> -Destination <install>`.

## What it needs

- Windows 10 or 11, and the game folder `Run-Pascal.cmd` uses (asked once if it is not known yet).
- **Python 3.11 or later** ([python.org](https://www.python.org/downloads/), tick *Add python.exe to PATH*) for the series. Without Python, one pass can still be run from `vodka-bench.exe`'s own window.
- A **data folder** on a local disk that is not synced: about 3 GB for the shader cache (some 100,000 files) and about 75 MB a pass. The first series asks for it and remembers it; Documents, OneDrive and Synology or Drive folders are refused.

## Every view, in every series

Every ready series runs the complete scenario, `vodka-complet` (599 s of camera path):

- the 10 views of the standard path: the kitchen, the yard, a road from above and at speed, a night flight to the city, a city street at speed, a crossing, the city centre at night from above, the swamp from above and a swamp village;
- 13 places: under the house, the airport, a road, the lake and its shore, the forest and its floor, a mountain, the sea, a club from outside and inside, the city at noon and at 23:00;
- 3 fast cameras over the forest, the lake and the coast, measured apart as loading tests (hitches, 1 % low).

A pass takes **about 26 minutes** on a GTX 1080 Ti (26 min 12 s measured: loading, the path's warm-up run and the measured run). There is no short mode: a few views are too few to conclude, since a setting can gain in one place and nothing elsewhere. Each configuration gets **at least 3 passes**, after a warm-up pass, and a series has a **control** (the base again). To keep a series to a night, it has fewer configurations, never fewer views or passes.

## Running a series

Double-click `Run-Bench.cmd` and pick a series, or from a console:

```
bench\Run-Bench.cmd first-run                  the first time: one warm-up, one pass of the base
bench\Run-Bench.cmd gtx10-settings --dry-run   the passes and the bench's plan, nothing launched
bench\Run-Bench.cmd gtx10-settings             the series itself
```

| Series | What it compares | Time |
|---|---|---|
| `first-run` | The base alone, after a warm-up pass that builds the shader cache. Run it first. | about 1 h, more the first time |
| `gtx10-settings` | Async compute off, draw distance 90 %, and both together, against the base and a control: three passes each, 16 passes with the warm-up. | about 7 h, a night |

**Leave the PC alone** until it ends: the game starts and closes by itself, about 26 minutes a pass. Quiet mode suspends the programs listed in `tools\calme.json` (never closes them) and sets the High performance power plan, then puts everything back, even after an error. A series stopped halfway resumes at the missing pass when it is run again the same day (`--fresh` starts over; `--name` sets the name).

**What is measured**: the base is this install's `Run-Pascal.cmd`, with frame generation off (generated frames are not the game's frames), plus the player's own F10 settings (`settings.ini`, found in the layer's data folder; `--settings <file>` names another, `--no-settings` uses the bench's). Each configuration adds its own `LARP_*` switches.

## Reading the results

`<data folder>\series\<name>\rapport.html` (the report; in French for now), `vues.csv` (one line per pass and view, for a spreadsheet) and `series.json` (everything, with a verdict per configuration).

- **View by view** (the report's « Vue par vue » section): for each view, the reference is the mean of all the passes set as the base (base and control), with their lowest and highest; each configuration has its gap to it and the lowest and highest of its own passes (green: all its passes above all the reference's; red: all below; grey: within the noise on that view). On a GTX 1080 Ti, async compute off was 3.8 % faster in the kitchen and the same elsewhere: an average over the views hid it.
- **The noise**: the same settings measured twice differ by up to about 2.5 % over a pass on a GTX 1080 Ti, more on a single view (in the kitchen, base and control passes ranged from 21.1 to 24.1 frames a second). So for a single setting, only a difference above 3 % that is also beyond the spread of the base's own passes counts.
- **Small costs add up**: a 1 % loss is still a loss, to count in the total. Settings that look free one by one are also measured together, in an *all together* configuration (as in `gtx10-settings`): free one by one is not always free together. Say "nothing to gain" only after looking at each view.
- **The pictures**: the picture gap is a distance from the base, not a quality: a picture with shadows the base lacks is as far from it as a worse one, so look at the pictures. The title's prompts can show on them (the bench's save leaves the character indoors, near things to use); they move the gap a little from pass to pass, which the base's own passes measure. The draw counts are compared shot by shot, with a warning beyond 10 %, as `scripts/bench.ps1 -Compare` does.

**Your own series**: copy a file of `series\`, change `configs` (`docs\reglages-a-essayer.md`, in French for now, lists switches worth trying; `"settings_set": {"<key>": "<value>"}` in a configuration changes F10 settings of the player's file for it) and run it by its name. Keep `"scenario": "vodka-complet"`, `"short": false`, at least 3 `"repeats"` and a control.
