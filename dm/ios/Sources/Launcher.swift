// Launcher: the settings screen shown before the game starts (front_ios.m dm_show_launcher). Its settings come from the app's dm/launcher.json (an app of several programs: dm/p<N>/launcher.json),
// which build_ipa.sh writes for this game from dm/games/settings.tsv (dm/games/settings.py): each sets an environment variable the host reads when the game starts. A variable an env file set
// (Documents/env.txt, the bundle's dm/env.txt; main.m lists them in DM_ENV_FILE_KEYS) is shown but kept. Shares the Switch-style card/row system and Basic/Advanced split with the Mac settings
// window (LauncherRow.swift). Choices that differ from the game's default are kept in UserDefaults; Reset to Tested Defaults shows the defaults, and Play then forgets them. DM_LAUNCHER=0 in
// Documents/env.txt starts the game at once with the saved choices; DM_SAVED_CHOICES=0 ignores them (and keeps them).
import SwiftUI
import UIKit
import UniformTypeIdentifiers
import os

private func info(_ key: String) -> Any? { Bundle.main.object(forInfoDictionaryKey: key) }

/// Cloud saves: an iCloud Drive folder shared with the Mac app (chosen in its settings window's
/// Cloud saves row too). The host brings the save in from there when the game starts and
/// sends it there after each save (dm/host/save_sync.h); the folder is a bookmark (CloudSaves.m).
private struct IOSCloudSavesRow: View {
    let checking: Bool
    let folder: String
    let note: String
    let choose: () -> Void
    let clear: () -> Void

    var body: some View {
        HStack(spacing: 12) {
            RowLabel(icon: "icloud", changed: !folder.isEmpty, changedHelp: "已开启云存档") {
                HStack(spacing: 6) {
                    Text("云存档")
                    InfoButton(title: "云存档",
                               text: "在 iCloud 云盘里选一个文件夹，Mac 版的「云存档」也选同一个。游戏启动时存档会同步进来，每次保存后再同步出去；被替换的存档保留在 save-backups 里。")
                }
                if !folder.isEmpty {
                    Text((folder as NSString).lastPathComponent)
                        .font(.footnote).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
                if !note.isEmpty {
                    Text(note).font(.footnote).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 8)
            if folder.isEmpty {
                Button("选择文件夹…", action: choose).disabled(checking)
            } else {
                Menu("更改…") {
                    Button("选择其他文件夹…", action: choose)
                    Button("关闭云存档", role: .destructive, action: clear)
                }
                .disabled(checking)
                .fixedSize()
            }
        }
    }
}

private struct LauncherView: View {
    @ObservedObject var m: LauncherModel
    let play: () -> Void
    @State private var memory = os_proc_available_memory()
    @State private var showS2Test = false
    @State private var inAdvanced = false
    @State private var checking = false
    @State private var check = 0   // which Play the running check is for: one the player went on from without it is dropped
    @State private var report: SaveSyncReport?
    @State private var asking: SaveSyncReport.Step?
    @State private var pickingCloudFolder = false
    @State private var cloudFolder = ""
    @State private var cloudNote = ""
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private static let publisher: String? = LauncherPublisher.read()

    private var advancedChangedCount: Int {
        m.settings.filter { !$0.basic && !m.fixed.contains($0.env) && !$0.isDefault(m.values[$0.env] ?? $0.def) }.count
    }

    private func openAdvanced() {
        if reduceMotion { inAdvanced = true } else { withAnimation(.snappy(duration: 0.24, extraBounce: 0)) { inAdvanced = true } }
    }

    private func closeAdvanced() {
        if reduceMotion { inAdvanced = false } else { withAnimation(.snappy(duration: 0.24, extraBounce: 0)) { inAdvanced = false } }
    }

    var body: some View {
        GeometryReader { geometry in
            // Landscape: the game's tile, name and Play on the left third, the settings beside them; upright (Rotation, an iPad turned), the header above the settings
            if geometry.size.width >= geometry.size.height {
                HStack(spacing: 0) {
                    header(icon: 96)
                        .padding(16)
                        .frame(width: geometry.size.width / 3, height: geometry.size.height)
                    settingsPane.frame(width: geometry.size.width * 2 / 3)
                }
            } else {
                VStack(spacing: 0) {
                    header(icon: 72).padding(.horizontal, 16).padding(.vertical, 12)
                    settingsPane
                }
            }
        }
        .sheet(isPresented: $showS2Test) { NavigationStack { Switch2TestView(sw2: m.values["DM_SW2"]) } }   // attached here, a stable parent: a sheet on the Section's Button lives inside the settings List, whose rows rebuild on every pick - SwiftUI then tears the presented sheet down (the first open closes itself, the second survives once the churn settles)
        .background(Surface.ground.ignoresSafeArea())
        .preferredColorScheme(.dark)
        // Native fileImporter above the landscape/portrait split: presents UIDocumentPickerViewController directly (not embedded as a child of a SwiftUI sheet host), avoids per-row Section modifiers (LNPANDY/NX2Apple#315), and keeps picker identity across orientation changes (seedds/nxnative#3278).
        .fileImporter(isPresented: $pickingCloudFolder, allowedContentTypes: [.folder]) { result in
            switch result {
            case .success(let url):
                if dm_store_cloud_saves(url) {
                    cloudNote = "已保存。按「开始游戏」后，游戏就使用这个文件夹。"
                    refreshCloudSaves()
                } else {
                    cloudNote = "无法记住这个文件夹 — 请换一个试试。"
                }
            case .failure(let error):
                let ns = error as NSError
                if error is CancellationError || (ns.domain == NSCocoaErrorDomain && ns.code == NSUserCancelledError) { return }
                fputs("launcher: cloud-save folder picker failed: \(error.localizedDescription)\n", stderr)
                cloudNote = "无法打开这个文件夹 — 请换一个试试。"
            }
        }
        .confirmationDialog(SaveSyncReport.chooseTitle, isPresented: isAsking(.choose), titleVisibility: .visible, presenting: report) { r in
            Button(r.localLabel(here: "iPhone")) { go(r.localChoice) }
            Button(r.cloudLabel) { go(r.cloudChoice) }
            Button("取消", role: .cancel) {}
        } message: { r in Text(r.chooseMessage(here: "iPhone")) }
        .confirmationDialog(SaveSyncReport.unreadableTitle, isPresented: isAsking(.unreadable), titleVisibility: .visible, presenting: report) { r in
            Button("用这台 iPhone 的存档开始") { go("offline") }   // the mount does not wait for the cloud again
            Button("重试") { DispatchQueue.main.async { start() } }
            Button("取消", role: .cancel) {}
        } message: { r in Text(r.unreadableMessage(here: "iPhone")) }
        .confirmationDialog(SaveSyncReport.missingTitle, isPresented: isAsking(.missing), titleVisibility: .visible, presenting: report) { r in
            Button("重试") { DispatchQueue.main.async { start() } }
            Button("不上传，直接开始") { go("offline") }   // this iPhone's save, not sent: the next start compares again
            Button(r.sendLabel(here: "iPhone"), role: .destructive) { go(r.localChoice) }   // local:none
            Button("取消", role: .cancel) {}
        } message: { r in Text(r.missingMessage(here: "iPhone")) }
        .task {
            while !Task.isCancelled {
                memory = os_proc_available_memory()
                try? await Task.sleep(for: .seconds(2))
            }
        }
        // Rotation turns the screen as soon as it is picked, before Play (front_ios.m dm_rotation_set); the saved pick at once when the screen shows
        .onAppear {
            refreshCloudSaves()
            LanPlay.follow(m)
            if let v = m.values["DM_ROTATION"] { dm_rotation_set(v) }
            switch2Follow(m.values["DM_SW2"], "the startup screen")   // scanning runs from the launcher: a pad pairs before the game starts
        }
        .onChange(of: m.values["DM_NETWORK"] ?? "") { _, _ in LanPlay.follow(m) }
        .onChange(of: m.values["DM_ROTATION"]) { _, v in if let v { dm_rotation_set(v) } }
        .onChange(of: m.values["DM_SW2"]) { _, v in if let v { dm_switch2_live(v) } }   // the Switch 2 controllers switch starts or stops the scan as it is turned (DmGamepad.m dm_switch2_live), not at Play
    }

    private func refreshCloudSaves() {
        var stale: ObjCBool = false
        cloudFolder = dm_cloud_saves_path(&stale) ?? ""
        if stale.boolValue && cloudFolder.isEmpty {
            cloudNote = "之前选的文件夹已无法读取，请重新选择。"
        }
    }

    private func header(icon size: CGFloat) -> some View {
        VStack(spacing: size > 72 ? 14 : 8) {
            GameIcon(art: appIcon().map { Image(uiImage: $0) }, side: size)
            Text((info("CFBundleDisplayName") as? String) ?? "游戏")
                .font(.system(.title, design: .rounded).weight(.bold)).multilineTextAlignment(.center).lineLimit(3)
            Text(([Self.publisher] + ["版本 \((info("CFBundleShortVersionString") as? String) ?? "1.0")"]).compactMap { $0 }.joined(separator: " · "))
                .font(.callout).foregroundStyle(.secondary).lineLimit(1)
            playButton
        }
    }

    private var settingsPane: some View {
        ZStack {
            if inAdvanced {
                advancedPage
                    .transition(reduceMotion ? .opacity : .asymmetric(insertion: .move(edge: .trailing), removal: .move(edge: .trailing)))
            } else {
                mainPage
                    .transition(reduceMotion ? .opacity : .asymmetric(insertion: .move(edge: .leading), removal: .move(edge: .leading)))
            }
        }
        .clipped()
    }

    private var mainPage: some View {
        ScrollView {
            VStack(spacing: 12) {
                Box {
                    ForEach(m.settings.filter { $0.basic && m.visible($0) }) { SettingLine($0, m).equatable() }
                    AccountUserRow(checking: checking)
                    IOSCloudSavesRow(
                        checking: checking,
                        folder: cloudFolder,
                        note: cloudNote,
                        choose: { pickingCloudFolder = true },
                        clear: { dm_clear_cloud_saves(); refreshCloudSaves(); cloudNote = "" }
                    )
                }
                if PrewarmManifestUpdate.available || PrewarmUpload.available {
                    Box {
                        if PrewarmManifestUpdate.available { PrewarmManifestRow() }
                        if PrewarmUpload.available { PrewarmUploadRow() }
                    }
                }
                Box(inset: false) {
                    AdvancedNavRow(changed: advancedChangedCount, open: openAdvanced)
                }
                Switch2TestSection(showTest: $showS2Test)
                Box {
                    HStack(spacing: 12) {
                        RowLabel(icon: "memorychip") { Text("可用内存") }
                        Spacer(minLength: 8)
                        Text(ByteCountFormatter.string(fromByteCount: Int64(memory), countStyle: .memory))
                            .monospacedDigit().foregroundStyle(.secondary)
                    }
                }
            }
            .padding(.horizontal, 16).padding(.vertical, 16)
        }
        .scrollBounceBehavior(.basedOnSize)
    }

    private var advancedPage: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Button(action: closeAdvanced) {
                    Label("返回", systemImage: "chevron.left")
                }
                .accessibilityLabel("返回游戏设置")
                Text("高级设置").font(.headline).lineLimit(1)
                Spacer(minLength: 8)
            }
            .padding(.horizontal, 16).padding(.vertical, 12)
            .background(Surface.ground)
            .overlay(alignment: .bottom) { Divider() }
            ScrollView {
                AdvancedSettingsContent(m: m)
            }
            .scrollBounceBehavior(.basedOnSize)
        }
    }

    @ViewBuilder var playButton: some View {
        let button = Button(action: start) {
            Label("开始游戏", systemImage: "play.fill").font(.system(.title3, design: .rounded).weight(.semibold)).frame(maxWidth: 220)
        }.controlSize(.large).disabled(checking)
        if #available(iOS 26.0, *) { button.buttonStyle(.glassProminent) } else { button.buttonStyle(.borderedProminent) }
        if checking {
            VStack(spacing: 6) {
                HStack(spacing: 6) { ProgressView(); Text("正在检查云存档…").font(.callout).foregroundStyle(.secondary) }
                Button("不用云存档，直接开始") { check += 1; go("offline") }.font(.callout)
            }
        }
    }

    private func isAsking(_ step: SaveSyncReport.Step) -> Binding<Bool> {
        Binding(get: { asking == step }, set: { if !$0 && asking == step { asking = nil } })
    }

    /// Play, once the cloud's save is compared with this iPhone's (save_sync_report, SaveSyncReport): a save that changed on both sides is the player's pick, not the
    /// newer file's, and a cloud save that did not come is said so before the game starts without it.
    private func start() {
        dm_cloud_saves_env()   // DM_SAVE_SYNC from the picked folder, as the game's mount will read it (front_ios.m calls it again at the start)
        let folder = getenv("DM_SAVE_SYNC").map { String(cString: $0) }
        guard let folder, SaveSyncReport.syncEnabled(folder) else { go(nil); return }
        check += 1; checking = true; asking = nil
        let mine = check
        DispatchQueue.global(qos: .userInitiated).async {
            let r = Self.compare(folder: folder)
            DispatchQueue.main.async {
                guard checking, check == mine else { return }   // the player played without it
                checking = false
                switch SaveSyncReport.step(r) {
                case .play(let choice): go(choice)
                case let step: report = r; asking = step
                }
            }
        }
    }

    /// Blocks while the cloud's file downloads (SaveSyncReport.waitMs at most). nil: no report (the host then decides as it always did)
    private static func compare(folder: String) -> SaveSyncReport? {
        // getenv, not ProcessInfo.environment: main.m sets DM_SAVE and applies env.txt after that snapshot
        let slot = AccountUsers.effectiveSlot()
        guard let save = AccountUsers.saveDir(slot: slot) else { fputs("launcher: save sync: no DM_SAVE\n", stderr); return nil }
        var buf = [CChar](repeating: 0, count: 1024)
        let r = save.withCString { savePtr in
            folder.withCString { save_sync_report_user(savePtr, dm_save_title(), $0, Int32(slot), SaveSyncReport.waitMs, &buf, buf.count) }
        }
        guard r == 0 else {
            fputs("launcher: save sync: no report on \(save)\n", stderr)
            return nil
        }
        let line = String(cString: buf)
        fputs("launcher: save sync: \(line)\n", stderr)
        return SaveSyncReport(line: line)
    }

    private func go(_ choice: String?) {
        asking = nil
        AccountUsers.applyToEnv()
        if let choice { setenv("DM_SAVE_SYNC_CHOICE", choice, 1); fputs("launcher: DM_SAVE_SYNC_CHOICE=\(choice)\n", stderr) }
        play()
    }

    private func appIcon() -> UIImage? {
        if let i = UIImage(named: "AppIcon") { return i }
        guard let icons = info("CFBundleIcons") as? [String: Any], let primary = icons["CFBundlePrimaryIcon"] as? [String: Any],
              let files = primary["CFBundleIconFiles"] as? [String], let last = files.last else { return nil }
        return UIImage(named: last)
    }
}

// Shows the launcher over the root view controller and calls done once the settings are in the environment; false (done is not called) when there is no launcher
@_cdecl("dm_show_launcher")
public func dmShowLauncher(_ viewController: UnsafeMutableRawPointer, _ done: @convention(c) () -> Void) -> Bool {
    // a game of several programs (main.m): the running program's settings, in its dm/p<N>
    let dir = getenv("DM_APP_DM").map { URL(fileURLWithPath: String(cString: $0)) } ?? Bundle.main.resourceURL?.appendingPathComponent("dm")
    guard let url = dir?.appendingPathComponent("launcher.json"), let data = try? Data(contentsOf: url) else { return false }
    guard let file = try? JSONDecoder().decode(SettingsFile.self, from: data), !file.settings.isEmpty else { fputs("[RED] launcher: dm/launcher.json cannot be read; starting the game\n", stderr); return false }
    let model = LauncherModel(file.settings)
    gameMenuModel = model   // the in-game menu shows and saves the same choices (GameMenu.swift)
    if ProcessInfo.processInfo.environment["DM_LAUNCHER"] == "0" { fputs("launcher: off (DM_LAUNCHER=0)\n", stderr); model.apply(persist: false); return false }
    let parent = Unmanaged<UIViewController>.fromOpaque(viewController).takeUnretainedValue()
    var host: UIViewController?
    let view = LauncherView(m: model) {
        guard let h = host else { return }
        model.apply()
        LanPlay.finish()
        host = nil
        h.dismiss(animated: false) { done() }
    }
    let h = DmHostingController(rootView: view)
    h.modalPresentationStyle = .fullScreen
    host = h
    parent.present(h, animated: false)
    fputs("launcher: \(file.settings.count) settings shown\n", stderr)
    return true
}

// ---- Switch 2 controller test view (Chen's request 2026-11-12): live button/stick echo without entering the game ----
// Reads the transport through the flat C snapshot (dm_switch2_test_rows): one card per pad, every
// raw button bit highlighted while held, the back paddles GL/GR in their own row, sticks as raw counts.
// The Switch 2 transport follows the startup screen's Switch 2 controllers switch (the row DM_SW2, labelled "Switch 2 手柄") as that screen shows it (LauncherModel values["DM_SW2"]), wherever the screen starts the transport: at its own
// appear, and at the controller test page's. dm_switch2_ensure_started alone reads the environment's DM_SW2, then the saved choice (UserDefaults "launcher.DM_SW2"): after Reset the switch
// is off on the screen while both still say on (reset() changes the screen only, so Quit keeps the saved choice), and the test page's appear brought the scan back. The value goes through
// dm_switch2_live, the call the switch's toggle makes: on starts the transport, off stops it and disconnects every Switch 2 controller. A launcher without the row goes by the environment
// and the saved choice, as before
private func switch2Follow(_ shown: String?, _ page: String) {
    if let v = shown {
        fputs("launcher: Switch 2 controllers: the scan follows the startup screen's switch, DM_SW2=\(v) shown (\(page))\n", stderr)
        dm_switch2_live(v)
    } else {
        fputs("launcher: Switch 2 controllers: no switch on the startup screen, the environment and the saved choice decide (\(page))\n", stderr)
        dm_switch2_ensure_started()
    }
}
private struct Switch2TestView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var tick = 0
    @State private var holding = false
    // The startup screen's Switch 2 controllers switch as it shows it (LauncherModel values["DM_SW2"]); nil in a launcher without that row. The scan follows it (switch2Follow): after
    // Reset the switch is off there while the environment's DM_SW2 and the saved choice still say on
    let sw2: String?
    private var scanning: Bool {
        if let v = sw2 { return (Int(v) ?? 0) != 0 }   // the switch's values as the transport reads them (atoi)
        return true   // no row: the environment and the saved choice decide, as before
    }
    // (label, mask) in reading order; masks from switch2_proto.h, spelled as literals so no C enum import is needed.
    // Model-specific keys (d-pad, C, the rail SL/SR) are added per pad from its caps (s2_caps in switch2_proto.h, via dm_s2_test_row.caps): the grid renders what the pad has, not a fixed one (work order batch 2, 2026-12-02)
    static let baseKeys: [(String, UInt32)] = [
        ("Y", 0x1), ("X", 0x2), ("B", 0x4), ("A", 0x8),
        ("L", 0x400000), ("R", 0x40), ("ZL", 0x800000), ("ZR", 0x80),
        ("+", 0x200), ("−", 0x100), ("LS", 0x800), ("RS", 0x400),
        ("C", 0x4000), ("HOME", 0x1000), ("截屏", 0x2000),
    ]
    static let dpadKeys: [(String, UInt32)] = [("↑", 0x20000), ("↓", 0x10000), ("←", 0x80000), ("→", 0x40000)]
    static let railLKeys: [(String, UInt32)] = [("SL·L", 0x200000), ("SR·L", 0x100000)]
    static let railRKeys: [(String, UInt32)] = [("SR·R", 0x10), ("SL·R", 0x20)]
    static let paddleKeys: [(String, UInt32)] = [("左背键 GL", 0x2000000), ("右背键 GR", 0x1000000)]
    // caps bits (switch2_proto.h): 0x1 GL, 0x2 GR, 0x4 d-pad, 0x8 C, 0x10 rail L, 0x20 rail R
    static func keys(_ caps: UInt32) -> [(String, UInt32)] {
        var keys = baseKeys
        if caps & 0x4 != 0 { keys += dpadKeys }
        if caps & 0x8 != 0 { keys += [("C", 0x4000)] }
        if caps & 0x10 != 0 { keys += railLKeys }
        if caps & 0x20 != 0 { keys += railRKeys }
        return keys
    }

    var body: some View {
        List {
            if pods().isEmpty {
                Section(footer: Text(scanning ? "启动器已开启扫描。按住 Pro 2 顶部 Sync 键直到灯效扫动；连上后此页实时点亮。" : "启动页的「Switch 2 手柄」开关是关的，启动器没有在扫描。点「完成」回到启动页打开它，再进本页。")) {
                    Text("未检测到 Switch 2 手柄").foregroundStyle(.secondary)
                }
            }
            ForEach(Array(pods().enumerated()), id: \.offset) { i, pad in
                Section("手柄 \(i + 1) · \(pad.name) · 电量 \(pad.battery)mV · 掩码 \(String(format: "0x%08x", pad.buttons))") {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 64), spacing: 8)], spacing: 8) {
                        ForEach(Self.keys(pad.caps), id: \.0) { key in
                            let on = pad.buttons & key.1 != 0
                            Text(key.0)
                                .font(.caption.weight(.semibold)).monospacedDigit()
                                .frame(maxWidth: .infinity, minHeight: 34)
                                .background(on ? AnyShapeStyle(.green.opacity(0.8)) : AnyShapeStyle(.gray.opacity(0.2)))
                                .foregroundStyle(on ? .black : .primary)
                                .clipShape(RoundedRectangle(cornerRadius: 8))
                        }
                    }
                    if pad.caps & 0x3 != 0 {   // the back paddles in their own row, only for pads that have them
                        HStack(spacing: 8) {
                            ForEach(Self.paddleKeys, id: \.0) { key in
                                let on = pad.buttons & key.1 != 0
                                Text(key.0)
                                    .font(.caption.weight(.semibold)).monospacedDigit()
                                    .frame(maxWidth: .infinity, minHeight: 34)
                                    .background(on ? AnyShapeStyle(.green.opacity(0.8)) : AnyShapeStyle(.gray.opacity(0.2)))
                                    .foregroundStyle(on ? .black : .primary)
                                    .clipShape(RoundedRectangle(cornerRadius: 8))
                            }
                        }
                    }
                    HStack {
                        stickView("L", pad.lx, pad.ly); Spacer(); stickView("R", pad.rx, pad.ry)
                    }
                }
            }
            Section {   // Section(title) { } + trailing footer: is not a real initializer: the first full iOS build of this view died on it (run 107, 2026-12-02)
                Button("振动 0.5 秒") { dm_haptics_apple_test(0, 1, 0.3, 500) }
                Button {
                } label: {
                    Text(holding ? "松手停止…" : "按住振动").frame(maxWidth: .infinity)
                }
                .simultaneousGesture(DragGesture(minimumDistance: 0)
                    .onChanged { _ in if !holding { holding = true; dm_haptics_apple_test_hold(0, 1, 1, 0.3) } }
                    .onEnded { _ in if holding { holding = false; dm_haptics_apple_test_hold(0, 0, 0, 0) } })
            } header: {
                Text("振动")
            } footer: {
                Text("走游戏同一条振动通道（Player 1，含 Switch 2 的蓝牙）；离开本页自动停止。")
            }
        }
        .navigationTitle("手柄测试").navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { Button("完成") { dismiss() } } }
        .onAppear { switch2Follow(sw2, "the controller test page") }   // the scan follows the switch as the startup screen shows it, not the environment's DM_SW2, which Reset leaves on
        .task {
            while !Task.isCancelled { tick += 1; try? await Task.sleep(for: .milliseconds(100)) }
        }
        .onDisappear { dm_haptics_apple_test_off(0) }   // leaving the page stops the test rumble even if a finger missed the release
    }

    private func stickView(_ label: String, _ x: UInt16, _ y: UInt16) -> some View {
        let dx = Double(Int(x) - 2048) / 1700, dy = Double(Int(y) - 2048) / 1700
        let cx = min(max(dx, -1), 1) * 14, cy = -min(max(dy, -1), 1) * 14
        return VStack(spacing: 4) {
            Circle().frame(width: 44, height: 44).foregroundStyle(.gray.opacity(0.15))
                .overlay { Circle().frame(width: 16, height: 16).foregroundStyle(.blue).offset(x: cx, y: cy) }
            Text("\(label) \(Int(x))·\(Int(y))").font(.caption2.monospacedDigit()).foregroundStyle(.secondary).frame(width: 96)
        }
    }

    // One row per pad via the C flat snapshot (dm_switch2_test_rows): Swift cannot touch the transport's structs directly
    private func pods() -> [(name: String, buttons: UInt32, caps: UInt32, lx: UInt16, ly: UInt16, rx: UInt16, ry: UInt16, battery: UInt16)] {
        guard tick >= 0 else { return [] }   // depend on tick so SwiftUI re-reads every poll
        var rows = (0..<8).map { _ in dm_s2_test_row(pid: 0, buttons: 0, caps: 0, lx: 0, ly: 0, rx: 0, ry: 0, battery_mv: 0) }
        let n = dm_switch2_test_rows(&rows, Int32(rows.count))
        return rows.prefix(Int(n)).map { r in (name(r.pid), r.buttons, r.caps, r.lx, r.ly, r.rx, r.ry, r.battery_mv) }
    }

    private func name(_ pid: UInt32) -> String {
        switch pid {
        case 0x2069: return "Pro Controller 2"
        case 0x2066: return "Joy-Con 2 右"
        case 0x2067: return "Joy-Con 2 左"
        case 0x2073: return "NSO GameCube"
        default: return String(format: "0x%04x", pid)
        }
    }
}

// The test page's entry on the main page. In run19's launcher it was a Section of the settings List; the upstream's main page is a column of cards (LauncherRow.swift Box), so it is
// one navigation row in the AdvancedNavRow's shape now, with the old section's footer as its second line. The sheet stays on LauncherView (a stable parent: a sheet on a row's
// Button lives inside the page, whose rows rebuild on every pick, and SwiftUI then tears the presented sheet down)
private struct Switch2TestSection: View {
    @Binding var showTest: Bool
    var body: some View {
        Box(inset: false) {
            Button(action: { showTest = true }) {
                HStack(spacing: 10) {
                    RowSymbol(name: "gamecontroller").foregroundStyle(.secondary).frame(width: 20)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Switch 2 手柄测试")
                        Text("免进游戏：实时点亮每个按键、摇杆和背键（GL/GR）。").font(.footnote).foregroundStyle(.secondary)
                    }
                    Spacer(minLength: 8)
                    Image(systemName: "chevron.right")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(.tertiary)
                        .accessibilityHidden(true)
                }
                .padding(.horizontal, 10).padding(.vertical, 8).frame(minHeight: 40)
                .contentShape(.rect)
            }
            .buttonStyle(PressRow())
            .accessibilityHint("打开 Switch 2 手柄测试页")
        }
    }
}
