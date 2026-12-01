// The in-game menu, opened by the gamepad's menu button at the top centre (DmGamepad.m): the controller layout, then the settings-screen settings the running game takes at once
// (front_ios.m dm_setting_live), grouped as on the settings screen but without its headings, one row each, so the menu stays short over the game (its text size is fixed: front_ios.m
// startGame). A pick is saved as Play saves it (LauncherModel.choose), so the settings screen shows it at the next start; a setting an env file fixes is shown, not changed. Settings
// that need the next start (language, pipelines, the frame rate and so on), and the sliders, stay on the settings screen, which the menu's title points to.
import UIKit

var gameMenuModel: LauncherModel?   // the settings screen's model (Launcher.swift); nil in an app without one: the menu has the layout only

@_cdecl("dm_game_menu")
public func dmGameMenu() -> UnsafeMutableRawPointer {
    let title = gameMenuModel != nil ? "More settings on the start screen" : ""
    let menu = UIMenu(title: title, children: [UIDeferredMenuElement.uncached { done in done(gameMenuItems()) }])   // built each time it opens, so it shows the current choices
    return Unmanaged.passRetained(menu).toOpaque()
}

private func gameMenuItems() -> [UIMenuElement] {
    let names = ["2D", "3D", "Tap"]
    let layouts = (0..<3).filter { dm_pad_layout_offered(Int32($0)) }.map { l in
        UIAction(title: names[l], state: dm_pad_layout() == l ? .on : .off) { _ in dm_pad_layout_set(Int32(l)) }
    }
    let layout = UIMenu(title: "Controller layout", options: .singleSelection, children: layouts)   // a choice's value shows in its submenu: a subtitle would make each row two lines
    var items: [UIMenuElement] = []
    var placed = false
    if let m = gameMenuModel {
        for section in m.sections {
            var rows: [UIMenuElement] = section == "Controls" ? [layout] : []
            if section == "Controls" { placed = true }
            for s in m.rowsInGame(in: section) where (s.kind == "choice" || s.kind == "toggle" || s.kind == "value") && dm_setting_live(s.env, nil) { rows.append(gameMenuRow(m, s)) }
            if !rows.isEmpty { items.append(UIMenu(options: .displayInline, children: rows)) }
        }
    }
    if !placed { items.insert(UIMenu(options: .displayInline, children: [layout]), at: 0) }
    return items
}

private func gameMenuRow(_ m: LauncherModel, _ s: Setting) -> UIMenuElement {
    let now = m.values[s.env] ?? s.def, fixed = m.fixed.contains(s.env)
    let attributes: UIMenuElement.Attributes = fixed ? .disabled : []
    func pick(_ v: String) { m.choose(s, v); _ = dm_setting_live(s.env, v) }
    if s.kind == "value" {
        // v20: a free numeric field (DM_CHEAT_RES_VALUE): shows the current value, opens a keypad dialog
        let a = UIAction(title: "\(s.label): \(now)", attributes: attributes) { _ in askValue(m, s) }
        if fixed { a.subtitle = "Set in env.txt" }
        return a
    }
    if s.kind == "toggle" {
        let a = UIAction(title: s.label, attributes: attributes, state: now == s.onValue ? .on : .off) { _ in pick(now == s.onValue ? s.offValue : s.onValue) }
        if fixed { a.subtitle = "Set in env.txt" }
        return a
    }
    // The Switch 2 paddle slots follow the pads actually connected (work order batch 2, 2026-12-02): only keys a connected pad could press, the d-pad group only for pads that have one. No pads: the profile's list, as before
    let options: [[String]] = s.env.hasPrefix("DM_SW2_GL_") || s.env.hasPrefix("DM_SW2_GR_") ? paddleChoices(s.options ?? []) : (s.options ?? [])
    let current = options.first { $0[0] == now }?[1] ?? now
    let actions = options.map { o in UIAction(title: o[1], attributes: attributes, state: o[0] == now ? .on : .off) { _ in pick(o[0]) } }
    return UIMenu(title: s.label, subtitle: fixed ? "\(current), set in env.txt" : nil, options: .singleSelection, children: actions)
}

// Paddle-slot choices from what the connected Switch pads can press (dm_switch2_pads_caps): the same value strings the settings ship (s2_paddle_key in switch2_proto.h), so a saved choice keeps working when the pad changes
private func paddleChoices(_ fallback: [[String]]) -> [[String]] {
    let caps = dm_switch2_pads_caps()
    guard caps != 0 else { return fallback }
    var all: [(String, String)] = [("-", "Off"), ("A", "A"), ("B", "B"), ("X", "X"), ("Y", "Y"), ("L", "L"), ("R", "R"),
                                   ("ZL", "ZL"), ("ZR", "ZR"), ("PLUS", "Plus"), ("MINUS", "Minus"), ("LS", "Left stick"), ("RS", "Right stick")]
    if caps & 0x4 != 0 { all += [("LEFT", "D-pad left"), ("UP", "D-pad up"), ("RIGHT", "D-pad right"), ("DOWN", "D-pad down")] }   // S2_CAP_DPAD
    return all.map { [$0, $1] }
}

// v20: a numeric setting's keypad dialog (DM_CHEAT_RES_VALUE). Non-blocking, straight on the main thread - unlike front_text_input,
// which parks the calling (guest) thread on a semaphore and so cannot be used from a UIKit action closure without deadlocking
private func askValue(_ m: LauncherModel, _ s: Setting) {
    let now = m.values[s.env] ?? s.def
    let ac = UIAlertController(title: s.label, message: "1 – \(Int(s.max ?? 4294967295))", preferredStyle: .alert)
    ac.addTextField { f in f.text = now; f.keyboardType = .numberPad }
    ac.addAction(UIAlertAction(title: "OK", style: .default) { _ in
        guard let t = ac.textFields?.first?.text, s.accepts(t) else { return }
        m.choose(s, t)
        _ = dm_setting_live(s.env, t)
    })
    ac.addAction(UIAlertAction(title: "Cancel", style: .cancel))
    var vc: UIViewController?
    for scene in UIApplication.shared.connectedScenes where scene is UIWindowScene {
        for window in (scene as! UIWindowScene).windows where window.isKeyWindow { vc = window.rootViewController }
    }
    while let p = vc?.presentedViewController { vc = p }   // the menu can sit over an already-presented sheet
    guard let vc = vc else { return }
    vc.present(ac, animated: true)
}
