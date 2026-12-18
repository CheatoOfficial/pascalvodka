# Phone screen nearly black in daylight (emissive cap regression)

Fixed in 0.9.1 (`e0cd3783`), scoped to the phone pair in 0.9.2, and lowered to `L^1.5/2048` in 0.9.3 (#72). Reported as #58 and #39, and the dark-phone side of the #56/#57/#68 reports.

## Symptom

Inside a car during the day or at a bright sunset, the phone's screen is almost black: the icons, wallpaper and "Reminders" text are only just visible. The phone bezel, hand, HUD and the rest of the picture look normal. Changing `ambient` (0, 0.8, 6), `raymiss` or `LARP_SKIP_PIPELINES` does not make it usable; frame generation is unrelated. Compare `E:\LarpVodka\shots\live\frame-15765.png` (before) with `frame-14782.png` (after).

## Cause

The phone screen is drawn by program `909d7b7af414d9e0` (`PS_DeferredTextured`, mesh `5cbcffe7dfa18da4`). It writes `emissive = colour * factor` to the G-buffer (mrt5), and deferred lighting multiplies emissive back by the lux level `L` (`3fe821a8916a4564`, computed by `ComputeLuxCompressionInfoSmooth`, `[L, 1/L, 8, 1/8]`, L capped at 256). Stock `factor` is `1/L`, so on screen the UI is its colour times the exposure alone: readable at night, a thousand times darker at noon (L 256 with exposure ~1.97e-4, against L 10.7 with exposure 0.205).

The GTX 10 pack replaced `1/L` with `max(1/L, L^1.5/512)`: factor 8 at L 256 (readable, but bright TV/screens could clip). PR #36 (`ab32ddd2`, shipped in 0.9.0) replaced that with `max(1/L, min(L/4096, 1/64))`. At L 256 the factor is 1/64, so the screen is `4 * 1.97e-4 = 0.00079` linear at noon, against 0.205 in the evening. The cap already binds at L > 64, which includes a bright sunset; the result is a black phone whenever the sky is bright. The formula lives in `crates/larp-shader/src/emit/by_hash/phone_emissive.rs` (three `Code` blocks: `len: 7040`, `fnv: 0x9d88_3fda_e7bb_eed0`, offsets `0x1638`, `0x172c`, `0x176c`), kept out of `CODE` because the same pixel program also draws lamps, taillights and other screens.

## Fix

Restore the ramp at a quarter of the old pack strength: `factor = max(1/L, L^1.5/2048)` - **scoped to the phone screen pipeline only**.

The 909d pixel program is shared: the same deferred-textured pixel shader also draws lamps, taillights and other emissive props (its lamp path). Applying the ramp to every 909d pipeline (0.9.1) made lamps and taillights blow out into huge glare/flare at dusk. Since 0.9.2 the rules live in `by_hash/phone_emissive.rs`, separate from `CODE`, and are enabled by `larp_shader::emit::translate_phone_emissive` / `link_pixel_phone` only for the phone's `(mesh 5cbcffe7dfa18da4, pixel 909d7b7af414d9e0)` pair (gated in `larp-gpu/src/pipeline/host.rs`). Every other 909d draw keeps the title's stock `1/L`.

Exposure also depends on how the game is started: since 0.9.3 the GUI launcher sets the same indirect-light profile as `Run-Pascal.cmd` (`docs/indoor-glare-launcher-profile.md`). Before that, a launcher launch ran with the ambient stand-in off (`stand-in ... ran=0` in #72's log), leaving dark scenes darker and auto exposure higher, which clipped the phone even sooner.

- Unchanged below L = 21 (night and true evening), so night looks the same as stock; 2 at L 256 instead of 1/64 (128x brighter at noon) or 8 (the pack): noon screen luminance is about 0.10 linear (sRGB ~0.35) at the reference exposure 1.97e-4. The earlier `/1024` value (factor 4, ~0.20 linear) over-exposed bright phone screens for players on the title's default exposure/gamma (#72); `/2048` stays readable without clipping even at default exposure.
- The bit trick is `b + b/2 - 0x25400000` (was `0x24c00000` for /1024 and `0x24400000` for /512), in both the `0x1638` and `0x176c` blocks. Exact at powers of two, within 8% between them; `s_max_u32` keeps `1/L` when the ramp is smaller. The derivation is in the comments above the blocks.

## Check

- Visual check: sit in a car in daylight or at sunset with `ambient=6`, open the phone (Up arrow / D-pad Up), and capture with `LARP_CAPTURE` (create a file named `now` in the capture folder). The icons, wallpaper and text must be readable and not clipped.
- Measured on the live GTX 1080 Ti (build `e0cd3783`, save with the in-car phone, in-game 7:40 p.m., XeSS 2x, 30 fps cap, `ambient=6`, skips unchanged): phone-screen interior (crop 542,135–739,453 of the 960x540 frame) mean luminance 3.0 -> 47.6 (0–255), 99th percentile 9.6 -> 132.6, maximum 148.8 (not clipped). Before: `frame-15765.png` on `d14472a7`; after: `frame-14782.png`.
- The log line `phone screen: daylight emissive boost applied to this pipeline only mesh=5cbcffe7dfa18da4 pixel=909d7b7af414d9e0` confirms the scoped patch was applied at pipeline creation. If the phone is dark or over-exposed again in daylight, check that the three blocks in `phone_emissive.rs` are still `max(1/L, L^1.5/2048)` and that a build after the change is running.
- The boost is phone-only; lamps, TV screens and signs keep stock `1/L`. If the phone still clips on default exposure, lower the constant (for example `0x25c00000`, roughly /4096) rather than returning to the 1/64 cap.

## Recover

- Roll back the live executable from `E:\LarpVodka\backup\larp-0.9.0-d14472a7-pr13-allroles.exe` (before this fix) or revert `e0cd3783`.
- Pre-fix and post-fix frames, logs and copies: `E:\LarpVodka\backup\phone-fix-e0cd3783\` and `artifacts\pascalvodka-phone-screen\`.
- The `LARP_SKIP_PIPELINES` workaround discussed in #58 (commenting out the three ray-tracing indirect programs in `Run-Pascal.cmd` / `Jouer-GTX10.cmd`) is not needed for this; leaving those heavy programs enabled brings back indoor grain and can wash the panel out (#68). Keep the skips on the GTX 10 launchers.
