# Diablo III: Eternal Collection (`01001B300B9BE000`)

Update 2.7.7.92380 (v1441792), SDK 8.2.0, NVN. Blizzard's own engine (the survey's Unreal 4 marker in `main` is a false one), FMOD, its data as SNO assets in Blizzard's console packages (`CPKs/*.cpk`, `Update/CPKs/*.cpk`: 37 files, 16 GB). Modules `main` and `sdk` only. Three DLC NSPs (indices 100–102) hold a licence and no content.

On the Mac: the autosave notice, the Blizzard logo movie, the gamma screen, the "New on Nintendo Switch" and patch notices, hero creation (the lit 3D heroes and the class preview movies), naming the hero (`DM_KBD`), the main menu, Normal difficulty, the Act I opening cinematic, then the road into New Tristram as a Wizard: walking, Magic Missile, a zombie killed and experience gained, about seven minutes in play. 60 fps throughout (in play frame p50 16.67 ms, p95 17.0 ms, GPU 5.4 ms p50), sound (6-channel AudioOut), no red line; 2.09 to 2.13 GB resident and 1.85 to 1.86 GB of Metal allocations from the start of play (frame 11,100) to its end (frame 35,100). Offline: the menu shows "Disconnected from Diablo Network", as expected. Not run on the iPhone yet.

## What it needs

The provisional profile's guesses held: no key needed changing. One tool change was needed, general (see [Found on this game](#found-on-this-game)).

| Setting | Where | Why |
|---|---|---|
| `sys_resource 0x1000000` | [`game.tsv`](game.tsv) | the NPDM declares 16 MB of system resource: virtual address memory |
| `tex_flush_upload on`, `tex_dirty_upload on` | [`game.tsv`](game.tsv) | The engine writes texture storage in CPU-cached / GPU-cached pools (flags `0x24`) after initialization. At first use a 2048 × 2048 BC3 texture had 2,829,690 nonzero guest bytes but an entirely zero GPU image. The existing dirty-page upload path makes those writes visible; without it the interface and movies render black. |
| 5 GB layout: `mem_reserve 0x140000000`, `mem_alias 0x118000000`, `mem_stack 0x10000000`, `app_pool 0xCD500000` | `game.tsv` | the game sets no heap; it takes its memory as address regions in the alias region (`nn::os::AllocateAddressRegion`: 0.75 GB from `main+0xa70`, 0.36 GB from `main+0xa36c58` at boot) and maps them. On the Mac they reach alias +3.00 GB in seven minutes of play, within the 4.38 GB alias region |
| `depth_mode zero` | `game.tsv` | the game calls `nvnDeviceSetDepthMode` with near = 0 at boot |
| `shader_groups /CPKs/=cpks /Update/=update` | `game.tsv` | the packages; see [Shaders](#shaders) |

Upstream's profile has no `patches.py`: the rewriter needs no cut. This fork adds one, for its [cheat switches](#cheat-switches-this-fork).

## Shaders

- **Current:** 1,324 (562 vertex, 762 pixel, no compute), from the zlib streams of the packages: [Diablo III's console packages](../../../docs/reference/shaders.md#diablo-iiis-console-packages). The split reads all 16 GB in 26 s.
- The packages start `D4 C3 B2 A1` (version 7) and are not CRI's CPK despite the extension. Each file in them is stored or one zlib stream behind `{u32 decoded length, u16 stored length}`; the game's SNO assets (`0xdeadbeef` headers) are such streams, and the shader assets hold each program as a control section (0x850 bytes) directly followed by its code area. The archive's own tables (bit-packed, with 64-bit name hashes) are not read; the reader is at `main+0x76088c` and `main+0x7611b0` in 2.7.7.
- Each shader is a program of one stage (`#D3@` in `SINGLE_STAGE`): the pairs table pairs every vertex shader with a cover of the pixel shaders' inputs.
- All 34 programs the game asked for on the way to its first menus (dumped with `DM_NVN_SHDUMP` before the reader existed) are among them, 33 in `ClientCommon.cpk`; no draw on the route above asked for a shader the map lacks.

## Mac routes

- Fresh save to hero creation: `DM_KEYS="25:A*4/3"` passes the autosave notice, the logo movie and the gamma screen; the "New on Nintendo Switch" notice comes up at about 45 s and closes with B, then the patch notice with B again (a B pressed while the notice is still fading in does nothing; a B on hero creation is Back). [`smoke.tsv`](smoke.tsv) stops at the first notice.
- Hero creation starts on a random class. A names the hero through the software keyboard: set `DM_KBD=<name>`, or the Mac host waits in its input box. Then A on Start, A on Normal, and Plus then A 2 s later end the Act I cinematic (which of the two did was not checked); the hero stands on the road below New Tristram. The road goes right from the start and then up past a fence; the rock ledge straight up from the start is a dead end.
- Console controls: the left stick moves, A is the first skill (the Wizard's Magic Missile, aimed at the nearest enemy), R a potion.

## Found on this game

General tool changes first needed here; each applies to every game:

- **Diablo III's console packages** (`dm/gfx/tools/d3cpk.py`, `d3cpk_jobs` / `d3cpk_shaders` in `shader_split.py`): [Diablo III's console packages](../../../docs/reference/shaders.md#diablo-iiis-console-packages).

## Open

- Not run on the iPhone. The 5 GB block is near the 6 GB of address space an iPhone without the extended addressing entitlement has; the address regions the game maps there in longer play are not measured.
- Long frames while walking in New Tristram, about four a minute: most are 65 to 131 ms of the game's own CPU work (submit about 3 ms, GPU about 5 ms), a few are first-use pipeline builds (23 to 37 ms). Their cause (streaming SNO assets on the main thread, or the host's file reads) is not measured.
- Only update 2.7.7 is registered; the base game alone (v0) is not checked.
- The archive tables are not read, so no file names or hashes are known; a shader file split across streams would be left out with a red line naming it (none in 2.7.7).

## Cheat switches (this fork)

`patches.py` in this folder is the fork's 46-station cheat runtime-switch system for 2.7.7 `main` (45 live stations, hooked from the patch area's tail). Their engine flags are on a host page that `dm_d3_flags_write` (`dm/host/loader.c`) writes at start and on every toggle in the in-game menu (this profile's `engine_flags on` key asks for it: `game.py` defines `DM_GAME_ENGINE_FLAGS`, which the loader's two branches test instead of a title ID); the rows are `settings.tsv`'s `Game` rows with `ingame=1`, shown in the in-game menu only. The switch meanings are in [`docs/env_switches.tsv`](../../../docs/env_switches.tsv).

| Switch | In-game row | What it switches on |
|---|---|---|
| `DM_CHEAT_QOL` | 便利 | quick identify, craft and enchant, Kanai's Cube without materials, gems to max level, auto-pickup of gold and materials, quick town return (17 stations) |
| `DM_CHEAT_LEVEL` | 升级 | Greater Rift upgrades at max level, the rift floor straight to 150, crit damage 3100 % (3 stations) |
| `DM_CHEAT_DROP` | 掉落 | ancient and legendary drops at 100 %, season-only drops, the Cow Staff (9 stations) |
| `DM_CHEAT_WAR` | 无敌 | unlimited health and resource, one-hit kills, no skill cooldowns, damage × 100,000,000 (15 stations) |
| `DM_CHEAT_RES`, `DM_CHEAT_RES_VALUE` | 资源, 金手指: 资源数值 | gold, blood shards and materials locked at a value (default 1337) (2 stations) |
| `DM_SEASONAL_WORLD`, `DM_SEASON_NUM` | 赛季世界强制, 赛季号 | the offline season: the season 10 spawn gate flag forced on (fixes NPC dialogue and the main quest hanging), and the season number a new seasonal character gets (default 30) |

## The fork's notes before the merge (2026-12-07)

Written on the fork's branch before it merged upstream (a support-only host on upstream revisions `f355131991dd` and `f108343ac5c0`): they record that branch's runs, not upstream's above, and this merged tree has not been run. Upstream's "Not run on the iPhone" is upstream's own record.

### Files and shaders

The tested update's main build ID is `2607a74f5df7754cc0357b5df7e49693`; SDK build ID `3ae34e689d7a35f13cbf42bfd672af8b`. The merged RomFS image is 17,144,417,464 bytes. DLC indices 11, 100, 101 and 102 mount through the existing `DM_AOC_DIR` support; index 11 contains language content. The four add-on images total 5,609,751,673 bytes. Game files, saves and extracted shader packages stay outside this repository.

Blizzard CPK is distinct from CRI CPK. The bounded reader scans `.shd` assets on demand and feeds their checked GLSLC sections to the existing scanner: [Diablo III's console packages](../../../docs/reference/shaders.md#diablo-iiis-console-packages). The census is 1,364 shaders: 585 vertex and 779 pixel. The 30 unique keys observed during the original startup investigation are in this union. Two packet encoding revisions occur among the containers; the newer feedback initializer was checked against this update's decoder at `main+0x762fa0` through `main+0x762fcc` (addresses are observations, not host hooks).

A separate-data IPA needs `Documents/romfs.img` and the numbered images under `Documents/aoc/`. The upstream launcher's existing external-DLC lookup is used unchanged. No game or shader binaries ship in this profile.

### Mac route

Use the updated image and all four add-on images. `DM_LANG=en-US` supplies the English system preference; the game's saved language setting can override it. A normal, non-seasonal Monk save skips first-run gamma and welcome dialogs: A at the title, A on Continue, then A to accept Normal difficulty; B dismisses news dialogs. Move with the left stick, attack with A, open inventory with Plus and the pause menu with Minus. Quit from that menu, then restart a new process to check save readback. `smoke.tsv` supplies a shorter loading route for `scripts/regress.py`; it requires that normal hero in the build's `run/save`, which the harness copies for each run. Never run on the player's only save. (Before the merge: `smoke.tsv` is upstream's route since, a fresh save to hero creation.)

### Lighting

The opening lantern's dark rectangles were traced to soft particles sampling the live depth attachment, rather than to the stencil-cull optimization hint. The shared snapshot path preserves the original light and particle shaders and leaves uniform deferral enabled. Read-only consumer draws reuse a snapshot; depth/stencil writes, clears, barriers, submissions and pass changes expire it. `DM_NVN_FB_SNAP=0` is a diagnostic negative control, not a profile setting. Other shapes and bindless depth feedback remain outside this fix.

2026-11-02 comparison on the support-only host, from copies of the same normal save: [snapshots disabled](../../../docs/images/diablo-iii-depth-feedback-before.jpg), [enabled](../../../docs/images/diablo-iii.jpg). The disabled path shows the black rectangle at the lantern; the enabled path removes it. Both fresh processes load the committed hero without cheats or game-specific main cuts, and log no `[RED]` lines.

### Validation

Historical base-support testing (2026-10-29, before gameplay modifications) used an M1 Max, macOS 26.5.2, Xcode 26.6 and Metal 32023.883. A normal Monk was created, loaded into Overlook Road, moved, attacked, opened inventory and returned to the menu; a new process read the committed hero back. The old unsigned IPA was 85.4 MiB. These historical results and caches do not validate current upstream or its pinned toolchain.

Current-branch validation is recorded separately from those results. The available compiler is Xcode 26.6 / Metal 32023.883, while this upstream revision requires Xcode 27.2 / Metal 32023.922 and macOS 26.6. `DM_ALLOW_OTHER_METAL=1` permits local compatibility testing, without changing the chain lock. No Xcode 27.2 or current-branch physical iPad run is claimed.

On 2026-11-02, over upstream `f355131991dd`:

- The current reader rescanned all 1,364 shaders; its map, facts and pair tables match this profile byte for byte. The current chain (`b7cd656abd7c`) built 1,364/1,364 Mac libraries with the available Metal compiler.
- All 117 Python test files pass (Python 3.13, `backports.zstd`, the existing .NET 10 SDK); the pinned Python lint environment has no new findings. Archive fixtures include scanner dispatch, corrupt metadata, both byte orders and packet encodings.
- The full host test target passes through `CLANG="xcrun clang"` (Apple Clang 21). Metal validation passes depth feedback (18 checks in each encoding mode), queue/stage lifetime (398), color feedback (69), pending pipelines (52), fusion (10), depth/stencil pipelines (286) and primitive restart (37). Disabling snapshots makes seven depth-fixture assertions fail, as expected. These GPU fixtures use Homebrew Clang 19.1.7 with Xcode 26.6's Metal compiler.
- The full D3 regression route passes on the candidate: frame 4,714 in 95 seconds, no crash or new `[RED]` lines, matching zero-to-one depth mode and 585 pipeline bases built without failures. Upstream alone crashes in `keys_hash` at frame 876. Both revisions use this same support-only profile as an external fixture because upstream has no D3 profile. Runs overlapped shader builds; their timings are not performance measurements.
- Pinned LLVM 23.1.4 C lint passes over all 215 sources with the available Xcode 26.6 SDK: 272 baseline findings, no new or fixed-but-still-listed findings. The tool archive's SHA-256 matches the upstream workflow. This still does not test Xcode 27.2's SDK.
- The full GPU target stops at `t_present_crop` in a MetalFX framework assertion (`_outputTextureBarrierStages not set`) on this OS; the remaining full-suite checks are not claimed. The Mac host builds and runs here with the local deployment override `MACOS_MIN=26.0`; no compatibility change is included in the source.

Rebased to upstream `f108343ac5c0` on the same date: its packing/pipeline-cache changes leave the renderer and shader chain unchanged. All 117 Python test files pass again. The latest full D3 comparison also passes (baseline 4,868 frames, candidate 4,914, each 95 seconds; no new RED or depth-mode mismatch). The stage-lifetime crash is intermittent: this baseline run did not trigger it, unlike the earlier runs above. The same MetalFX assertion also reproduces on an untouched `f108343ac5c0` checkout.

### Found on the fork

- [Blizzard CPK shader assets](../../../docs/reference/shaders.md#diablo-iiis-console-packages): indexed reads, first-packet framing and both feedback initializers.
- Stage binds do not consume the other stages: resolve programs when a draw consumes them.
- Depth feedback after opaque rendering: sample a depth snapshot outside its producer pass.

### Open

- **Memory observation from a different, modified local build:** entering the next Nephalem Rift map once trapped after a 4,942,736-byte allocation failed. That build also contained gameplay and screen-aspect changes excluded here. The failing pool and fragmentation remain unknown; this has not been reproduced or fixed on this support-only branch. Raw device reports and saves are not included.
- Later areas, multiplayer, online services, full-session memory use and the current branch on a physical iPad need further testing. Opening-scene success does not establish them.
- The iOS smoke build on Xcode 26.6 cannot compile upstream's `CMMotionManager.deviceMotionBody` use; the API requires the newer SDK. This is a toolchain limit, not a fix included in this profile.
