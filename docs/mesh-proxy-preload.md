# Mesh shader proxy skipped when another module loaded `d3d12.dll` first

Fixed in 0.9.4 (preload) and 0.9.5 (delay-load notify hook). Reported as #76 and #79 on a GTX 1070.

## Symptom

The world does not render (empty sky and HUD, every mesh pipeline refused), while `d3d12.dll` (698,880 bytes) and the `meshemu\` folder sit beside `vodka.exe`. The log says:

```
INFO larp_gpu::meshemu: mesh shaders: the mesh shader patch's d3d12.dll (cards without mesh shaders) is not loaded patch=false
WARN larp_gpu::pipeline::host: host pipeline: none for this pipeline, the host GPU has no mesh shaders ...
```

Re-extracting the complete zip over the folder does not change it.

## Cause

`vodka.exe` delay-loads `d3d12.dll` by name (`/DELAYLOAD:d3d12.dll`, `apps/larp/build.rs`). Windows' loader returns the **first-loaded module with that base name** for later loads by name, even if it came from another directory. The layer loaded its proxy only when the first D3D12 call came (device creation), after `mods::load_mods()` and title startup. In #76 the log shows `ViceHook.dll` and `Kerosene.asi` from `vodka-win64\mods\` loading right at startup; if a mod, overlay, plugin or hook loads `C:\Windows\System32\d3d12.dll` first, `LoadLibraryA("d3d12.dll")` later returns that system module, the proxy beside `vodka.exe` is never loaded, and every mesh pipeline is refused. The patch test used `GetModuleHandleW(<exe folder>\d3d12.dll)`, which is null in that case.

## Fix

0.9.4 first preloaded the proxy by full path, but #79 showed that is not enough: with `ViceHook`/`Kerosene` loaded, the 0.9.4 log had `preloaded ... patch=true` and later `patch=false`, and the device was still made without mesh shaders. Once **both** System32's and the proxy's `d3d12.dll` are loaded, a later load by base name is not predictable, so the delay-loaded D3D12 imports bound to System32's module.

0.9.5 adds the MSVC delay-load notify hook in `apps/larp/src/delayload.rs`:

- `__pfnDliNotifyHook2` answers `dliNotePreLoadLibrary` for `d3d12.dll` with `larp_gpu::mesh_proxy_module()`: the module handle of `<exe folder>\d3d12.dll` loaded by full path (`crates/larp-gpu/src/meshemu.rs`, cached in a `OnceLock`). Every delay-loaded D3D12 import is resolved through that handle by `delayimp.lib`, no matter what a mod, plugin or overlay loaded first.
- `larp_gpu::preload_mesh_proxy()` (called at the top of the Run branch in `apps/larp/src/main.rs`, before `mods::load_mods()`) loads the same cached module early, so it is also the first `d3d12.dll` in the process.
- `meshemu::export` looks up `MeshemuSkips` / `MeshemuCorner` on that same handle, so `patch()` reflects the proxy the imports are actually using.
- Startup log: `mesh shaders: loaded the d3d12.dll beside the exe path=... patch=true`, then the usual `mesh shaders: ... is loaded: mesh draws are emulated patch=true`.

## Check

1. Launch on a GTX 10 card, with `mods\` present. The log must show `loaded the d3d12.dll beside the exe ... patch=true`, `host device: mesh shaders supported=true`, and the later `... is loaded: mesh draws are emulated patch=true`.
2. If it still says `patch=false`, check `mesh shaders: could not load the d3d12.dll beside the exe` (file missing/unreadable) or `patch=false` on the load line (beside `vodka.exe` is not the mesh proxy). Rename `mods\` temporarily to isolate a plugin and report the log.
3. In the world, mesh draws render and `pipeline::host` logs no `none for this pipeline, the host GPU has no mesh shaders` warnings.

## Workaround before 0.9.4

Temporarily rename the `mods` folder (or remove the plugin that hooks D3D12) so nothing loads System32's `d3d12.dll` before the layer's first D3D12 call.
