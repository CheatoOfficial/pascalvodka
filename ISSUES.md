# Compatibility queue

GitHub issues are the live queue; this file is the map. It says which track a report belongs to, what a port
is waiting for, and what a tester can do next. Read [AGENTS.md](AGENTS.md) for the evidence a report needs.

## Tracks

| Track | Issue | Starting point | What counts as verified |
|---|---|---|---|
| **HDD / slow storage** | [#8](https://github.com/CheatoOfficial/pascalvodka/issues/8) | larp #6267 (`3771517c`) asks a file's length once instead of before every DirectStorage read; larp #3784 (`9791c96c`) decodes BCPack in a faster crate. Both are on the `port/078` line. | Same route and settings on a real 7200 rpm HDD: cold load time, asset pop-in, and the count and length of stalls, against the previous build. Then the same with the shader/pipeline cache on an SSD, if you have a small one. |
| **Older CPUs (no AVX2)** | [#9](https://github.com/CheatoOfficial/pascalvodka/issues/9) | A second release build below `x86-64-v3`, plus the static translator from [Elzu400/larp-pascal-ivybridge](https://github.com/Elzu400/larp-pascal-ivybridge) (from allydevs0/unlarp-ivybridge), plus a `d3d12.dll` built without AVX2. | Startup, device creation and world entry on a real non-AVX2 CPU. Emulation is not evidence. |
| **AMD Polaris** | [#6](https://github.com/CheatoOfficial/pascalvodka/issues/6) | 0.8.0 carries upstream's experimental Radeon support (adapter policy, texture remapping, car glass on RX 6000/7000, an `amdxc64.dll` guard). Reproduce on the RX 580 against that first, before any patch of our own. | Cold and warm boot, world entry, a fixed route and screenshots, with the GTX 1080 Ti kept as the regression baseline. |
| **Intel Arc / iGPU** | [#10](https://github.com/CheatoOfficial/pascalvodka/issues/10) | Nothing yet — needs a first log through device creation, shader preparation and world entry, with the adapter and driver. | A report per adapter and driver. An Arc pass does not establish iGPU support. |
| **Lighting / visual** | [#5](https://github.com/CheatoOfficial/pascalvodka/issues/5), [#7](https://github.com/CheatoOfficial/pascalvodka/issues/7) | Sun-shadow tiles, local-light miss forms and the ambient stand-in all landed in 0.7.x. #7 adds a repeatable motel checkpoint. | Same checkpoint, fixed exposure, at night and in direct sun, on the latest build. |
| **Mesh shaders** | [#4](https://github.com/CheatoOfficial/pascalvodka/issues/4) | The proxy no longer builds pipelines on the render thread (0.7.6). | The jail-door checkpoint, with no freeze on first entry. |
| **Startup crash** | [#2](https://github.com/CheatoOfficial/pascalvodka/issues/2) | The release bundles the Agility runtime in `D3D12\`; the log says which runtime it asked for. | A log from a machine that used to fail, through device creation. |

## Ports in the current batch

These are in 0.7.8: validated on the GTX 1080 Ti, then released. Later batches start again at Candidate.

| Port | Upstream | Stage | Note |
|---|---|---|---|
| Texture sharpness under an upscaler | Darp `acf12ab2` | In 0.7.8 | The console sampler's second LOD-bias field now reaches the host. Sampler tests pass. |
| `readfirstlane` upper half | larp #5912 | In 0.7.8 | One of upstream's two sites exists here. No unit test covers it; the in-game run is the check. |
| Zero-format 1D tiling probe | larp #6248 (`342140d2`) | In 0.7.8 | Safety fix; the title never hit it in recent logs. Upstream test included. |
| Sun shadow tile count and list words | larp #6164 (`eab552ed`) | In 0.7.8 | Counts with group-shared adds instead of wave operations, and reads/writes the tile list as `uint`. Fixed shadow lists that overlapped so the sun showed in a few tiles. |
| Texture D3D12 limits | larp #6288 (`97935c84`) | In 0.7.8 | Enforces dimension and mip limits instead of building an invalid layout. |
| DirectStorage file length | larp #6267 (`3771517c`) | In 0.7.8 | HDD track. Asked once at the first read. |
| DirectStorage failure diagnostics | larp #4955 (`49c242ad`) | In 0.7.8 | Names the file and its size in a decompression failure. |
| GPU memory released after locks | larp #6276 (`134918fa`) | In 0.7.8 | Drops the retired slab heap after the pool's lock. |
| Case-insensitive off words | larp #5852 (`d2713d0a`) | In 0.7.8 | `OFF` now reads as `off` in the readers that take a sentinel. |
| Installer converter check | — | In 0.7.8 | The check now requires the converter where the proxy looks, instead of accepting a copy it cannot find. |

### Triaged, not taken yet

| Commit | Why not |
|---|---|
| larp #5963 (`4b281624`) pager spin-loop throttle | 1,228-line rewrite of `pager.rs`; too large to port blind. |
| larp #2027 (`7553af89`) LoadLibraryEx hardening | Touches `kernel.rs` and the HLE host in ways this fork has changed; needs its own validation pass. |
| larp #3438 (`0d8cd4ec`) kept view second chance | Descriptor bookkeeping; candidate for the next batch with a texture test. |
| larp #5841 / #1586 (`cf0996a2`) worker panic recovery | Six files across the pipeline; candidate for the next batch. |
| larp #6271 water fringes, #3784 BCPack decode | Files this fork does not carry (`barriers.rs`, the fast-bcpack crate). |

## Waiting on hardware

| Item | Needs |
|---|---|
| Non-AVX2 build | A tester with a pre-Haswell Intel or pre-Zen AMD CPU |
| Polaris shader path | An RX 470/480/570/580/590 run with driver and VRAM |
| Intel adapter | Any Arc or iGPU log |
| HDD streaming | A cold run from a mechanical drive, with and without an SSD cache |

## Radeon device preflight

Use `vodka.exe gpu-check --adapter <DXGI index>` to check one adapter without starting the title
or falling back to another GPU. The index is DXGI display order, not high-performance order.
Record the printed PCI ID, the driver version, and the result. Exit 0 is a device check, not
a gameplay pass.

On the tested RX 580 (1002:67df, Windows driver 31.0.21925.1001), both the Windows and bundled
Agility 1.620.2 paths reject the adapter at the enhanced-barrier check. Do not bypass it: the
renderer records title texture layouts and queue dependencies with enhanced barriers. An
isolated legacy render-target clear and copy readback passed on this card. The existing indirect
dispatch clamp test also passed all five cases on the RX 580 using a feature-level 12.0 device
and its own legacy barriers. Run it with:

    cargo test --locked -p larp-gpu --lib indirect::tests::amd_hardware_clamp_readback -- --exact --ignored --nocapture

The test dispatches the clamp and reads back its output. The title still needs a legacy backend
or a translation runtime that exposes the required feature.

RDNA testing is separate. Keep the stock shader policy for the first run, then compare a
single candidate path on the same driver and scene. Do not use NoMesh's GTX-only
five-shader list on AMD: the published RX 5700 test lost the device. A successful offline
translation does not establish correct lighting or stability in-game.

## After 0.8.0

- **Shader preparation is slower once.** The rebase changes the translator, so the first launch re-translates every pipeline: about 15 minutes at upstream's default worker count here, about 6 with `LARP_PIPELINE_WORKERS=24` (the tuned launcher now sets it). Later launches reuse the cache.
- **Radeon is upstream's now.** #6 starts from VODKA v0.7.0's experimental support rather than a patch we invent.
