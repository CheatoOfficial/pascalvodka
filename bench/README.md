# bench: unattended benchmark series with vodka-bench

`scripts/bench.ps1` measures 45 seconds where the player stands, in a game already running. This folder is for the other case: comparing settings or builds with nobody at the PC. It runs [vodka-bench](https://github.com/vp-fraps/vodka-bench), a separate GPL-3.0-or-later program derived from Kiloutre's open-source benchmark: it starts the game itself on fixed camera shots (time of day and weather held), runs several configurations against a base in alternating order after a warm-up pass, measures each frame from the layer's own log (`LARP_HITCH_MS=1`), compares the pictures with the base's, and writes a report. Authors and changes: `NOTICE`; the exact source of the shipped exe: `SOURCE.txt`.

The folder is filled when the package is built with `-BenchRepo <vodka-bench checkout>` (`scripts\build-release.ps1`), or put into an install with `scripts\package-bench.ps1 -BenchRepo <checkout> -Destination <install>`.

## What it needs

- Windows 10 or 11, and the game folder `Run-Pascal.cmd` uses (asked once if it is not known yet).
- **Python 3.11 or later** ([python.org](https://www.python.org/downloads/), tick *Add python.exe to PATH*) for the series. Without Python, one pass can still be run from `vodka-bench.exe`'s own window.
- A **data folder** on a local disk that is not synced: about 3 GB for the shader cache (some 100,000 files) and 25 MB a pass. The first series asks for it and remembers it; Documents, OneDrive and Synology or Drive folders are refused.

## Running a series

Double-click `Run-Bench.cmd` and pick a series, or from a console:

```
bench\Run-Bench.cmd first-run                  the first time: one warm-up, one pass of the base
bench\Run-Bench.cmd gtx10-settings --dry-run   the passes and the bench's plan, nothing launched
bench\Run-Bench.cmd gtx10-settings             the series itself
```

| Series | What it compares | Time |
|---|---|---|
| `first-run` | The base alone, after a warm-up pass that builds the shader cache. Run it first. | 20-30 min |
| `gtx10-settings` | The base against FSR render scale 0.8, draw distance 90 %, async compute off, one queue, and a control pass (the base again). | about 2 h |

**Leave the PC alone** until it ends: the game starts and closes by itself, about 9 minutes a pass. Quiet mode suspends the programs listed in `tools\calme.json` (never closes them) and sets the High performance power plan, then puts everything back, even after an error. A series stopped halfway resumes at the missing pass when it is run again the same day (`--fresh` starts over; `--name` sets the name).

**What is measured**: the base is this install's `Run-Pascal.cmd`, with frame generation off (generated frames are not the game's frames), plus the player's own F10 settings (`settings.ini`, found in the layer's data folder; `--settings <file>` names another, `--no-settings` uses the bench's). Each configuration adds its own `LARP_*` switches.

**Results**: `<data folder>\series\<name>\rapport.html` (the report; in French for now) and `series.json` (everything, with a verdict per configuration). On a GTX 1080 Ti two identical passes differ by 1.6 to 7 % (0.6 to 2.5 % on the still shots), so only a difference above 3 % that is also beyond the spread of the base's own passes counts. The picture gap is a distance from the base, not a quality: a picture with shadows the base lacks is as far from it as a worse one, so look at the pictures. The draw counts are compared shot by shot, with a warning beyond 10 %, as `scripts/bench.ps1 -Compare` does.

**Your own series**: copy a file of `series\`, change `configs` (`docs\reglages-a-essayer.md`, in French for now, lists switches worth trying) and run it by its name.
