// The C and Objective-C functions Launcher.swift, GameMenu.swift, LauncherSettings.swift and DmHostingController.swift call (CloudSaves.h, DmGameMenu.h, DmRotation.h, save_sync.h's report before Play, the screen's rate). project.yml points SWIFT_OBJC_BRIDGING_HEADER here.
#import "CloudSaves.h"
#import "DmGameMenu.h"
#import "DmRotation.h"
#include "save_sync.h"
int front_screen_max_fps(void);   // front.h, front_ios.m: the Frame rate row offers 40 and 120 only on a 120 Hz screen (LauncherSettings.swift offeredOptions)

// The cheats engine's accessors (dm/host/dm.h, hle_cheats.c) for the in-game menu's cheats page (CheatsPage.swift). Declared here by hand, as front_screen_max_fps is: dm.h is the
// host's own header (it includes the generated game_profile.h) and is not imported into Swift. Each declaration is dm.h's line unchanged, without its comment
// (the DM_CHEAT_* flags dm_cheat_flags_at returns are an unnamed enum there, which Swift does not see: the page repeats their values)
int dm_cheats_found(void);                // A cheat file is loaded (this build's, or another build's on DM_CHEATS_ANY_BUILD)
int dm_cheats_ncheats(void);              // The loaded file's cheats, in file order
const char *dm_cheats_build(void);        // This game's build ID, first 16 hex digits ("" when the main NSO has none)
const char *dm_cheats_version(void);      // this build's display version ("" unknown)
const char *dm_cheats_dir_path(void);     // The cheats folder ("" when neither DM_CHEATS nor DM_ROOT is set or DM_CHEATS is off)
int dm_cheats_nothers(void);              // The .txt files of other builds in the folder
const char *dm_cheats_other(int i);
int dm_cheats_master(void);               // the master switch (off: no cheat runs; kept in the folder's .cheats-off)
void dm_cheats_master_set(int on);
const char *dm_cheat_name_at(int i);
const char *dm_cheat_why_at(int i);       // The disabled state's reason (" (unsupported opcode N)", " (off: ...)"); "" when plain
const char *dm_cheat_section_at(int i);   // the section entry i lies in ("" none)
int dm_cheat_kind_at(int i);              // 0 a plain row (click toggles), 1 master (always on, no toggle), 2 disabled (broken or killed at run time), 3 a label (credits, a section marker)
int dm_cheat_flags_at(int i);             // DM_CHEAT_* of entry i (their values, which the page repeats: CheatsPage.swift)
int dm_cheat_on_at(int i);
void dm_cheat_toggle(int i);              // flips the cheat (an on / off pair as one switch) and rewrites <build ID>.enabled
void dm_cheats_reload(void);              // re-reads the file (the folder is scanned again), so edits during play need no re-launch
