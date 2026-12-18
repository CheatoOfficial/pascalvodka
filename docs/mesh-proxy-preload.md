# Mesh shader proxy skipped when another module loaded `d3d12.dll` first

Fixed in 0.9.4. Reported as #76 on a GTX 1070, and the same install explanation as #71.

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

- `larp_gpu::preload_mesh_proxy()` (`crates/larp-gpu/src/meshemu.rs`, called at the top of the Run branch in `apps/larp/src/main.rs`, before `mods::load_mods()`) loads `<exe folder>\d3d12.dll` by full path with `LoadLibraryW`, so it is the first `d3d12.dll` bound by name.
- `meshemu::export` now looks up `MeshemuSkips` / `MeshemuCorner` on the module that `LoadLibraryA("d3d12.dll")` resolves to (the one the delay-loaded imports actually use), not just on a full-path handle.
- Startup log: `mesh shaders: preloaded the d3d12.dll beside the exe before mods patch=true`, then the usual `mesh shaders: ... is loaded: mesh draws are emulated patch=true`.

## Check

1. Launch on a GTX 10 card. The log must show the preload line with `patch=true` and the later `patch=true` line.
2. If it still says `patch=false`, a module loaded System32's `d3d12.dll` before `vodka.exe` reached `main` (for example an OS-level injector). Rename `mods\` temporarily and check the log; report what says `preloaded ... patch=false` or `could not preload`.
3. In the world, mesh draws render and `pipeline::host` logs no `none for this pipeline, the host GPU has no mesh shaders` warnings.

## Workaround before 0.9.4

Temporarily rename the `mods` folder (or remove the plugin that hooks D3D12) so nothing loads System32's `d3d12.dll` before the layer's first D3D12 call.
