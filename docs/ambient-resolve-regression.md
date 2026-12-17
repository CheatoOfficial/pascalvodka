# Indirect-light resolve regression (flicker, ghost silhouettes)

Fixed in 0.9.1 (`4b45fe80`). Reported as #47, #54, #57 (and likely #46, #50).

## Symptom

On GTX 10 cards with `ambient > 0`, shadows and interiors flicker between lit and black. On camera turns, frame smoothing smears the black frames into dark ghost silhouettes and jagged bands. It looks like a frame generation ghost, but it also happens with frame generation off. Setting `ambient=0` hides the flicker but crushes every shadow to black. That is not a fix.

## Cause

The indirect-light stand-in (`State::ambient` in `crates/larp-gpu/src/draw.rs`, role `Resolve`) must find the lighting image the title's resolve program writes. In 0.9.0 that image sits on a **promoted** descriptor binding. Promoted bindings bypass the standing list, so the host-heap mirror lookup (`HostHeap::mirror`) missed it on ~3 of 4 dispatches. The resolve was then skipped on those frames.

The fix looks promoted bindings up in the stage's promoted tables (`promoted_table_srvs` / `promoted_table_uavs` / bundles), reusing the staged descriptor or the cached slot.

`4b45fe80` did this for the resolve only. The other three roles (`Radiance`, `Air`, `Miss`) read their images through the same `at_slot` and miss them the same way when they are promoted, with nothing logging it. Since `fix/ambient-all-roles` the promoted lookup runs for every role, and the other roles are counted (next section). The other fork (vodka-legacy #128, `a6bac012`) fixed the same bug the other way round, by never promoting the ambient programs' bindings.

## Detect it (one log line)

The renderer logs this every 5 s:

```
larp_gpu::draw: stand-in: the resolve's dispatches over 5 s direct=… indirect=… ran=N failed=M
```

| Build | in-world `failed` |
|---|---|
| broken (0.9.0) | ~70–75% of dispatches, every window |
| fixed | 0 (one window of a few failures at world entry is normal) |

`ran=0 failed=0` means the stand-in is off (`ambient=0`), so the check tells you nothing.

The other roles follow on their own line, only when any of them ran (`air` and the miss rays' are off unless set):

```
larp_gpu::draw: stand-in: the other roles over 5 s radiance_ran=… radiance_failed=… air_ran=… air_failed=… miss_ran=… miss_failed=…
```

Water's miss rays are left alone on purpose and are not counted as failures. A steady `radiance_failed` or `miss_failed` in world is this bug in that role.

`air_ran=0` with `air_failed` equal to every air dispatch is a different, older gap, and normal on every build so far. It is not this bug. The title's air program (`b7de1a805fbbac3c`) has a 3D R11G11B10 image the stand-in writes, but that image sits at no table entry the stand-in reads (its log line `no stand-in for the indirect light: other tables role=Air` shows `Uav(1, 32) -`). None of 181 logs up to 2026-12-18 has an Air `first pass recorded`. Only a change from `air_ran=0` to some value matters.

The live watchdog (`watch-24-7.ps1`) prints `resolve ran N failed M` on every TICK. It raises `WARN REGRESSION` when more than 10% fail.

## Check a candidate build

1. Run with `ambient=6` (the shipped `ambient-live.txt`) and frame generation off, then at 3x.
2. Confirm `failed=0` in world in the log.
3. Capture a full camera turn in daylight and at night (`LARP_CAPTURE_FRAMES` burst, see `visual-regression.md`). Check for no lit/black alternation and no dark silhouettes or bands.

## Recover if it comes back

1. Check the log line above first. If `failed` is high, it is this bug, not frame generation or shaders.
2. Look for whatever changed how the resolve's bindings are made: descriptor promotion, root-signature layout, or a replaced resolve shader. Check `at_slot` in `State::ambient` still reaches the promoted tables, for every role.
3. Stopgap for users: swapping `shader-replace\34fb51b8a0312e82.compute.dxil` back to 0.8.2's file also stopped it (#57), most likely because the old shader does not read the promoted binding. Use it only as a stopgap, not as the fix.
4. Roll back the live install from `E:\LarpVodka\backup\` (keep the exe and `ambient-live.txt` together).

## Related: FSR native render size

FSR native (`upscaler_mode=1.0`) rendered 1920x1072 and stretched it to 1920x1080, because `scaled_size` (`crates/larp-gpu/src/dlss.rs`) kept non-DLSS sizes on the 16-pixel grid. Since `da2d8a67` it renders the whole output like DLSS native. The log's `FSR: the title's upscaler context made … max_render=` should read the output size. The test `fsr_native_renders_the_whole_output` guards it.
