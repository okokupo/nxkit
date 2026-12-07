// The in-game menu: GameMenu.swift builds it, and the gamepad's menu button opens it (DmGamepad.m). It holds the controller layout and the launcher
// settings the running game takes at once (front_ios.m dm_setting_live); the other settings stay on the settings screen before the game starts.
#pragma once
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
void *dm_game_menu(void);   // GameMenu.swift: a retained UIMenu, rebuilt each time it opens
void front_screenshot_take(void);   // front_ios.m: clean async screenshot of the next presented frame → Photos (fallback: DM_ALBUM_DIR / Documents/album)
int dm_pad_layout(void);   // DmGamepad.m: 0 = 2D, 1 = 3D, 2 = Tap (DM_GAME_PAD_LAYOUT's numbers)
bool dm_pad_layout_offered(int layout);   // Tap only in handheld mode
void dm_pad_layout_set(int layout);   // releases every touch first, and is saved for the next start
void dm_gamepad_touch_feedback(bool on);   // DM_TOUCH_HAPTICS
void dm_gamepad_pro_joy_reset(void);   // DmGamepad.m: the mirror toggle changed — drop any sideways-Joy-Con view a pad holds (run19)
void dm_pad_deadzone_refresh(void);   // DmGamepad.m: the deadzone rows changed while the game runs — drops the stick_deadzone cache of the file that reads it
bool dm_setting_live(const char *env, const char *value);   // front_ios.m: value NULL asks whether the running game takes env at once; otherwise applies it
void dm_switch2_ensure_started(void);   // DmGamepad.m: starts the Switch 2 BLE transport once; the launcher calls it so a pad pairs before the game starts
void dm_switch2_live(const char *value);   // DmGamepad.m: the startup screen's Switch 2 controllers switch (DM_SW2) was turned on or off — the transport starts at once, or stops and disconnects every controller

// Switch 2 test view (Launcher.swift): a flat pad snapshot so Swift needs no C struct access
typedef struct dm_s2_test_row { unsigned pid, buttons, caps; unsigned short lx, ly, rx, ry, battery_mv; } dm_s2_test_row;
int dm_switch2_test_rows(dm_s2_test_row *out, int cap);   // DmGamepad.m: fills up to cap rows, returns the pad count
uint64_t dm_switch2_pads_caps(void);   // DmGamepad.m: what the connected pads can press (s2_caps ORed across every device), 0 = none; the in-game menu's paddle rows offer only these
void dm_switch2_paddle_live(const char *env, const char *value);   // pad_switch2_apple.m: the in-game menu changed a paddle slot or combo (GameMenu.swift's v3 combos mirror into UserDefaults)
void dm_switch2_motion_live(int on);   // pad_switch2_apple.m: the DM_SW2_MOTION toggle flipped mid-run (run19)

// The Switch 2 test view's rumble (haptics_apple.m): a pulse or hold-to-rumble through the player's real route
void dm_haptics_apple_test(int p, float lo, float hi, int ms);
void dm_haptics_apple_test_hold(int p, int on, float lo, float hi);   // on = 0 stops it
void dm_haptics_apple_test_off(int p);   // leaving the test page: stop at once
#ifdef __cplusplus
}
#endif
