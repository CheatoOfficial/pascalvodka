# Credits

PascalVODKA is an unofficial fork of VODKA with the GTX 10 (Pascal) support of pascal-gtx10 ported onto it. It exists because three projects publish their source under GPL-3.0. This file records the chain.

## This fork

- **PascalVODKA** — maintained by CheatoOfficial and contributors: [CheatoOfficial/pascalvodka](https://github.com/CheatoOfficial/pascalvodka).
  - Ported the GTX 10 pack onto VODKA.
  - Ported MVFG (multi-frame generation on any card) and `LARP_FG_TURN_RESET` (camera-turn reset).
  - Added the Windows system D3D12 runtime selector (`LARP_AGILITY=0`), the `exposure` setting, optional full pipeline retention at startup, the MVFG HUD-less capture, `LARP_HITCH_MS` hitch logging, and `LARP_RESERVE_F5` for the Kerosene trainer.

## Base fork

- **VODKA** — by skuza and contributors (GPL-3.0-or-later): [skuza-oss/vodka](https://github.com/skuza-oss/vodka).
  - The high-performance Windows x64 fork of larp that this repository builds on: its CPU-side speed work, launcher, D3D12 submission path, shader replacements, ultrawide support, controls and PC setup.
  - VODKA's own credit list is reproduced in the [README](README.md#license-and-credits) and remains in force.

## GTX 10 pack (source of the Pascal port)

- **pascal-gtx10** — by cicicitroen and contributors (GPL-3.0): [cicicitroen/pascal-gtx10](https://github.com/cicicitroen/pascal-gtx10).
  - Mesh-shader emulation integration (meshemu corner batches, skip lists, async conversion).
  - The indirect-light stand-in and its live tuning file (`ambient-live.txt`).
  - Clean ray misses (`LARP_RT_MISS`), barycentric/16-bit lowering, and the TEX LAYOUT hang skip.
  - The phone-screen-by-day fix, the far-cascade shadow skip (`GTX10_OMBRES`), the `LARP_LEAVE_OUT` skip list, and the pack launcher.

### pascal-gtx10's credits, carried over

pascal-gtx10's own README names the projects its changes came from or were adapted from. They are credited here as required by that project's license:

- **larp** — the Xbox Series compatibility layer; GPL-3.0. [larpcity/larp](https://github.com/larpcity/larp).
- **meshemu** — by **JamieTheAnything**, GPL-3.0. The mesh-shader emulation that lets Pascal cards run the title's mesh pipelines.
- **VIctory-Hydra** — the indirect-light stand-in adapted for the pack.
- **AMRIATO** — the list of left-out mesh programs used by the skip path.
- **darner-nomesh-patch** — GPL-3.0. The far-shadows option (`GTX10_OMBRES`).

## Other upstream projects credited by VODKA

These projects are credited in VODKA's own credit list; their code, fixes or reference behavior are part of the base this fork inherits. See the [README](README.md#license-and-credits) for what each contributed.

- **VIctory**, by Marvisak and contributors — the original Xbox Series compatibility layer.
- **XCL**, by ivall and contributors — reference for title behavior.
- **Darner**, by TrustNo1 and contributors — mouse and keyboard bindings, 1:1 mouse look, hooks and screen-effect strips.
- **larp (CNF build)** and its contributors — the direct source base of VODKA.
- **Community Enhanced larp** (`gamingwithhomie/larp`) and contributors — ported correctness, stability and performance fixes.
- **VI-Ultrawide**, by outcome — ultrawide and any-resolution support.
- **Universal MFG-Unlocker**, by dashdogy — native DLSS Frame Generation unlock on RTX 20/30/40.
- **OceanDrive**, by SpaYco and contributors — async PSO compilation and shader-heap setup.
- **Upstream `larpcity/larp`** contributors — the CPU/GPU/DXR/shader improvements integrated into VODKA.
- **GIMZZY** — audio crackling fixes, RAM/VRAM leak cures and GPU overlap improvements.
- **DropItLikeItsHot** (`RicerBoy/DropItLikeItsHot`), **MiniXS** (`Androtim/MiniXS`) and **Boxon** (`CaullenOmdahl/Boxon`) — descriptor, watch and worker fixes.

Third-party runtime components keep their own licenses: FSR 3.1 (AMD), DLSS/Streamline (NVIDIA), SDL3 (zlib), and the DirectX Shader Compiler (LLVM/Microsoft).

## Game files

No game files, game code, game assets, saves, caches or proprietary SDK binaries are shipped in this repository. Supply your own copy of the title. Everything here is the compatibility layer's own source and replacement shaders.
