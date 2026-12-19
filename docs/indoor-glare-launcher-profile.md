# Indoor glare, star flares and bright specks when launched from the GUI launcher

Fixed in 0.9.3. Reported as #73 (indoor glare, white TV, string-light flares, blue-white specks), and the same missing profile made the daylight phone overexposure in #72 worse.

## Symptom

On a GTX 10 card, launching the game from the GUI launcher's Play button and walking into buildings during the day: string lights and lamps become huge star-burst lens flares, TVs clip white, and dark hallways show scattered blue-white specks ("white grain"). Night scenes and `Run-Pascal.cmd` launches look normal. See the five screenshots on #73.

## Cause

The launcher command builder (`prepare_command` in `launcher/src-tauri/src/process.rs`) set its own `LARP_*` options (paths, upscale/frame generation, RT, overlay) but none of the settings in `Run-Pascal.cmd`'s **light** and **no ray-tracing hardware** sections:

- `LARP_AMBIENT=0.8`, `LARP_AMBIENT_ASIDE=1`, `LARP_AMBIENT_SPECULAR=0`, and `LARP_AMBIENT_LIVE=<exe folder>\ambient-live.txt` - the indirect-light stand-in.
- `LARP_SKIP_PIPELINES=f22a76fcb967ee59,b58eb3ca6ee46427,f607780aa8e502d0` - the three indirect-light programs that walk structures nothing builds and leave white grain indoors.

The reporter's logs for #72 and #73 show the un-tuned launcher path exactly:

```
WARN larp_gpu::draw: reflections' miss program left out for opaque and transparent surfaces (raymiss=1 in LARP_AMBIENT_LIVE runs it)
INFO larp_gpu::draw: stand-in: the resolve's dispatches over 5 s direct=131 indirect=0 ran=0 failed=0
WARN larp_gpu::rt: host ray tracing: a program with query sites runs with its walks (its translation says why) hash="b58eb3ca6ee46427"
WARN larp_gpu::rt: host ray tracing: a program with query sites runs with its walks (its translation says why) hash="f607780aa8e502d0"
WARN larp_gpu::rt: host ray tracing: a program with query sites runs with its walks (its translation says why) hash="f22a76fcb967ee59"
```

With the stand-in off, no RT structures built and no hardware GI, interiors are left dark; the title's auto exposure raises the gain, then lamps, TVs and the boosted phone screen clip and bloom into giant lens flares. The three un-skipped programs then read unbuilt structures and leave the blue-white specks. `Run-Pascal.cmd` users (e.g. Dejier in #72) did not see it because the script sets all five variables.

## Fix

0.9.3's `prepare_command` now sets those five variables for every Play launch, pointing `LARP_AMBIENT_LIVE` at `ambient-live.txt` beside `vodka.exe` when the file exists. `LARP_AMBIENT`, `LARP_AMBIENT_ASIDE`, `LARP_AMBIENT_SPECULAR`, `LARP_AMBIENT_LIVE` and `LARP_SKIP_PIPELINES` are launcher-managed, so stale values from the launcher's own environment are cleared first. Unit test: `play_applies_the_gtx10_lighting_profile` in `launcher/src-tauri/src/process.rs`.

Since 0.9.6 the launcher's Game tab has a **Pascal Lighting Profile** switch (On by default). Turning it Off leaves the four ambient variables unset so the title's own lighting runs (the 0.9.0 Play look outdoors and at night, #88) while `LARP_SKIP_PIPELINES` stays on to keep the white-grain programs out. Unit test: `play_can_turn_the_gtx10_lighting_profile_off`.

## Live F10 lighting preset (0.9.7)

The launcher switch only applies at startup, and the shipped `ambient=6` /
`night=0.9` profile is a Day / indoor compromise: at night it lifts dark areas
uniformly and flattens shadows, while turning it off leaves dark interiors
unlit and clips lamps and windows. Since 0.9.7 the F10 settings menu (Picture
page) has **Lighting preset** (`lighting_preset` in `settings.ini`), applied
live by the layer without a restart:

- `file` (default): follow `ambient-live.txt` (`ambient=` / `night=`) and the
  launcher's profile, as before.
- `day / indoor`: `ambient=6`, `night=0.9` (the shipped profile).
- `night / contrast`: `ambient=1`, `night=0.01` (deep night shadows, lamps and
  wet-road reflections stand out).

The two pairs can be customized to taste with the live-file keys
`preset_day=<ambient>,<night>` and `preset_night=<ambient>,<night>` (defaults
`6,0.9` and `1,0.01`), read again within 0.5 s of an edit. Other live keys
(`specular=0`, `raymiss=1`, `self`, `calm`, ...) are unchanged by the preset.
The choice is saved in the F10 `settings.ini` and read at startup, so a selected
preset survives a restart while `file` returns control to `ambient-live.txt`.
Log lines: `ambient lighting preset: updated live from F10 menu` and
`ambient lighting preset values: updated live`.

## Check

- Launch through the launcher's Play button on a GTX 10 card. The log must have no `reflections' miss program left out` line, the 5-second `stand-in: ...` line must show `ran` above 0, and none of the three hashes above may log `runs with its walks`.
- In game, open F10 -> Picture -> **Lighting preset**: `night / contrast` should deepen outdoor night shadows and contrast within a frame; `day / indoor` should restore interior fill; `file` should match `ambient-live.txt`. Editing `preset_day=` / `preset_night=` in `ambient-live.txt` should change the preset without a restart.
- In the Chapter 3 house in daylight: the TV keeps its picture, string lights have no giant star flares, and dark hallways have no blue-white specks.
- The phone screen is readable outdoors with the 0.9.3 `/2048` ramp (`docs/phone-daylight-regression.md`).

## Workaround before 0.9.3

Start the game with `Run-Pascal.cmd` instead of the launcher's Play button. The script applies the lighting profile; the launcher paths and settings are unchanged.
