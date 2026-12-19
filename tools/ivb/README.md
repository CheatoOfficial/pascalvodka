# AVX1 (Ivy Bridge) title-image translator

Static AOT translator used by PascalVODKA's legacy CPU mode (`docs/legacy-avx1-cpu.md`).

It decodes the six Xbox Series title PE images from your own game folder, lowers unsupported instructions (AVX2, FMA, BMI1/2, ADX, LZCNT, MOVBE, SSE4A, CLZERO, MONITORX/MWAITX, EVEX forms) to Ivy Bridge AVX1 + SSE4.2 + F16C, adds out-of-line trampolines in a new `.ivb` section, and writes `victory-ivb-<hash16>.dll`. `larp-loader` loads those images when present.

## Usage

From the extracted `vodka-win64` folder:

```bat
tools\ivb\make-ivb-images.cmd "C:\path\to\game folder" "C:\path\to\vodka-win64\cache\images"
```

Or directly:

```bat
py -3.12 -m pip install --user -r tools\ivb\requirements.txt
py -3.12 tools\ivb\aot_patch_pe.py --game-dir "C:\path\to\game" --out-dir "C:\path\to\vodka-win64\cache\images"
```

Options / environment: `--game-dir` (`GTA6_GAME_DIR`), `--out-dir` (`VODKA_IVB_OUT_DIR`), `--prepared-dir` (`VODKA_PREPARED_DIR`, optional folder containing `larp-image-<hash16>.dll` prepared by the runtime; when absent the translator performs the identical preparation in Python, including TLS-callback clearing and the Ultra GI table repair).

## Files

- `aot_patch_pe.py` — PE driver: `.pdata` + leaf-gap decoding, in-place rewrites, trampoline section, `LoadLibraryExW` check.
- `ivb_lower.py` — instruction lowerer (222 forms) and its audit tables.
- `exact_codes.json` — audited instruction-form table.
- `make-ivb-images.cmd` — Windows wrapper.

## Scope and caveats

- Target ISA: Ivy Bridge (AVX1 + SSE4.2 + POPCNT + F16C, no AVX2/FMA/BMI). **Sandy Bridge (i5-2500K etc.) is not supported yet**: the title executes F16C instructions (`VCVTPH2PS`/`VCVTPS2PH`), which Sandy Bridge lacks.
- Tested with game build 1.0.2.1 (`game_scarlett_master.exe` BLAKE3 `b99f876b74d4a77f...`). Other title builds need the translator rerun; RVAs and hashes differ.
- The lowerer reserves TEB `gs:[0x1580..0x1600]` (TLS slots 32..47), reserved by `larp_loader::reserve_ivb_tls_scratch()` at the start of `main()`.
- Images are derived from your game files; nothing proprietary is included here.

## Credit

Based on the AVX1 prototype shared by `qwowoodkdjdjrrbfj` in [skuza-oss/vodka#815](https://github.com/skuza-oss/vodka/issues/815) (GPL-3.0-or-later), adapted for PascalVODKA (no `victory.exe` dependency, Python `blake3` hashing, preparation matching `larp-loader`, Ultra GI repair, CLI and wrapper).
