# meshemu proxy (`d3d12.dll`)

`d3d12.dll` here is the mesh-shader → vertex-shader proxy from the **pascal-gtx10**
pack by **cicicitroen**, built from **meshemu** by **JamieTheAnything** (see `CREDITS.md`).

On a GTX 10 card the layer cannot create mesh-shader pipelines, so this proxy is loaded
beside `vodka.exe` in `bin\` and converts the title's mesh draws into ordinary vertex
draws. Without it the mesh draws are dropped and the world renders mostly empty.

- Source: <https://github.com/cicicitroen/pascal-gtx10>, `meshemu/` at commit
  **`00422be9`** ("meshemu sans gels"): late pipeline builds run on a builder thread instead
  of the thread that records draws. The pack v1.2 binary predates that commit.
- Built here with the pack's own `outils/compiler-meshemu.ps1` (MSVC, `/O2 /GL`, LTCG,
  without `/arch:AVX2`). `meshemu\sync-build.txt` restores the old on-thread builds.
- SHA-256: `51C8824D415F1932FAB3F54CD512F2EFAFEFA5F6F9FBCE9E2772C84814307624`
  (previous, pack v1.2: `52A12D8DCAF4DCECB2091C0E9F06BB28F8D8BE0D58721CA634E8CA19AB5B313C`)
- Redistributed under the same GPL-3.0 terms as the rest of this repository, with the
  upstream credits kept intact.

`scripts/build-release.ps1` copies this file to `bin\d3d12.dll` in the release package.
Replace it only with a proxy built from a newer pack commit, and update the source and hash above.
