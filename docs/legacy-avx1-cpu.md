# Legacy CPUs without AVX2 (AVX1 / Ivy Bridge build)

Since 0.9.8 PascalVODKA ships two runtimes in `vodka-win64.zip`:

- `vodka.exe` — the normal x86-64-v3 build (AVX2/FMA/BMI), for Haswell and newer CPUs.
- `vodka-avx1.exe` — a legacy build compiled for `target-cpu=ivybridge` (AVX1 + SSE4.2 + F16C, no AVX2/FMA/BMI). It has no `VODKA-CPU:x86-64-v3;` marker, so it starts on pre-Haswell CPUs.

The title's own code (Xbox Series build 1.0.2.1) also contains AVX2/FMA/BMI/LZCNT/MOVBE instructions, so rebuilding only the runtime is not enough. `tools\ivb\` contains the static AOT translator: it rewrites the title images from your own game copy into AVX1 code (`victory-ivb-<hash16>.dll`) and the loader (`crates/larp-loader/src/windows.rs`) loads them when present.

## Requirements

- CPU: Intel Ivy Bridge or newer without AVX2 (e.g. i7-3770K, i7-4930K, Xeon E5-2696 v2), or any AVX2 CPU (the legacy build also runs on newer CPUs).
- **Sandy Bridge (i5-2500K, i7-2600K) is not supported yet**: those CPUs lack F16C, and the title executes F16C half-float conversions. The translator currently lowers AVX2/FMA/BMI/ADX/LZCNT/MOVBE/SSE4A/CLZERO/MONITORX/MWAITX/EVEX to Ivy Bridge AVX1+SSE4.2+F16C, leaving F16C native.
- Windows 10/11 x64, Python 3.12 on the machine that generates the images (any PC with the game files works; the images can be copied to the legacy PC).

## Generate the translated title images (once per game build)

In a terminal opened in the extracted `vodka-win64` folder:

```bat
tools\ivb\make-ivb-images.cmd "C:\path\to\game folder" "C:\path\to\vodka-win64\cache\images"
```

The wrapper installs the Python requirements (`iced_x86==1.21.0`, `blake3==1.0.12`) for Python 3.12 if they are missing (`py -3.12 -m pip install --user -r tools\ivb\requirements.txt`) and runs `tools\ivb\aot_patch_pe.py`. It reads only the six title PE files from your game folder, prepares them exactly like the runtime (`larp-loader`'s prepare, TLS callback clearing and the Ultra GI repair included), and writes:

- `victory-ivb-b99f876b74d4a77f.dll` (game executable, with the 15 MiB `.ivb` trampoline section)
- `victory-ivb-2d3fbea0ca5034e7.dll`, `victory-ivb-cb71456919aada87.dll`, `victory-ivb-45d7eba75627fecc.dll`, `victory-ivb-f2a1938cf34f2ba6.dll`
- `victory-ivb-f44b2f3a6ef11c20.dll` if `amd_fidelityfx_upscaler_xbox.dll` is present

No game files or translated images are shipped in the release; the images are derived from your own copy and are written where you point `--out-dir`.

The loader looks for `victory-ivb-<hash16>.dll` in `cache\images` (the cache directory's `images` folder), next to it, or in the folder named by `LARP_IVB_DIR`. Set `LARP_NO_IVB=1` to force the stock prepared image instead (only useful on AVX2 CPUs).

## Launch

- **Launcher:** Play as usual. `vodka-launcher.exe` checks the CPU baseline marker; on a CPU lacking x86-64-v3 features it automatically launches the sibling `vodka-avx1.exe` from the same folder. If `vodka-avx1.exe` is missing it shows the missing features and the pointer to this document.
- **Run-Pascal.cmd:** use `Run-Pascal-AVX1.cmd` (sets `VODKA_EXE=vodka-avx1.exe` and calls `Run-Pascal.cmd`), or set `VODKA_EXE` yourself.
- Keep `vodka.exe` and `vodka-avx1.exe` in the same folder. The first launch on the legacy build habitually rebuilds its pipeline cache once; later launches are quick. Do not delete `cache\`.

## How it works

- `tools\ivb\aot_patch_pe.py` decodes every `.pdata` function and leaf gap (CFG + jump tables) of the six images, lowers unsupported instructions with `tools\ivb\ivb_lower.py` (222 instruction forms), rewrites short sites in place and puts longer sequences in a new `.ivb` executable section, then verifies the image with `LoadLibraryExW`. It prints per-image statistics and checks that no unhandled site remains.
- The lowerer uses 128 bytes of per-thread scratch in TEB `gs:[0x1580..0x1600]` (TLS slots 32..47). `larp_loader::reserve_ivb_tls_scratch()` reserves those slots first thing in `main()`; `larp_loader::load()` loads the translated image instead of writing/loading the prepared copy when it exists, falling back to the stock path unchanged.
- Translator source: the AVX1 prototype shared in [skuza-oss/vodka#815](https://github.com/skuza-oss/vodka/issues/815) by `qwowoodkdjdjrrbfj` (GPL-3.0-or-later), adapted for PascalVODKA: no `victory.exe` dependency (BLAKE3 computed in Python), Python preparation matches this fork's `larp-loader` prepare and Ultra GI table repair, CLI arguments and `make-ivb-images.cmd`.

## Validation in this fork

- Generated all six images from game build 1.0.2.1 (Xbox Series 1.0.2.1-CYBERLEEK) with the Python fallback (no pre-prepared cache): 386,540 sites rewritten in the game executable (315,415 out-of-line trampolines, 71,125 in-place) plus the smaller DLLs; `LoadLibraryExW=OK` for every image.
- Loaded the five used `victory-ivb-*.dll` through the patched loader in a live GTX 1080 Ti run: log showed `loading AOT Ivy Bridge translated module` for all five, reached the main menu in ~40 s on the warm cache, entered the world after the world pipeline compile, rendered correctly, and the watchdog tick settled at base 30 / p10 30 (~60 shown), 0 stalls, resolve 0 failures (1508 ran) — build `2422b97c53be-20261219140115`.
- This was tested on an AVX2 host running the AVX1-translated images and the AVX1 runtime; native non-AVX2 hardware validation still needs an Ivy Bridge-class machine.
- Dependency audit for the legacy build: the title's F16C instructions remain native (Ivy Bridge has F16C); no AVX2/FMA/BMI paths remain in the translated images (translator reports zero unhandled sites), and the runtime and bundled C code either compile for Ivy Bridge or choose AVX2 at runtime via CPUID (`xma`, `bcpack`, `safecopy`, `libdeflate`, `opus`).
