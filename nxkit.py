#!/usr/bin/env python3
"""nxkit: build an nxnative (https://github.com/seedds/nxnative) iPhone IPA from a Windows PC, with only the Mac part on GitHub Actions.

The work is split three ways:
  PC     prepare  extract the game, rewrite its code modules, split its shaders (what nxnative does before it needs a Mac)
                  and put what the Mac needs in a small encrypted build kit; the game files (RomFS) stay on the PC
  cloud  build    on a GitHub macOS runner: the Metal shader libraries and the app (Xcode), packed as a "slim" IPA without the game files
  PC     merge    the slim IPA + the game files extracted on the PC → the finished IPA

Commands (run on the PC unless noted):
  setup --repo <owner>/<name> [--home DIR]   one time: tools, the nxnative checkout and the kit password (also stored as the repository's KIT_PASSWORD secret)
  game <NSP folder> -k <prod.keys> [options] the whole build: prepare → upload the kit → run the workflow → download → merge
  prepare / build / merge / encrypt / decrypt  the single steps (build runs on the Mac runner)

Everything that leaves the PC is encrypted with AES-256-GCM under the kit password, so a public repository's releases and artifacts show nothing readable.
"""
import argparse, getpass, json, os, re, secrets, shutil, struct, subprocess, sys, tempfile, time, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NXNATIVE_REF = os.environ.get('NXNATIVE_REF', 'bbb8b7acfe47ffcca7bf392c3e21291235674b68')   # nxkit-d3: d3-main-merge2 (tree 382c35ef4afe15) = D3+guest-file+switch2+diagnostics merged with upstream main 976fbd5 (cloud fetches same tree as orphan a0a6e08 on okokupo/nxkit branch nxn-d3-main); NXNATIVE_REPO points checkout at /root/nxkit-home/nxnative-d3
CONFIG = HERE / 'nxkit.local.json'     # home folder, repository and kit password (never committed: see .gitignore)
APP = 'Payload/DmIOS.app/'             # the app folder inside the IPA (dm/ios/tools/build_ipa.sh)
SYSDATA = APP + 'dm/sysdata/'          # system data archives from the player's own firmware (nxkit.py sysdata; the host's hle_fs.c mounts them, patch 0023)
DEFAULT_LANGS = ('zh-Hans', 'zh-Hant')   # the languages looked for in this order when --language is not given: a game that has Simplified Chinese is packed in it, one that has only Traditional Chinese in that (listed in its control data, or shipped unlisted and named in TITLE_LANGUAGES); a game with neither keeps en-US (2026-12-08, Chen: Chinese by default; Traditional Chinese added the same day for games that ship no Simplified Chinese)
TITLE_LANGUAGES = {'01002CD00A51C000': ('zh-Hans',)}   # languages a game ships but does not list (its RomFS holds the language file): Baba Is You, Data/Languages/lang_zhcn.txt
NEEDS_MAC = {   # what profile_guess.py shader_sources reports → why the build boots the game on a Mac
    'glslc_capture': 'it compiles shaders at run time, which the build captures by booting the game on a Mac GPU',
    'vk_capture': 'it generates Vulkan shaders at run time, which the build captures by booting the game on a Mac',
    'gl_capture': 'it puts GLSL shaders together at run time, which the build captures by booting the game on a Mac',
    'ue_decode': 'its Unreal shaders are decoded by booting the game on a Mac',
    'oodle_packs': 'its shader packs are decoded by the game\'s own Oodle in the Mac host',
    'ue_legacy': 'its Unreal paks are decoded by the game\'s own decoder in the Mac host',
}


class KitError(Exception):
    pass


def say(msg):
    print(f'[nxkit] {msg}', flush=True)


# ---- Configuration and tools ----
def load_config():
    if not CONFIG.is_file(): raise KitError(f'run setup first: python {Path(__file__).name} setup --repo <owner>/<name>')
    return json.loads(CONFIG.read_text())


def tool_env(home):
    """The PC's tool environment: the .NET SDK and temporary files under home (so nothing large goes to C:), applied to this process too: Windows finds a child's
    executable through this process's PATH, and tempfile picks its folder from TEMP"""
    home = Path(home)
    (home / 'tmp').mkdir(parents=True, exist_ok=True)
    env = {'TEMP': str(home / 'tmp'), 'TMP': str(home / 'tmp'), 'DOTNET_CLI_HOME': str(home / 'dotnet-home'), 'NUGET_PACKAGES': str(home / 'nuget'),
           'DOTNET_CLI_TELEMETRY_OPTOUT': '1', 'DOTNET_NOLOGO': '1', 'PIP_CACHE_DIR': str(home / 'pip-cache')}
    if (home / 'dotnet').is_dir():
        env['DOTNET_ROOT'] = str(home / 'dotnet')
        env['PATH'] = str(home / 'dotnet') + os.pathsep + os.environ.get('PATH', '')
    os.environ.update(env)
    tempfile.tempdir = None
    return dict(os.environ)


def run(cmd, **kw):
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode: raise KitError(f'{Path(str(cmd[0])).name} {cmd[1] if len(cmd) > 1 else ""} failed (exit code {r.returncode})')
    return r


def gh(*args, capture=False):
    r = subprocess.run(['gh', *map(str, args)], capture_output=True, text=True)   # (stderr always: a failure says why)
    if not capture and r.stdout.strip(): print(r.stdout.strip(), flush=True)
    if r.returncode: raise KitError(f'gh {" ".join(map(str, args[:2]))} failed: {((r.stderr or "") + (r.stdout or "")).strip()[-600:]}')
    return r.stdout.strip() if capture else ''


def checkout(home, ref=None):
    """The nxnative checkout under home, at ref (default: NXNATIVE_REF; main: the newest main); returns (repo path, commit)"""
    repo = Path(home) / 'nxnative'
    url = os.environ.get('NXNATIVE_REPO', 'https://github.com/seedds/nxnative.git')   # nxkit-d3: a merged tree lives as orphan commits on okokupo/nxkit branches (nxn-d3-main)
    if not (repo / '.git').is_dir(): run(['git', 'clone', '-q', '-c', 'core.autocrlf=false', '-c', 'core.eol=lf', url, repo])
    else:
        cur = run(['git', '-C', repo, 'remote', 'get-url', 'origin'], capture_output=True, text=True).stdout.strip()
        if cur != url: run(['git', '-C', repo, 'remote', 'set-url', 'origin', url])   # nxkit-d3: switching between seedds and a local/merged-tree source
    run(['git', '-C', repo, 'config', 'core.autocrlf', 'false']); run(['git', '-C', repo, 'config', 'core.eol', 'lf'])
    try:
        run(['git', '-C', repo, 'fetch', '-q', 'origin'])
    except Exception:
        say('git fetch failed (offline?); continuing with the local clone')
    ref = ref or NXNATIVE_REF
    run(['git', '-C', repo, 'reset', '-q', '--hard', 'origin/main' if ref == 'main' else ref])   # also drops chain_header's rewrite of dm/gfx/nvn/dmsh_chain.h from the last build
    commit = run(['git', '-C', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
    for p in sorted((HERE / 'patches').rglob('*.patch')):   # files a patch creates (any game's) are untracked, so the reset leaves them: removed, or the patch would not apply again
        for m in re.finditer(r'^--- /dev/null\n\+\+\+ b/(\S+)', p.read_text(encoding='utf-8').replace('\r\n', '\n'), re.M):
            (repo / m.group(1)).unlink(missing_ok=True)
    _APPLIED.clear()   # the reset took them out
    apply_patches(repo)   # the general patches, as on the Mac: the PC steps (the shader split) need the Windows fixes; the game's own come once prepare knows the game
    return repo, commit


def load_nxnative(repo):
    """nxnative's NSP script as a module, with the modules main() would load, and the two Mac-only helpers replaced on Windows"""
    repo = Path(repo)
    for d in ('scripts', 'dm/games', 'dm/tools', 'dm/gfx/tools'):
        if str(repo / d) not in sys.path: sys.path.insert(0, str(repo / d))
    import build_ipa_from_nsp as B, game as gamemod, profile_guess as pg, nacp
    B.pg, B.nacp = pg, nacp   # main() sets these globals
    B.PROG.mode = B.progress_mode('auto')
    if os.name == 'nt':
        B.can_clone = lambda d: False   # APFS clones: macOS only (nx_extract then writes full copies)

        def build_nx_extract(repo, work, logs, env):   # the same build as B.build_nx_extract; the executable is nx_extract.exe on Windows
            nx = work / 'tools/nx_extract/nx_extract.exe'
            with tempfile.TemporaryDirectory(prefix='nx_extract_') as t:
                B.run(['dotnet', 'build', repo / 'dm/tools/nx_extract', '-c', 'Release', '-o', t, '-v', 'quiet', '-nologo', '-p:TargetFramework=net8.0', '-p:UseSharedCompilation=false'], logs / 'nx_extract_build.log', env=dict(env, MSBUILDDISABLENODEREUSE='1'))   # no MSBuild node / compiler server left behind: proc_group.py on Windows cannot stop what a command started   # laptop has SDK 8 only; the csproj targets net10 — force net8 (simple tool, no net10-only APIs; fall back to installing .NET 10 SDK if compile fails)
                if not (Path(t) / 'nx_extract.exe').exists(): raise B.BuildError(f'nx_extract built without an executable (see {logs / "nx_extract_build.log"})')
                B.rmtree(nx.parent); shutil.copytree(t, nx.parent)
            return nx
        B.build_nx_extract = build_nx_extract

        def find_nx_extract(repo, env, work=None, logs=None):   # Windows: the committed nx_extract is a Linux/macOS NativeAOT binary; dotnet-build nx_extract.exe from the same in-repo source (.NET 10 SDK installed 2026-11-22; the --source-sha guard is skipped here, safe because we build from the current source ourselves)
            work = work or repo.parent / 'nx_extract_win_build'
            logs = logs or work
            work.mkdir(parents=True, exist_ok=True); logs.mkdir(parents=True, exist_ok=True)
            t = work / 'nx_extract_src_win'
            B.rmtree(t); shutil.copytree(repo / 'dm/tools/nx_extract', t)
            cs = t / 'nx_extract.csproj'
            out = work / 'net10out'
            B.run(['dotnet', 'build', str(cs), '-c', 'Release', '-o', str(out), '-v', 'quiet', '-nologo', '-p:UseSharedCompilation=false'], logs / 'nx_extract_build.log', env=dict(env, MSBUILDDISABLENODEREUSE='1'))   # as above
            return out / 'nx_extract.exe'
        B.find_nx_extract = find_nx_extract
        B.find_nx_extract = find_nx_extract

        def extract_html(nx, keys, dst, base, upd, logs, app, repo):   # nxkit: as B.extract_html (the program's offline HTML pages → <dst>/html/html<n>/, beside the RomFS, where the host looks: hle_web.c), without its key file; about 3 s
            out, tmp = dst / 'html', dst / 'html.partial'
            if out.is_dir(): return
            B.rmtree(tmp); tmp.mkdir(parents=True)
            B.run([nx, keys, base, upd or '-', tmp, '--html'] + B.extract_flags(app), logs / f'extract_html_{dst.name}.log')
            tmp.replace(out)
            pages = sum(1 for _ in out.rglob('*') if _.is_file())
            B.say(f'{pages} offline HTML page files in {out}')
        B.extract_html = extract_html
    return B, gamemod, pg, nacp


def games_dir(p):
    """A DM_GAMES_DIR value for p. dm/games/game.py splits the variable on ':', which a Windows drive letter has: there the path goes without its drive, and the
    working directory is moved to that drive, which every tool inherits"""
    p = Path(p).resolve()
    if os.name != 'nt': return str(p)
    os.chdir(p.anchor)
    return str(p)[len(p.drive):]


# ---- Encryption: AES-256-GCM in 8 MB chunks, key from the password with scrypt ----
MAGIC, CHUNK = b'NXKIT1\0\0', 8 << 20


def _key(password, salt):
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(password.encode())


def encrypt(src, dst, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt = os.urandom(16); aes = AESGCM(_key(password, salt))
    size, done, i = Path(src).stat().st_size, 0, 0
    with open(src, 'rb') as f, open(dst, 'wb') as o:
        o.write(MAGIC + salt)
        while True:
            chunk = f.read(CHUNK); done += len(chunk); last = done >= size
            nonce = os.urandom(12)
            ct = aes.encrypt(nonce, chunk, MAGIC + struct.pack('<QB', i, last))   # the index and the last flag are authenticated: no chunk can be moved or cut off
            o.write(struct.pack('<IB', len(ct), last) + nonce + ct)
            i += 1
            if last: break


def decrypt(src, dst, password):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.exceptions import InvalidTag
    with open(src, 'rb') as f, open(dst, 'wb') as o:
        if f.read(8) != MAGIC: raise KitError(f'{src} is not an nxkit file')
        aes, i = AESGCM(_key(password, f.read(16))), 0
        while True:
            head = f.read(5)
            if len(head) < 5: raise KitError(f'{src} is cut off')
            n, last = struct.unpack('<IB', head); nonce = f.read(12)
            try: o.write(aes.decrypt(nonce, f.read(n), MAGIC + struct.pack('<QB', i, last)))
            except InvalidTag: raise KitError(f'{src}: wrong kit password, or the file is damaged') from None
            i += 1
            if last: break


# ---- PC: prepare the build kit ----
def packed_language(app, want, asked, have):
    """The language to pack and the ones the kit's control data must list. app: the base title ID; want: --language's code (en-US when none was given); asked: --language was given;
    have: the languages control.nacp lists. Without --language the first of DEFAULT_LANGS the game has is packed: Simplified Chinese, else Traditional Chinese (listed, or shipped unlisted and named in TITLE_LANGUAGES); with neither, want is kept.
    A language TITLE_LANGUAGES adds has to be listed in the kit's control data as well: the cloud's launcher settings offer what that file lists and would replace the default
    with the game's first language otherwise (dm/games/settings.py; build_ipa.sh "packing $LD, its first")"""
    extra = [c for c in TITLE_LANGUAGES.get(f'{app:016X}', ()) if c not in have]
    if not asked: want = next((c for c in DEFAULT_LANGS if c in have + extra), want)   # the first of DEFAULT_LANGS the game has; none: want as given
    return want, extra


def list_languages(path, codes, languages):
    """Set the bits of these language codes in a control.nacp's SupportedLanguageFlag (u32 at 0x302C, one bit per language in the LANGUAGES order)"""
    p = Path(path); b = bytearray(p.read_bytes())
    if len(b) < 0x3030: raise KitError(f'{p} is too short to hold SupportedLanguageFlag')
    f = struct.unpack_from('<I', b, 0x302C)[0]
    f |= sum(1 << i for i, (c, _) in enumerate(languages) if c in codes)
    struct.pack_into('<I', b, 0x302C, f)
    p.write_bytes(b)


def windows_aes():
    """Windows has no CommonCrypto (dm/tools/aes.py loads it from macOS's libSystem): AES ECB / CBC decryption through Windows' own bcrypt.dll takes the place of aes.decrypt in this
    process, for every reader that imports it (uepak: the key search and the index of an encrypted Unreal pak). Other systems keep the repository's module"""
    if os.name != 'nt': return
    import ctypes, types
    b = ctypes.WinDLL('bcrypt'); VOID, U32, P = ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER
    b.BCryptOpenAlgorithmProvider.argtypes = [P(VOID), ctypes.c_wchar_p, VOID, U32]
    b.BCryptSetProperty.argtypes = [VOID, ctypes.c_wchar_p, ctypes.c_char_p, U32, U32]
    b.BCryptGenerateSymmetricKey.argtypes = [VOID, P(VOID), VOID, U32, ctypes.c_char_p, U32, U32]
    b.BCryptDecrypt.argtypes = [VOID, ctypes.c_char_p, U32, VOID, ctypes.c_char_p, U32, ctypes.c_char_p, U32, P(U32), U32]
    def ok(r):
        if r: raise ValueError(f'BCrypt status {r:#x}')
    def decrypt(key, data, iv=None):
        if len(key) not in (16, 24, 32) or len(data) % 16 or (iv is not None and len(iv) != 16): raise ValueError('invalid AES key, data or IV length')
        h = VOID(); ok(b.BCryptOpenAlgorithmProvider(ctypes.byref(h), 'AES', None, 0))
        try:
            mode = 'ChainingModeECB' if iv is None else 'ChainingModeCBC'
            ok(b.BCryptSetProperty(h, 'ChainingMode', mode.encode('utf-16-le') + b'\0\0', (len(mode) + 1) * 2, 0))
            k = VOID(); ok(b.BCryptGenerateSymmetricKey(h, ctypes.byref(k), None, 0, key, len(key), 0))
            try:
                out, moved = ctypes.create_string_buffer(len(data)), U32(); ivb = ctypes.create_string_buffer(iv, 16) if iv is not None else None
                ok(b.BCryptDecrypt(k, data, len(data), None, ivb, 16 if iv is not None else 0, out, len(data), ctypes.byref(moved), 0))
                return out.raw[:moved.value]
            finally: b.BCryptDestroyKey(k)
        finally: b.BCryptCloseAlgorithmProvider(h, 0)
    old = getattr(sys.modules.get('aes'), 'decrypt', None)
    shim = types.ModuleType('aes'); shim.decrypt = decrypt; sys.modules['aes'] = shim   # what a later `from aes import decrypt` gets
    for name in ('uepak', 'halley_pack'):   # a reader imported already holds the repository's decrypt under its own name
        m = sys.modules.get(name)
        if m is not None and old is not None:
            for attr in ('decrypt', 'aes_decrypt'):
                if getattr(m, attr, None) is old: setattr(m, attr, decrypt)


def windows_lzo2(env=None):
    """nxkit (Windows): dm/gfx/tools/forge.py decodes the LZO1X chunks of Scimitar / Anvil .forge archives (version 27: Assassin's Creed III Remastered) through liblzo2, which its
    lzo1x_decoder() looks for with ctypes.util.find_library('lzo2'): on Windows that is lzo2.dll on PATH. A 64-bit lzo2.dll is looked for as the file NXKIT_LZO2 names, then in
    <home>/lib/lzo2.dll and beside nxkit.py (lib/lzo2.dll); its folder goes first on PATH, of this process and of the tools nxkit runs. Returns the DLL's path, '' without one:
    a game with such archives then loses their shaders, which prepare reports after the split (shader_split.log)"""
    if os.name != 'nt': return ''
    import ctypes.util
    cfg = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
    cands = [Path(os.environ['NXKIT_LZO2'])] if os.environ.get('NXKIT_LZO2') else []
    cands += [Path(cfg['home']) / 'lib' / 'lzo2.dll'] if cfg.get('home') else []
    cands += [HERE / 'lib' / 'lzo2.dll']
    dll = next((p for p in cands if p.is_file()), None)
    if dll is None:
        found = ctypes.util.find_library('lzo2')
        dll = Path(found) if found else None
    if dll is None:
        say("no lzo2.dll found (only a game with Scimitar / Anvil .forge archives needs one: Assassin's Creed III Remastered, The Ezio Collection, Immortals Fenyx Rising)")
        return ''
    if hasattr(os, 'add_dll_directory'): os.add_dll_directory(str(dll.parent))
    for e in (os.environ, env):
        if e is not None: e['PATH'] = str(dll.parent) + os.pathsep + e.get('PATH', '')
    say(f'lzo2: {dll}')
    return str(dll)


def no_nro_capture(B):
    """nxkit (Windows): nxnative's rewrite() ends in capture_nro: for an NRO its NRR registers and no file holds (dm/tools/nro_collect.py's missing.tsv) it builds the Mac host and boots
    the game. There is no Mac here, so such an NRO is reported instead (the rewrite is kept: the next run reuses it)"""
    orig = B.capture_nro
    def capture_nro(py, repo, exe_dir, out, nro_dir, env, logs, g, provisional):
        missing = Path(nro_dir) / 'missing.tsv'
        rows = [l for l in missing.read_text().splitlines() if l.strip()] if missing.is_file() else []
        optional = set(g.words('nro_optional', '')) if rows else set()   # a newer nxnative's profile key: the hashes of NROs the game does not need
        if [l for l in rows if l.split('\t')[0] not in optional]:
            raise KitError(f'{len(rows)} NRO(s) its NRR registers are in no file ({missing}): capturing one boots the game in the Mac host, which needs a real Mac; '
                           'supply the NRO as a file, or list its SHA-256 in the profile key nro_optional')
        return orig(py, repo, exe_dir, out, nro_dir, env, logs, g, provisional)
    B.capture_nro = capture_nro


def prepare(repo, commit, nsp_dir, keys, kit_zip, package=None, app_name=None, language=None, bundle_id=None, show_fps=True):
    """nxnative's main() (scripts/build_ipa_from_nsp.py) up to the first step that needs a Mac, then the kit. Returns the merge info (also saved as <id>_build/nxkit.json)"""
    B, gamemod, pg, nacp = load_nxnative(repo)
    BuildError = B.BuildError
    if os.name == 'nt': no_nro_capture(B)   # nxkit: B.rewrite ends in capture_nro, which boots the game in the Mac host for an NRO its NRR registers and no file holds
    nsp_dir, keys = Path(nsp_dir).resolve(), Path(keys).resolve()
    if not nsp_dir.is_dir(): raise KitError(f'not a folder: {nsp_dir}')
    if not keys.is_file(): raise KitError(f'no such file: {keys}')
    want_lang = B.language_code(language) if language else 'en-US'
    if not want_lang: raise KitError(f'unknown game language {language!r}')
    env = dict(os.environ); env.setdefault('USER', getpass.getuser()); env.setdefault('J', str(os.cpu_count() or 8))
    py = sys.executable
    if os.name == 'nt': windows_lzo2(env)   # nxkit: Scimitar / Anvil .forge archives decode their LZO1X chunks through a 64-bit lzo2.dll; without it the split leaves their shaders out

    dump = B.pack_dump.is_dump(nsp_dir) and not B.files_with_suffix(nsp_dir, *B.PACKAGE_SUFFIXES)   # a dump folder (extracted game files) instead of NSPs
    if dump:
        app, fam = B.scan_dump(nsp_dir)
        B.say(f'a dump folder: {app:016X}, {len(fam["updates"])} update(s), {len(fam["dlc"])} DLC')
    else:
        with B.package_reader(repo, keys, env) as packages:
            app, fam = B.scan_nsps(nsp_dir, packages.contents)
            packages.check_keys(fam)
    if not dump:
        nsp_local = Path(os.environ['NXKIT_NSP_LOCAL']) if os.environ.get('NXKIT_NSP_LOCAL') else kit_zip.with_name(kit_zip.stem + '-nsz')   # nxkit-d3: decompressed NSPs land on local disk (the SMB share is too slow to write back), rolling-deleted after their extract stages; NXKIT_NSP_LOCAL reuses a previous run's NSPs across restarts. 2026-12-07: a sibling folder, not kit_zip itself (decompress_nsz makes <work>/nsp and <work>/logs; a folder named kit-<tag>.zip made [5/6] fail with PermissionError)
    if os.environ.get('NXKIT_SKIP_AOC'):   # nxkit-d3: also skip the DLC decompress (see the aoc stage below)
        fam['dlc'] = []
    fam = B.decompress_nsz(nsp_dir, app, fam, keys, env, work=nsp_local)
    g = gamemod.by_title(app)
    alias = None if g else B.same_build(nsp_dir, app, fam, keys, repo, env)
    if alias: g = alias[0]; B.say(f'no game profile for {app:016X}, but its main build is game profile {g.id}\'s {alias[1]} ({g.get("name", "")})')
    provisional = g is None
    if provisional:   # as nxnative's main(): survey, then a provisional profile outside the repository (kept: a later run reuses it, and it can be edited by hand). No heap check (it needs a Mac)
        pdir = nsp_dir / f'{app:016X}_build' / 'profile'
        if (pdir / f'{app:016X}' / 'game.tsv').exists(): B.say(f'no game profile for {app:016X}: reusing the provisional profile from the last run (delete it to survey again)')
        else:
            facts = B.survey(nsp_dir, app, fam, keys, repo, py, env)
            facts['survey'] = str(nsp_dir / f'{app:016X}_survey' / 'survey.md')
            B.write_profile(pdir / f'{app:016X}', app, facts)
        profile_keys(pdir / f'{app:016X}' / 'game.tsv', f'{app:016X}')
        os.environ['DM_GAMES_DIR'] = env['DM_GAMES_DIR'] = games_dir(pdir)
        g = gamemod.load(f'{app:016X}')
        B.say('[RED] provisional game profile: values guessed from the survey, the game may not boot')
    B.say(f'game profile: {g.id} ({g.get("name", "")}){" (provisional: " + str(g.dir) + ")" if provisional else ""}')
    apply_patches(repo, g.id)   # the game's own patches (patches/<title ID>): its code patches and split fixes are needed from the rewrite on
    builds, need = g.builds(), g.words('shader_versions')
    have, derived = B.nsp_versions(fam), False
    pkg_ver = package or (g.get('package') if provisional else max(have, key=B.vnum))
    if pkg_ver not in have: raise KitError(f'version {pkg_ver} is not in the folder, which holds {", ".join(sorted(have, key=B.vnum))}')
    if provisional: derived = 'provisional'   # downstream it is handled like a derived profile: its own shader tables, copied into the kit
    elif pkg_ver not in builds: derived = f'{pkg_ver} is not a version game profile {g.id} registers ({", ".join(f"{v} {b["display"]}" for v, b in builds.items())})'
    elif not all(v in have for v in need): derived = f'the folder has no {", ".join(v for v in need if v not in have)}, whose files game profile {g.id}\'s shader tables were made from'
    if alias and not derived: derived = f'title {app:016X} is not game profile {g.id}\'s title {g.title_id:016X}'
    if derived and not provisional: B.say(f'[RED] {derived}: packing {pkg_ver} from a profile derived from it (the game may need the update the profile names to run well)')
    versions = [pkg_ver] if derived else need + ([pkg_ver] if pkg_ver not in need else [])
    work = Path(os.environ['NXKIT_WORK']) if os.environ.get('NXKIT_WORK') else nsp_dir / f'{g.id}_build'   # nxkit-d3: NXKIT_WORK keeps the working tree off a slow NSP share
    env.update(DM_GAME=g.id, DM_ROOT=str(work), WORK=str(work / 'tmp'))
    logs = work / 'logs'
    picks = B.pick_nsps(fam, have, versions)
    ex = work / 'extract'; ex.mkdir(parents=True, exist_ok=True); (work / 'tmp').mkdir(exist_ok=True)
    gb = sum({p.stat().st_size for b, u in picks.values() for p in (b, u) if p}) / 2 ** 30 * 2 + 4   # the extraction, then the finished IPA beside it
    big = None   # nxkit-d3: big artifacts (extract tree, final IPA) spill to the laptop share when the local drive can't hold them; NSPs stay local and roll
    try:
        big = Path('/mnt/laptop-share/d3_build'); big.mkdir(parents=True, exist_ok=True); big_ok = B.free_gb(big) > 100
    except OSError: big_ok = False
    tight = B.free_gb(work) < gb and not all((ex / v).exists() for v in versions)
    if tight and big_ok:
        ex = big / 'extract'; ex.mkdir(parents=True, exist_ok=True)
        B.say(f'[RED] local drive can\'t hold the extract tree (~{gb:.0f} GB): extraction goes to {ex} (share); NSPs stay local and roll')
    elif tight:
        raise KitError(f'less than {gb:.0f} GB free on the drive of {work}')

    B.PROG.plan(5 + len(versions))
    B.PROG.stage('build nx_extract')
    nx = (B.find_nx_extract(repo, env, work, logs) if os.name == 'nt' else B.find_nx_extract(repo, env))   # nxkit-d3: Route B ships a committed native binary (sha-verified); Windows has no binary so it dotnet-builds nx_extract.exe instead
    B.PROG.end()
    dirs = {}
    for v in versions:
        dirs[v] = (B.extract_dump(ex, v, (lambda b, u: u or b)(*picks[v]), app) if dump else B.extract(nx, keys, ex, v, *picks[v], logs, app, repo))   # a9daba5c: extract(nx, keys, ex, name, base, upd, logs, app, repo): no cmp_dir / g; the repo last
        if not dump: B.extract_html(nx, keys, dirs[v], *picks[v], logs, app, repo)   # nxkit: the offline HTML pages beside the RomFS (the launcher menu page of Assassin's Creed III Remastered: without it the host answers RES_FAIL and the launcher aborts)
        u = picks[v][1]   # nxkit-d3 rolling cleanup: this version's update package is consumed by its own extract; the base is shared and freed after the loop
        if u and u.resolve().parent == (nsp_local / 'nsp'): B.say(f'extract done with {u.name}, freeing it'); u.unlink()
    for p in [fam['base']]:   # nxkit-d3 rolling cleanup: the base package is fully consumed by the extracts above
        if p.resolve().parent == (nsp_local / 'nsp'): B.say(f'extract done with {p.name}, freeing it'); p.unlink()
    bad = [f'{v}: {x}' for v in versions for x in B.build_mismatch(dirs[v], v, g)] if provisional or not derived else []
    if bad and provisional: raise KitError(f'not the builds provisional game profile {g.id} registers: {"; ".join(bad)}')
    if bad:
        derived = f'not the builds game profile {g.id} registers: {"; ".join(bad)}'
        B.say(f'{derived}: packing {pkg_ver} from a profile derived from it')
        versions, dirs = [pkg_ver], {pkg_ver: dirs[pkg_ver]}
    if derived and not provisional:
        pdir = nsp_dir / f'{app:016X}_build' / 'profile'
        disp = B.derive_profile(g, pdir / g.id, pkg_ver, dirs[pkg_ver], g.words('modules'), app)
        profile_keys(pdir / g.id / 'game.tsv', g.id)
        os.environ['DM_GAMES_DIR'] = env['DM_GAMES_DIR'] = games_dir(pdir)
        os.environ['DM_GAMES_FIRST'] = env['DM_GAMES_FIRST'] = '1'
        g = gamemod.load(g.id)
        B.say(f'derived game profile for {pkg_ver} ({disp}): {g.dir}')
    sv = versions if derived else need
    game = dirs[pkg_ver]
    src = pg.build_sources(game / 'ExeFS', game / 'RomFS', g.words('modules'))
    gfx = src['graphics'][0]
    on = {'glslc_capture': gfx == 'nvn', 'vk_capture': gfx == 'vulkan', 'gl_capture': gfx == 'gl', 'ue_decode': gfx == 'nvn', 'oodle_packs': gfx == 'nvn', 'ue_legacy': gfx == 'nvn'}
    capdir = os.environ.get('DM_GLSLC_CAPTURE', '')   # nxkit: the outputs (*.glslc) of a GLSLC capture made on a Mac elsewhere, which shader_split.py reads beside the RomFS (its DM_GLSLC_CAPTURE): the capture is the one Mac step a folder can stand in for
    supplied = {'glslc_capture'} if capdir and src['glslc_capture'][0] else set()
    if supplied:
        if not sorted(Path(capdir).glob('*.glslc')): raise KitError(f'DM_GLSLC_CAPTURE names {capdir}, which holds no *.glslc output')
        B.say(f'GLSLC capture: the outputs in {capdir} stand in for the Mac capture ({src["glslc_capture"][1]})')
    if os.name == 'nt' and not (game / 'RomFS').is_dir(): B.say("[RED] the extraction has no RomFS folder (it is a RomFS.img): profile_guess.build_sources saw neither the RomFS nor the loose NROs' imports, so NEEDS_MAC is decided from main alone")   # nxkit: profile_guess.romfs_nro_imports walks a folder
    mac = [why for k, why in NEEDS_MAC.items() if on[k] and src[k][0] and k not in supplied]
    if mac: raise KitError(f'this game can\'t be built without a real Mac: {"; ".join(mac)}')
    if gfx == 'gl': raise KitError('OpenGL games are not supported by nxkit yet (their GLSL is spread over the RomFS and main)')

    if os.environ.get('NXKIT_SKIP_AOC'):   # nxkit-d3: slim-test kits carry no DLC content; skip the DLC decompress + aoc extract (disk-critical runs); the final merge needs aoc and must run without this
        fam['dlc'] = []
        B.say('NXKIT_SKIP_AOC: skipping DLC decompress + aoc extract (kit carries no DLC content)')
    aoc = B.extract_aoc(nx, keys, repo, work, app, fam, logs) if fam['dlc'] else []
    for _, _, p in fam['dlc']:   # nxkit-d3 rolling cleanup: the DLC packages are consumed
        if p.resolve().parent == (nsp_local / 'nsp'): B.say(f'aoc done with {p.name}, freeing it'); p.unlink()
    base = next((dirs[v] for v in versions if picks[v][1] is None), dirs[versions[0]])
    app_name = app_name or nacp.name(base / 'control.nacp')
    if not app_name: raise KitError(f'no game name in {base / "control.nacp"}: give --app-name')
    bundle_id = bundle_id or f'org.nxnative.{app:016x}'
    app_version = nacp.version(game / 'control.nacp') or nacp.version(base / 'control.nacp')
    have = nacp.languages(game / 'control.nacp') or nacp.languages(base / 'control.nacp')
    want_lang, extra_lang = packed_language(app, want_lang, bool(language), have)
    lang = B.game_language(want_lang, bool(language), have + extra_lang)
    B.say(f'app name: {app_name}; version: {app_version or "1.0"}; bundle ID: {bundle_id}; language: {lang}')

    patched = work / f'patched_{pkg_ver}'
    g = B.rewrite(py, repo, game / 'ExeFS', patched, env, logs, g, provisional) or g
    B.chain_header(py, repo, env, logs)
    if derived: B.provisional_prep(py, repo, env, logs, g)   # a9daba5c (upstream 6db3546b) has no refine_after_rewrite: the host charges the used memory it reports (hle_svc.c used_beside_heap); the profile keeps its mem_used
    uedec = False
    if gfx == 'nvn':   # as nxnative's main(): the Unreal shader code archives of the paks go into <version dir>/ue_shaders before the split reads them (decode_ue_shaders). profile_guess.py counts them off the extraction's RomFS, which this tree packs into RomFS.img, so src['ue_decode'] above (given the RomFS folder, which is not there) stays False. A game without such a pak runs nothing new
        sys.path.insert(0, str(repo / 'dm/gfx/tools')); import uepak
        ue_romfs = str(B.rfs.source(game))
        uedec = bool(uepak.unreal_paks(ue_romfs, inline=False, mains=[game / 'ExeFS' / 'main']))   # the pak archives only, what the split's own check stops on; IoStore shader libraries stay as before
    if uedec:
        windows_aes()
        B.PROG.add(1)
        def no_mac(*a, **k): raise KitError("this game's Unreal shaders are Oodle-compressed or kept in IoStore libraries: decoding them needs a real Mac, which nxkit has none of")
        B.build_mac_host = B.boot_mac = no_mac   # decode_ue_shaders reaches a host only for those; the LZ4 archives of Unreal Engine 4.26 and later (Little Nightmares III) are decoded by uepak.py itself
        B.decode_ue_shaders(repo, {v: dirs[v] for v in sv}, pkg_ver, patched, work, env, logs, g)
    shader_profile = False   # a registered profile without committed shader tables: the split writes them into a shader-only working profile (as nxnative's main()), which the kit carries like a derived one
    if gfx == 'nvn':
        own = bool(provisional or derived)   # as nxnative's main(): the shader tables come from this build's split (provisional / derived); a registered profile's are checked otherwise
        write_tables = own
        if not own and not g.table('shader_map.tsv').is_file():
            pdir = work / 'profile'
            B.derive_profile(g, pdir / g.id, pkg_ver, game, g.words('modules'), app, shader_only=True)   # derived stays off: the registered build status and the strict unreadable-file checks remain in effect
            os.environ['DM_GAMES_DIR'] = env['DM_GAMES_DIR'] = games_dir(pdir)
            os.environ['DM_GAMES_FIRST'] = env['DM_GAMES_FIRST'] = '1'
            g = gamemod.load(g.id)
            write_tables = shader_profile = True
        B.split_shaders(py, repo, [B.rfs.source(dirs[v]) for v in sv], [dirs[v] / 'ExeFS/main' for v in sv], work / 'shader/pkg', env, logs, g, own, None, write_tables=write_tables)
        slog = logs / 'shader_split.log'   # nxkit: forge.py reports a missing liblzo2 one [RED] line per entry and the split goes on without those shaders
        lzo = slog.read_text(errors='replace').count('LZO1X decoding needs liblzo2') if slog.is_file() else 0
        if lzo: raise KitError(f'{lzo} Scimitar / Anvil archive entries were not decoded: no liblzo2 (a 64-bit lzo2.dll beside nxkit.py, see windows_lzo2; the lines are in {slog})')
    icon = next((d / 'icon.jpg' for d in (game, base) if (d / 'icon.jpg').exists()), None)

    # The kit: what the Mac steps read, without the game files
    B.PROG.stage('build kit')
    kit = work / 'kit'; B.rmtree(kit); kit.mkdir()
    shutil.copytree(patched, kit / 'patched')
    tab = patched / 'nro.tsv'   # the NRO modules rewrite() rewrote beside the profile's (collect_nros): gen_embed.py packs them from this table, the host maps them at start (loader.c "NRO modules")
    nros = [l.split('\t')[0] for l in tab.read_text().splitlines() if l and not l.startswith(('#', 'refused\t'))] if tab.is_file() else []
    for n in nros:
        fx = kit / 'patched' / f'{n}.fixups.tsv'
        if not (fx.is_file() and (kit / 'patched' / f'{n}.patched.bin').is_file()): raise KitError(f'the rewritten NRO {n} is not in {patched} (nro.tsv lists it)')
        hdr = dict(l[2:].split(maxsplit=1) for l in fx.read_text(encoding='utf-8').splitlines() if l.startswith('# ') and len(l[2:].split(maxsplit=1)) == 2)   # as gen_embed.py reads the header
        try: far = int(hdr['PATCH_OFF'], 16) < 0 and int(hdr.get('BACK_LEN', '0'), 16)
        except (KeyError, ValueError): far = False
        if far: raise KitError(f'the rewritten NRO {n} has a back patch area (PATCH_OFF {hdr.get("PATCH_OFF")}, BACK_LEN {hdr.get("BACK_LEN")}): gen_embed.py cannot pack it (its NRO sections hold three pieces); report it upstream')
    if nros: B.say(f'NRO modules in the kit: {", ".join(nros)} ({sum((kit / "patched" / f"{n}.patched.bin").stat().st_size for n in nros) / 2 ** 20:.1f} MB); the host loads them when the game asks (nn::ro), each found by its SHA-256')
    if derived or shader_profile: shutil.copytree(g.dir, kit / 'profile' / g.id)
    (kit / 'game/RomFS').mkdir(parents=True)
    for n in ('control.nacp',):
        if (game / n).exists(): shutil.copyfile(game / n, kit / 'game' / n)
    if extra_lang:
        if not (kit / 'game/control.nacp').is_file(): raise KitError(f'the game ships {", ".join(extra_lang)} but lists it nowhere, and the kit holds no control data to list it in')
        list_languages(kit / 'game/control.nacp', have + extra_lang, nacp.LANGUAGES)
        B.say(f'control data: now also lists {", ".join(extra_lang)} (the game ships it; the launcher\'s Game language row reads this file)')
    if icon: shutil.copyfile(icon, kit / 'game/icon.jpg')
    romfs = game / 'RomFS.img'
    if not romfs.is_file(): romfs = game / 'RomFS'   # the extract packs an image on this tree too; the info must name what actually exists (2026-11-09: a hardcoded RomFS dir name made merge silently drop the game)
    keep = []
    if gfx == 'vulkan':
        import vk_shaders
        keep += [Path(p) for p in vk_shaders.spirv_files(str(romfs))]   # what vk_shaders.py translates
    marker = romfs / g.get('romfs_marker')   # build_ipa.sh only checks that it exists; a stub keeps the kit under GitHub's 2 GB asset limit (DARK SOULS' marker is a 3 GB archive), and the merge takes the real RomFS from the PC
    if marker not in keep:
        d = kit / 'game/RomFS' / marker.relative_to(romfs); d.parent.mkdir(parents=True, exist_ok=True); d.write_text('nxkit stub; the real file is merged on the PC\n')
    for p in keep:
        d = kit / 'game/RomFS' / p.relative_to(romfs); d.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(p, d)
    if gfx == 'nvn': shutil.copytree(work / 'shader/pkg', kit / 'shader/pkg')
    meta = dict(nxnative_commit=commit, game=g.id, title=f'{app:016X}', package=pkg_ver, gfx=gfx, derived=bool(derived), app_name=app_name, bundle_id=bundle_id,
                app_version=app_version or '', language=lang, show_fps=bool(show_fps), icon=bool(icon),
                shader_profile=shader_profile)
    (kit / 'meta.json').write_text(json.dumps(meta, indent=1))
    zip_dir(kit, kit_zip)
    B.rmtree(kit)
    B.PROG.end(f'{Path(kit_zip).stat().st_size / 2 ** 20:.0f} MB')
    ipa_local_ok = not big_ok or B.free_gb(work) >= 24   # nxkit-d3: the IPA (~19 GB for Diablo III) spills to the share too
    info = dict(meta, romfs=str(romfs), aoc=str(aoc or ''), zip_store=g.get('zip_store') or '', ipa=str((big if not ipa_local_ok else nsp_dir) / g.get('ipa')), work=str(work))
    (work / 'nxkit.json').write_text(json.dumps(info, indent=1))
    B.PROG.close()
    return info


def profile_keys(game_tsv, game):
    """patches/<title ID>/profile.tsv: profile keys nxkit sets in a provisional or derived game.tsv (Super Mario Maker 2, which nxnative has no profile for: render_cond, shader_key_skip).
    Each key replaces the line that has it, or is added at the end; the file's other lines (a hand edit included) stay"""
    src = HERE / 'patches' / game / 'profile.tsv'
    if not src.is_file(): return
    want = {}
    for line in src.read_text(encoding='utf-8').splitlines():
        if line.strip() and not line.lstrip().startswith('#'):
            k, v = line.split('\t', 1); want[k] = v
    T, out, done = '\t', [], set()
    for line in game_tsv.read_text(encoding='utf-8').splitlines():
        k = line.split(T, 1)[0]
        if k in want:
            if k not in done: out.append(f'{k}{T}{want[k]}'); done.add(k)
            continue
        out.append(line)
    if want.keys() - done: out += ['', f'# ---- nxkit (patches/{game}/profile.tsv) ----'] + [f'{k}{T}{want[k]}' for k in want if k not in done]
    game_tsv.write_text('\n'.join(out) + '\n', encoding='utf-8')
    say(f'profile keys from patches/{game}/profile.tsv: {", ".join(f"{k} {v}" for k, v in want.items())}')


def zip_dir(d, out):
    d = Path(d)
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(d.rglob('*')):
            if p.is_file(): z.write(p, p.relative_to(d).as_posix())


# ---- Cloud (macOS): build the slim IPA from the kit ----
def patch_files(game=None):
    """nxkit's changes to nxnative: the general ones (patches/*.patch) go into every game's build, a game's own (patches/<title ID>/*.patch) only into that game's; each in name order"""
    ps = sorted((HERE / 'patches').glob('*.patch'))
    return ps + (sorted((HERE / 'patches' / game).glob('*.patch')) if game else [])


_APPLIED = set()   # the patches this run applied since the last reset of the checkout


def apply_patches(repo, game=None):
    """The general patches and, with game, that game's own, applied on the PC (checkout, prepare, rebuild) and on the Mac (build) alike. A patch this run applied already is not looked at
    again: a later patch may have changed the lines around it, so the reverse check below no longer recognizes it and it would be applied a second time (0022 after 0024)"""
    for p in patch_files(game):
        if p in _APPLIED: continue
        if subprocess.run(['git', '-C', repo, 'apply', '--reverse', '--check', p], capture_output=True).returncode == 0: _APPLIED.add(p); continue   # already applied
        # nxkit-jamboree: context lines may have drifted (a later patch touched the same area). If the patch's added lines are already in the tree, treat it as applied
        import subprocess as _sp2
        plus = [l[1:] for l in p.read_text(encoding='utf-8').splitlines() if l.startswith('+') and not l.startswith('+++')]
        sample = [l.strip() for l in plus if len(l.strip()) > 24][:8]
        if sample:
            found = sum(1 for line in sample if _sp2.run(['grep', '-rFq', '-m1', line, str(repo / 'dm')], capture_output=True).returncode == 0)
            if found >= len(sample) - 2 and found >= len(sample) // 2:
                say(f'{p.relative_to(HERE / "patches").as_posix()}: content already present, treating as applied')
                _APPLIED.add(p); continue
        r = subprocess.run(['git', '-C', repo, 'apply', p], capture_output=True, text=True)
        if r.returncode: raise KitError(f'{p.relative_to(HERE / "patches").as_posix()} does not apply to this nxnative commit: {r.stderr.strip()[-300:]}')
        _APPLIED.add(p)
        say(f'applied {p.relative_to(HERE / "patches").as_posix()}')


def build(repo, kit_dir, out_ipa):
    kit, out_ipa = Path(kit_dir).resolve(), Path(out_ipa).resolve()
    meta = json.loads((kit / 'meta.json').read_text())
    apply_patches(repo, meta['game'])   # the general patches and this game's own only
    B, gamemod, pg, nacp = load_nxnative(repo)
    work = kit / 'work'; logs = work / 'logs'; (work / 'tmp').mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, PATH=os.pathsep.join(B.TOOL_PATHS + [os.environ.get('PATH', '/usr/bin:/bin')]))
    env.setdefault('USER', getpass.getuser()); env.setdefault('J', str(os.cpu_count() or 8))
    env.update(DM_GAME=meta['game'], DM_ROOT=str(work), WORK=str(work / 'tmp'))
    if meta['derived'] or meta.get('shader_profile'):   # the kit's profile: a derived one, or the shader-only working one of a registered profile without committed tables
        os.environ['DM_GAMES_DIR'] = env['DM_GAMES_DIR'] = str(kit / 'profile')
        os.environ['DM_GAMES_FIRST'] = env['DM_GAMES_FIRST'] = '1'
    g = gamemod.load(meta['game'])
    py = sys.executable
    xlate = repo / 'dm/gfx/tools/dmsh_xlate_bin/dmsh_xlate'
    B.check_prereqs(env, xlate)
    B.chain_header(py, repo, env, logs)
    sh = work / 'shader'
    try:
        if meta['gfx'] == 'vulkan':
            ios = B.build_vk_shaders(py, repo, [kit / 'game/RomFS'], sh, env, logs, g, reuse=False)
        else:
            shutil.copytree(kit / 'shader/pkg', sh / 'pkg')
            ios = B.build_shaders(py, repo, sh, xlate, env, logs, g, None, False)
        ipa_env = dict(env, GAME=g.id, W=str(work / 'ipa'), PATCHED=str(kit / 'patched'), ROMFS=str(kit / 'game/RomFS'), MSL_IOS=str(ios), GFXAPI=meta['gfx'], FONT_PY=py,
                       DM_DISPLAY_NAME=meta['app_name'], DM_BUNDLE_ID=meta['bundle_id'], AOC='', DM_XCODE_DERIVED_DATA=str(work / 'xcode-derived-data'), DM_TEAM_ID='0000000000',
                       DM_LANG=meta['language'], DM_SHOW_FPS='1' if meta['show_fps'] else '0')
        if meta['app_version']: ipa_env['DM_APP_VERSION'] = meta['app_version']
        if meta['icon']: ipa_env['DM_ICON'] = str(kit / 'game/icon.jpg')
        hook = HERE / 'patches' / meta['game'] / 'mac_build.sh'   # a game's own Mac step before the app (Super Mario Maker 2: its course server library): prints CFLAGS= / LDFLAGS= lines
        if hook.is_file():
            B.PROG.stage('game build step')
            with open(logs / 'mac_build.log', 'w') as lf:
                r = subprocess.run(['bash', hook, work], stdout=subprocess.PIPE, stderr=lf, text=True, env=env)
            if r.returncode: raise KitError(f'patches/{meta["game"]}/mac_build.sh failed (see {logs / "mac_build.log"})')
            for line in r.stdout.splitlines():
                k, _, v = line.partition('=')
                if k in ('CFLAGS', 'LDFLAGS'): ipa_env[f'DM_EXTRA_{k}'] = v; say(f'{hook.name}: {k} {v}')
                elif k.startswith('ENV ') and k[4:] in ('IOS_PULL',): ipa_env[k[4:]] = v; say(f'{hook.name}: {k[4:]}={v}')   # build_ipa.sh switches a game sets (IOS_PULL=1: pack the pulling libraries)
            B.PROG.end()
        B.PROG.stage('app build')
        B.run(['bash', repo / 'dm/ios/tools/build_ipa.sh', out_ipa], logs / 'build_ipa.log', env=ipa_env)
        B.PROG.end(f'{out_ipa.stat().st_size / 2 ** 20:.0f} MB')
    except B.BuildError as e:
        raise KitError(str(e)) from None
    finally:
        B.PROG.close()


# ---- PC: merge the slim IPA with the game files ----
def merge(slim, romfs, aoc, store, out, sysdata=None, work=None):
    """The slim IPA's entries (its stub RomFS left out), then the RomFS and the add-on content from the PC, as dm/ios/tools/pack_ipa.py packs them: Unix modes, names ending in
    a zip_store suffix stored, everything else deflated at level 6"""
    store = tuple(s.lower() for s in (store or '').split(':') if s)
    out = Path(out); tmp = out.with_name(out.name + '.partial')
    for label, p in (('romfs', romfs), ('aoc', aoc)):   # 2026-11-09: a missing input used to be skipped silently (os.walk yields nothing), shipping an IPA without the game (D3 lost its 16 GB RomFS this way)
        if p and not Path(p).exists(): raise KitError(f'{label} input missing: {p} (stale path in nxkit.json?)')
    total = sum(p.stat().st_size for root in (romfs, aoc) if root and Path(root).is_dir() for p in Path(root).rglob('*') if p.is_file()) + (Path(romfs).stat().st_size if romfs and Path(romfs).is_file() else 0)
    done, t0, shown = 0, time.time(), 0

    def add_tree(z, root, arc):
        nonlocal done, shown
        root = Path(root)
        for d, dns, fns in os.walk(root):
            dns.sort(); rel = Path(d).relative_to(root).as_posix()
            name = arc + ('' if rel == '.' else rel + '/')
            zi = zipfile.ZipInfo(name, date_time=dos_time(Path(d)))
            zi.create_system, zi.external_attr = 3, (0o40755 << 16) | 0x10
            z.writestr(zi, b'')
            for fn in sorted(fns):
                p = Path(d) / fn; size = p.stat().st_size
                zi = zipfile.ZipInfo(name + fn, date_time=dos_time(p))
                zi.create_system, zi.external_attr = 3, 0o100644 << 16
                zi.compress_type = zipfile.ZIP_STORED if fn.lower().endswith(store) else zipfile.ZIP_DEFLATED
                zi._compresslevel = 6   # py<3.13: ZipInfo.compress_level does not exist yet (the Mac runner builds on 3.14)
                with open(p, 'rb') as f, z.open(zi, 'w', force_zip64=size >= 1 << 31) as o: shutil.copyfileobj(f, o, 16 << 20)
                done += size
                if time.time() - shown > 10:
                    shown = time.time(); say(f'merge: {done / 2 ** 30:.1f} of {total / 2 ** 30:.1f} GB')

    with zipfile.ZipFile(slim) as zin, zipfile.ZipFile(tmp, 'w', allowZip64=True) as z:
        for info in zin.infolist():
            if info.filename.startswith((APP + 'romfs/', APP + 'aoc/', SYSDATA, APP + 'html/', APP + 'dm/env.txt')): continue   # nxkit: html/ and dm/env.txt are this build's (below)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.create_system, zi.external_attr, zi.compress_type = info.create_system, info.external_attr, info.compress_type
            zi._compresslevel = 6   # py<3.13
            if info.is_dir(): z.writestr(zi, b''); continue
            if info.filename == APP + 'dm/launcher.json':   # 启动器设置页汉化（静态按钮字符串编译在二进制里，改不了）
                t = translate_launcher_json(zin.read(info.filename))
                z.writestr(zi, t); continue
            with zin.open(info) as f, z.open(zi, 'w', force_zip64=info.file_size >= 1 << 31) as o: shutil.copyfileobj(f, o, 16 << 20)
        rf = Path(romfs) if romfs else None
        if rf and rf.is_file() and rf.name == 'RomFS.img':   # nxnative bd979ce packs a romfs image, not a folder; the app mounts DmIOS.app/romfs.img directly (build_ipa.sh)
            zi = zipfile.ZipInfo(APP + 'romfs.img', date_time=dos_time(rf)); zi.create_system, zi.external_attr = 3, 0o100644 << 16
            done += rf.stat().st_size
            with z.open(zi, 'w', force_zip64=rf.stat().st_size >= 1 << 31) as o, open(rf, 'rb') as f: shutil.copyfileobj(f, o, 16 << 20)
            say(f'romfs.img → archive ({rf.stat().st_size / 2 ** 30:.2f} GB)')
        elif rf: add_tree(z, romfs, APP + 'romfs/')
        pages = rf.parent / 'html' if rf else None   # nxkit: the program's offline HTML pages (prepare: extract_html) → DmIOS.app/html/html<n>/, where hle_web.c looks beside the RomFS; a launcher's menu page without which it aborts
        if pages and pages.is_dir():
            add_tree(z, pages, APP + 'html/'); say(f'offline HTML pages → archive ({sum(1 for q in pages.rglob("*") if q.is_file())} files)')
        env_txt = Path(work) / 'app_env.txt' if work else None   # nxkit: the bundle's own environment defaults (KEY=VALUE lines) → DmIOS.app/dm/env.txt, which main.m reads after Documents/env.txt
        if env_txt and env_txt.is_file():
            zi = zipfile.ZipInfo(APP + 'dm/env.txt', date_time=dos_time(env_txt)); zi.create_system, zi.external_attr, zi.compress_type = 3, 0o100644 << 16, zipfile.ZIP_DEFLATED
            z.writestr(zi, env_txt.read_bytes()); say(f'dm/env.txt → archive ({env_txt}: {len(env_txt.read_text(encoding="utf-8").splitlines())} lines)')
        if aoc and Path(aoc).is_dir(): add_tree(z, aoc, APP + 'aoc/')
        if sysdata and Path(sysdata).is_dir(): add_tree(z, sysdata, SYSDATA); say(f'system data from {sysdata}')
    tmp.replace(out)
    say(f'merged in {time.time() - t0:.0f} s: {out} ({out.stat().st_size / 2 ** 30:.2f} GB)')


def dos_time(p):
    t = time.localtime(max(p.stat().st_mtime, 315532800 + 86400))   # zip times start in 1980
    return t[:6]


# ---- launcher.json 简体中文汉化（2026-11-08 Chen 指定，merge 阶段注入；未知字符串原样保留）----

LAUNCHER_ZH = {
    # 分组
    'Game': '游戏', 'Controls': '控制', 'Pro Controller 2': 'Pro 手柄 2', 'Performance': '性能',
    # 设置项名（dm/games/settings.tsv label 列）
    'Frame rate': '帧率', 'Dynamic resolution': '动态分辨率', 'Render scale': '渲染比例',
    "Game's upscaler": "游戏自带升频",
    '30 fps': '30 帧', '60 fps': '60 帧', '120 fps': '120 帧', 'None': '无', 'MetalFX': 'MetalFX（苹果升频）',
    'A (Jump / Confirm)': 'A（跳跃 / 确认）', 'B (Sprint / Cancel)': 'B（冲刺 / 取消）',
    'Left stick click (L3)': '左摇杆按下（L3）', 'Right stick click (R3)': '右摇杆按下（R3）',
    'ZL trigger': 'ZL 扳机', 'ZR trigger': 'ZR 扳机', 'X': 'X 键', 'Y': 'Y 键', 'Left back button': '背部左键', 'Right back button': '背部右键',
    'Switch 2 deadzone': 'Switch 2 摇杆死区', 'Switch 2 motion': 'Switch 2 体感', 'Switch 2 rumble': 'Switch 2 震动',
    'GameCube trigger': 'GameCube 扳机', 'Switch 2 controllers': 'Switch 2 手柄',
    'Left back button 1': '左背键 1', 'Left back button 2': '左背键 2', 'Left back button 3': '左背键 3',
    'Right back button 1': '右背键 1',
    'Plus': '+ 键', 'Minus': '− 键', 'Left stick': '左摇杆按压(L3)', 'Right stick': '右摇杆按压(R3)', 'Right back button 2': '右背键 2', 'Right back button 3': '右背键 3',
    "Maps a back paddle of a Switch 2 Pro Controller to this button; a paddle presses all its non-off slots at once.": '把 Switch 2 Pro 手柄的一颗背键映射到该按键；一颗背键可同时触发多个槽位（关闭的槽位不触发）。',
    'Console mode': '主机模式', 'Upscaling': '画质增强', "Game's upscaler": '游戏自带增强',
    'Game language': '游戏语言', 'Display mode': '显示模式', 'Picture': '画面适配',
    'Frame-rate counter': '帧率显示', 'Touch feedback': '触摸反馈', 'Game rumble': '手柄震动',
    'Rumble strength': '震动强度', 'Rumble cutoff': '震动截止', 'Press a button to join': '按键加入游戏',
    'Picture shape': '画面比例', 'Frame buffering': '帧缓冲', 'Metal 4 pipelines': 'Metal 4 管线',
    'Pipeline prebuild': '管线预构建', 'Encode thread': '编码线程', 'Hold frames when late': '落后时保持帧',
    'Plays Joy-Con 2 and Pro Controller 2 over Bluetooth: hold Sync on one during the game to pair it (on iPhone and iPad, after each start). The system asks once for Bluetooth access.':
        '通过蓝牙连接 Joy-Con 2 和 Pro 手柄 2：游戏内长按其中一个的 Sync 键配对（iPhone/iPad 每次启动后需重新配对）。系统会请求一次蓝牙权限。',
    'Performance HUD': '性能悬浮窗',
    # 选项名
    'Docked': '电视底座', 'Handheld': '掌机', 'Standard': '标准', "Game's own": '游戏自带',
    'Window': '窗口', 'Fullscreen': '全屏', 'Fit': '适配', 'Fill': '填满',
    'Match screen': '跟随屏幕', 'iPhone Duo screen (1.43:1)': 'iPhone 双屏 (1.43:1)', '16:9 (Switch)': '16:9（Switch 原生）',
    'on': '开', 'off': '关',
    # 语言名（dm/tools/nacp.py LANGUAGES）
    'American English': '美式英语', 'British English': '英式英语', 'Japanese': '日语', 'French': '法语',
    'German': '德语', 'Latin American Spanish': '拉美西班牙语', 'Spanish': '西班牙语', 'Italian': '意大利语',
    'Dutch': '荷兰语', 'Canadian French': '加拿大法语', 'Portuguese': '葡萄牙语', 'Russian': '俄语',
    'Korean': '韩语', 'Traditional Chinese': '繁体中文', 'Simplified Chinese': '简体中文', 'Brazilian Portuguese': '巴西葡萄牙语',
    # 说明文字（settings.tsv note 列 + settings.py UNKNOWN_LANGUAGES）
    'Adjusts resolution between 70% and 100% under load. Turn off to keep full resolution for the selected console mode.': '负载高时在 70%–100% 间自动调低分辨率。关闭则以所选模式的全分辨率渲染。',
    'Uses more GPU time and can increase heat.': '占用更多 GPU，机身可能更热。',
    "Fill crops the game's 16:9 picture to cover the screen. Health bars, subtitles or maps near the edges can be cut off. A full-screen picture without cropping needs a patch for each game.": '“填满”会裁切 16:9 画面铺满屏幕，边缘的血条/字幕/地图可能被切掉。不裁切的全屏画面需要每款游戏单独补丁。',
    'Renders about a quarter more pixels: a little slower and warmer.': '多渲染约四分之一的像素：稍慢、稍热。',
    'Up to one frame more display latency.': '显示延迟最多多一帧。',
    'Keeps a pipeline archive; uses more memory.': '保留管线存档，占用更多内存。',
    'The first start waits a few minutes for it, once.': '仅首次启动多等几分钟。',
    "This game's files do not list its languages, so some of these may not be in the game. It may then show another one.": '该游戏的文件未列出支持语言，部分选项游戏里可能没有，届时游戏会显示其他语言。',
}

def translate_launcher_json(data):
    """launcher.json 的 section/label/note/选项标签译为简体中文；解析失败或未知字符串原样保留"""
    try: j = json.loads(data)
    except Exception: return data
    n = 0
    for s in j.get('settings') or []:
        for k in ('section', 'label', 'note'):
            v = s.get(k)
            if v in LAUNCHER_ZH: s[k] = LAUNCHER_ZH[v]; n += 1
        for o in s.get('options') or []:
            if len(o) == 2 and o[1] in LAUNCHER_ZH: o[1] = LAUNCHER_ZH[o[1]]; n += 1
    if n: say(f'launcher.json: {n} strings → 简体中文')
    return json.dumps(j, ensure_ascii=False, indent=' ').encode('utf-8')


# ---- PC: the whole build ----
def game_cmd(a):
    cfg = load_config(); home = Path(cfg['home'])
    tool_env(home)
    repo, commit = checkout(home, a.nxnative_ref)
    say(f'nxnative {commit[:10]}')
    out_dir = home / 'kits'; out_dir.mkdir(parents=True, exist_ok=True)
    tag = f'kit-{time.strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(3)}'
    kit_zip, kit_enc = out_dir / f'{tag}.zip', out_dir / f'{tag}.nxk'
    info = prepare(repo, commit, a.nsp_dir, a.keys, kit_zip, a.package, a.app_name, a.language, a.bundle_id, not a.no_fps)
    encrypt(kit_zip, kit_enc, cfg['password']); kit_zip.unlink()
    say(f'encrypted build kit: {kit_enc.stat().st_size / 2 ** 20:.0f} MB')
    cloud_ipa(cfg, home, kit_enc, tag, commit, lambda slim: merge(slim, info['romfs'], info['aoc'], info['zip_store'], a.out or info['ipa'], Path(info['work']) / 'sysdata', Path(info['work'])))
    say(f'done: {a.out or info["ipa"]}')
    if not a.keep_extracted:
        say(f'deleting the extracted game files: {Path(info["work"]) / "extract"}'); B_rm(Path(info['work']) / 'extract')


NO_RUNNER_TRIES = 12   # runs of a build no macOS runner takes (about 15 minutes each) before nxkit gives up


def cloud_ipa(cfg, home, kit_enc, tag, commit, finish):
    """The cloud part of a build: uploads the encrypted kit, runs the workflow and waits for it, downloads and decrypts the slim IPA and hands it to finish(slim);
    the kit's release and the run's artifacts are deleted"""
    slug = cfg['repo']
    try:
        gh('release', 'create', tag, kit_enc, '--repo', slug, '--prerelease', '--title', tag, '--notes', 'Encrypted nxkit build kit; the build deletes it.')
        cmd = ['workflow', 'run', 'build-ipa.yml', '--repo', slug, '-f', f'kit_tag={tag}', '-f', f'nxnative_ref={os.environ.get("NXKIT_CLOUD_REF", commit)}']   # nxkit-d3: the runner needs the orphan SHA pushed to NXKIT_CLOUD_REPO (a commit-tree ref that does not exist locally)
        if os.environ.get('NXKIT_CLOUD_REPO'):   # nxkit-d3: merged trees live on okokupo/nxkit, not seedds; the runner must checkout from there
            cmd += ['-f', f'nxnative_repo={os.environ["NXKIT_CLOUD_REPO"]}']
            if os.environ.get('NXKIT_CLOUD_KIT_REF'):   # mt1 (2026-12-07): nxkit.py adapted to the merged nxnative lives on a nxkit branch, not on main; the workflow file and nxkit/nxkit.py then come from that branch (the runner's first checkout takes the ref the run was triggered on)
                cmd += ['--ref', os.environ['NXKIT_CLOUD_KIT_REF']]
        gh(*cmd)
        say('cloud build started; waiting for GitHub to list it')
        run_id = None
        for _ in range(60):
            time.sleep(5)
            runs = json.loads(gh('run', 'list', '--repo', slug, '--workflow', 'build-ipa.yml', '--limit', '20', '--json', 'databaseId,displayTitle', capture=True))
            run_id = next((r['databaseId'] for r in runs if tag in r['displayTitle']), None)
            if run_id: break
        if not run_id: raise KitError('the cloud build did not start (see the Actions tab)')
        say(f'cloud build: https://github.com/{slug}/actions/runs/{run_id}')
        for attempt in range(1, NO_RUNNER_TRIES + 1):
            if not subprocess.run(['gh', 'run', 'watch', str(run_id), '--repo', slug, '--exit-status', '--interval', '30']).returncode: break
            # GitHub cancels a job no macOS runner took within about 15 minutes ("not acquired by Runner of type hosted": its Apple silicon runners short of
            # capacity; 2026-11-04 every macos-26 job for hours). Nothing ran and the kit's release is still there: the same run is started again
            jobs = json.loads(gh('api', f'repos/{slug}/actions/runs/{run_id}/jobs', capture=True))['jobs']
            if attempt < NO_RUNNER_TRIES and jobs and all(j['conclusion'] == 'cancelled' and not j['steps'] for j in jobs):
                say(f'no GitHub macOS runner took the build (GitHub is short of them); starting it again in a minute ({attempt} of {NO_RUNNER_TRIES - 1} retries)')
                for wait in (60, 60, 120, 120, 240):   # (GitHub refuses a rerun for a while after it cancels the job: "This workflow is already running")
                    time.sleep(wait)
                    r = subprocess.run(['gh', 'run', 'rerun', str(run_id), '--repo', slug], capture_output=True, text=True)
                    if not r.returncode: break
                    say(f'GitHub did not start it again yet ({(r.stderr or "").strip()[-160:]}); trying again')
                else:
                    raise KitError(f'GitHub would not start the build again: https://github.com/{slug}/actions/runs/{run_id}')
                time.sleep(20)
                continue
            fetch_logs(slug, run_id, home / 'logs' / tag, cfg['password'])
            raise KitError(f'the cloud build failed: https://github.com/{slug}/actions/runs/{run_id}')
        dl = home / 'downloads' / tag; B_rm(dl)
        gh('run', 'download', run_id, '--repo', slug, '--name', 'ipa', '--dir', dl)
        slim = dl / 'slim.ipa'
        decrypt(dl / 'slim.ipa.nxk', slim, cfg['password'])
        if os.environ.get('NXKIT_SLIM_ONLY'):   # nxkit-d3: keep the runner's slim IPA as the deliverable, skip the PC merge
            out = Path(os.environ['NXKIT_SLIM_ONLY']); out.parent.mkdir(parents=True, exist_ok=True)
            slim.rename(out); say(f'slim IPA: {out}')
        else:
            finish(slim)
        B_rm(dl)
        for art in json.loads(gh('api', f'repos/{slug}/actions/runs/{run_id}/artifacts', capture=True))['artifacts']:
            gh('api', '-X', 'DELETE', f'repos/{slug}/actions/artifacts/{art["id"]}')
    finally:
        subprocess.run(['gh', 'release', 'delete', tag, '--repo', slug, '--yes', '--cleanup-tag'], capture_output=True)   # the workflow deletes it first; this covers a failed start
        kit_enc.unlink(missing_ok=True)


def merge_from_ipa(slim, old, store, out, sysdata=None):
    """As merge, with the RomFS and add-on content taken from an earlier IPA of the same game (its NSPs gone): the slim IPA's entries, then the old IPA's romfs/ and aoc/ entries"""
    store = tuple(s.lower() for s in (store or '').split(':') if s)
    out = Path(out); tmp = out.with_name(out.name + '.partial')
    t0, shown, done = time.time(), 0, 0

    def copy(zin, info, z):
        zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
        zi.create_system, zi.external_attr, zi.compress_level = info.create_system, info.external_attr, 6
        zi.compress_type = zipfile.ZIP_STORED if info.is_dir() or info.filename.lower().endswith(store) else zipfile.ZIP_DEFLATED
        if info.is_dir(): z.writestr(zi, b''); return
        with zin.open(info) as f, z.open(zi, 'w', force_zip64=info.file_size >= 1 << 31) as o: shutil.copyfileobj(f, o, 16 << 20)

    with zipfile.ZipFile(slim) as zs, zipfile.ZipFile(old) as zo, zipfile.ZipFile(tmp, 'w', allowZip64=True) as z:
        disk = sysdata and Path(sysdata).is_dir()
        keep = (APP + 'romfs/', APP + 'aoc/') + (() if disk else (SYSDATA,))
        game = [i for i in zo.infolist() if i.filename.startswith(keep)]
        if not any(i.filename.startswith(APP + 'romfs/') and not i.is_dir() for i in game): raise KitError(f'{old} holds no game files ({APP}romfs/)')
        total = sum(i.file_size for i in game)
        for info in zs.infolist():
            if not info.filename.startswith((APP + 'romfs/', APP + 'aoc/', SYSDATA)): copy(zs, info, z)
        for info in game:
            copy(zo, info, z); done += info.file_size
            if time.time() - shown > 10: shown = time.time(); say(f'merge: {done / 2 ** 30:.1f} of {total / 2 ** 30:.1f} GB')
        if disk:
            root = Path(sysdata)
            for f in sorted(root.rglob('*')):
                if not f.is_file(): continue
                zi = zipfile.ZipInfo(SYSDATA + f.relative_to(root).as_posix(), date_time=dos_time(f))
                zi.create_system, zi.external_attr, zi.compress_type, zi.compress_level = 3, 0o100644 << 16, zipfile.ZIP_DEFLATED, 6
                with open(f, 'rb') as fi, z.open(zi, 'w') as o: shutil.copyfileobj(fi, o, 16 << 20)
            say(f'system data from {root}')
    tmp.replace(out)
    say(f'merged in {time.time() - t0:.0f} s: {out} ({out.stat().st_size / 2 ** 30:.2f} GB)')


# ---- PC: a game's IPA again without its NSPs ----
def rebuild_cmd(a):
    """Builds the IPA again from what the last build kept in <id>_build (the rewritten code modules, the shader split) and the last IPA (the game files, the icon), with
    nxnative and patches/ as they are now: for changes to the app (host, launcher, game profile keys). The code is not rewritten, so it holds while nxnative's rewriter and the
    game's code patches are unchanged since that build; a changed game profile key reaches the app, a changed rewriter cut does not"""
    cfg = load_config(); home = Path(cfg['home'])
    tool_env(home)
    folder = Path(a.nsp_dir).resolve()
    found = sorted(folder.glob('*_build/nxkit.json'))
    if not found: raise KitError(f'no earlier build in {folder} (<title ID>_build/nxkit.json)')
    work = found[0].parent; info = json.loads(found[0].read_text())
    old = Path(a.ipa).resolve() if a.ipa else folder / Path(info['ipa']).name
    if not old.is_file(): raise KitError(f'no IPA to take the game files from: {old} (give --ipa)')
    if info['gfx'] != 'nvn': raise KitError('rebuild handles NVN games only (other games\' shaders come from their RomFS)')
    patched, pkg = work / f'patched_{info["package"]}', work / 'shader/pkg'
    for d in (patched, pkg):
        if not d.is_dir(): raise KitError(f'{d} from the last build is missing: build with the NSPs (game)')
    repo, commit = checkout(home, a.nxnative_ref)
    say(f'nxnative {commit[:10]} (last build {info["nxnative_commit"][:10]}); code and shaders of the last build, game files from {old.name}')
    apply_patches(repo, info['game'])
    B, gamemod, pg, nacp = load_nxnative(repo)
    if info['derived'] and (work / 'profile' / info['game']).is_dir():
        profile_keys(work / 'profile' / info['game'] / 'game.tsv', info['game'])   # (the game's profile.tsv as it is now, as prepare sets it)
    if (info['derived'] or info.get('shader_profile')) and (work / 'profile' / info['game']).is_dir():
        os.environ['DM_GAMES_DIR'] = games_dir(work / 'profile'); os.environ['DM_GAMES_FIRST'] = '1'
    g = gamemod.load(info['game'])
    out_dir = home / 'kits'; out_dir.mkdir(parents=True, exist_ok=True)
    tag = f'kit-{time.strftime("%Y%m%d-%H%M%S")}-{secrets.token_hex(3)}'
    kit_zip, kit_enc = out_dir / f'{tag}.zip', out_dir / f'{tag}.nxk'
    kit = work / 'kit'; B.rmtree(kit); kit.mkdir()
    shutil.copytree(patched, kit / 'patched')
    if info['derived'] or info.get('shader_profile'): shutil.copytree(g.dir, kit / 'profile' / g.id)
    marker = kit / 'game/RomFS' / g.get('romfs_marker'); marker.parent.mkdir(parents=True, exist_ok=True); marker.write_text('nxkit stub; the real file is merged on the PC\n')
    shutil.copytree(pkg, kit / 'shader/pkg')
    icon = False
    with zipfile.ZipFile(old) as z:   # the old app's largest icon (152x152; the 256x256 original was in the NSP's control data)
        names = set(z.namelist())
        for n in (APP + 'AppIcon76x76@2x~ipad.png', APP + 'AppIcon60x60@2x.png'):
            if n in names: (kit / 'game/icon.jpg').write_bytes(z.read(n)); icon = True; break
    meta = {k: info[k] for k in ('game', 'title', 'package', 'gfx', 'derived', 'app_name', 'bundle_id', 'app_version', 'language', 'show_fps')}
    meta.update(nxnative_commit=commit, icon=icon, shader_profile=bool(info.get('shader_profile')))
    (kit / 'meta.json').write_text(json.dumps(meta, indent=1))
    zip_dir(kit, kit_zip); B.rmtree(kit)
    encrypt(kit_zip, kit_enc, cfg['password']); kit_zip.unlink()
    say(f'encrypted build kit: {kit_enc.stat().st_size / 2 ** 20:.0f} MB')
    out = Path(a.out).resolve() if a.out else old
    cloud_ipa(cfg, home, kit_enc, tag, commit, lambda slim: merge_from_ipa(slim, old, info['zip_store'], out, work / 'sysdata'))
    say(f'done: {out}')


SYSDATA_IDS = {0x0100000000000802: 'MiiModel'}   # what a game can need: MiiModel draws Mii heads (Super Mario Maker 2's Course World crashed on the host's stand-in)


def sysdata_cmd(a):
    """System data archives from the player's own firmware dump (a folder of its .nca files) into <title ID>_build/sysdata/<id>, which game / rebuild put into the IPA as
    dm/sysdata/<id> (the host mounts them in place of its stand-ins, patch 0023). Uses hactool (its RomFS extraction) with prod.keys; the keys must open that firmware"""
    folder = Path(a.nsp_dir).resolve()
    found = sorted(folder.glob('*_build/nxkit.json'))
    if not found: raise KitError(f'no earlier build in {folder} (<title ID>_build/nxkit.json): build the game first')
    work, fw, hac = found[0].parent, Path(a.firmware).resolve(), Path(a.hactool).resolve()
    if not hac.is_file(): raise KitError(f'no hactool at {hac} (--hactool)')
    want = dict(SYSDATA_IDS)
    for nca in sorted(fw.rglob('*.nca')):
        if not want: break
        if nca.stat().st_size > 64 << 20: continue   # (system data archives are small; the large NCAs are the system's programs)
        r = subprocess.run([hac, '-k', a.keys, '-i', nca], capture_output=True, text=True, errors='replace')
        m = re.search(r'Title ID:\s+([0-9a-fA-F]{16})', r.stdout)
        tid = int(m.group(1), 16) if m else None
        if tid not in want: continue
        out = work / 'sysdata' / f'{tid:016x}'; B_rm(out); out.mkdir(parents=True)
        r = subprocess.run([hac, '-k', a.keys, f'--romfsdir={out}', nca], capture_output=True, text=True, errors='replace')
        files = [f for f in out.rglob('*') if f.is_file()]
        if r.returncode or not files: raise KitError(f'hactool could not unpack {nca.name} ({want[tid]}): {(r.stderr or r.stdout).strip()[-300:]}')
        say(f'{want.pop(tid)} ({tid:016x}): {len(files)} files, {sum(f.stat().st_size for f in files) >> 10} KB from {nca.name} -> {out}')
    for tid, name in want.items(): say(f'[RED] no {name} ({tid:016x}) in {fw}, or the keys do not open its NCA')
    say('now build the IPA again (rebuild): the system data goes into it')


def prewarm_cmd(a):
    """The pipelines the app recorded on the device (Documents/pso_user.tsv, one or more copies) into the game's profile prewarm list (pso_manifest.tsv), which the next game / rebuild
    puts into the app: every pipeline in it is built before the first frame, so a new install or a cleared pso_user.tsv starts with them instead of compiling them at their first draw.
    Only for a provisional or derived profile (the one in <title ID>_build/profile); not a shader input, so no shader is built again"""
    folder = Path(a.nsp_dir).resolve()
    found = sorted(folder.glob('*_build/nxkit.json'))
    if not found: raise KitError(f'no earlier build in {folder} (<title ID>_build/nxkit.json): build the game first')
    info = json.loads(found[0].read_text())
    man = found[0].parent / 'profile' / info['game'] / 'pso_manifest.tsv'
    if not man.parent.is_dir(): raise KitError(f'{man.parent} does not exist: prewarm sets the list of a provisional or derived profile only (a repository profile has its own)')
    old = [l.rstrip('\r') for l in man.read_text(encoding='utf-8').splitlines()] if man.is_file() else []
    head = [l for l in old if l.startswith('#')] or ['# Prewarm seed list (shipped in the app, next to shader_map.tsv). Rows: S<TAB>shader key<TAB>stage / R<TAB>render pipeline key (pso_skey hex) / C<TAB>compute shader key.']
    smap = man.with_name('shader_map.tsv')
    if not smap.is_file(): raise KitError(f'no {smap}: build the game first')
    known = {c[3] for c in (l.split('\t') for l in smap.read_text(encoding='utf-8', errors='replace').splitlines() if l and not l.startswith('#')) if len(c) > 3}
    def ours(l):   # every shader the row names is in this game's shader map: copies from other games' apps are left out (a key is 16 hex digits, then a library suffix such as _b)
        c = l.split('\t')
        if c[0] != 'R': return len(c) > 1 and c[1][:16] in known
        try: b = bytes.fromhex(c[1])
        except (IndexError, ValueError): return False
        vs, fs = b[:24].split(b'\0')[0].decode('latin1'), b[24:48].split(b'\0')[0].decode('latin1')   # pso_skey: the two library names, 24 bytes each
        return vs[:16] in known and (not fs or fs[:16] in known)
    rows, seen, other = [], set(), 0
    for src in [None] + [Path(f) for f in a.files]:
        lines = old if src is None else src.read_text(encoding='utf-8', errors='replace').splitlines()
        for l in lines:
            l = l.rstrip('\r')
            if not l or l.startswith('#') or l.split('\t', 1)[0] not in ('S', 'R', 'C') or l in seen: continue
            seen.add(l)
            if ours(l): rows.append(l)
            else: other += 1
    had = sum(1 for l in old if l and not l.startswith('#'))
    man.write_bytes(('\n'.join(head + rows) + '\n').encode('utf-8'))   # LF on every system: the host splits the list on \n, and a \r breaks its R and C rows
    n = lambda k: sum(1 for r in rows if r.startswith(k + '\t'))
    say(f'{man}: {len(rows)} rows ({len(rows) - had} new): {n("S")} shaders, {n("R")} render pipelines, {n("C")} compute pipelines; {other} rows of other games left out; now build the IPA again (rebuild)')


def fetch_logs(slug, run_id, dst, password):
    """A failed cloud build's encrypted nxnative logs (the artifact "logs") → dst, readable"""
    import tarfile
    try:
        gh('run', 'download', run_id, '--repo', slug, '--name', 'logs', '--dir', dst)
        decrypt(dst / 'logs.tgz.nxk', dst / 'logs.tgz', password)
        with tarfile.open(dst / 'logs.tgz') as t: t.extractall(dst, filter='data')
        (dst / 'logs.tgz.nxk').unlink(); (dst / 'logs.tgz').unlink()
        say(f'the cloud build\'s logs: {dst / "logs"}')
    except KitError as e:
        say(f'no build logs to download ({e})')


def B_rm(p):
    p = Path(p)
    if p.is_dir(): shutil.rmtree(p)
    elif p.exists(): p.unlink()


def setup_cmd(a):
    home = Path(a.home).resolve(); home.mkdir(parents=True, exist_ok=True)
    cfg = json.loads(CONFIG.read_text()) if CONFIG.is_file() else {}
    cfg.update(home=str(home), repo=a.repo)
    if not cfg.get('password') or a.new_password: cfg['password'] = secrets.token_urlsafe(32)
    env = tool_env(home)
    run([sys.executable, '-m', 'pip', 'install', '-q', 'lz4', 'capstone', 'fonttools', 'cryptography', 'nsz'])
    if not (home / 'dotnet' / ('dotnet.exe' if os.name == 'nt' else 'dotnet')).exists():
        say('installing the .NET 10 SDK into ' + str(home / 'dotnet'))
        if os.name == 'nt':
            script = home / 'dotnet-install.ps1'
            run(['powershell', '-NoProfile', '-Command', f"Invoke-WebRequest https://dot.net/v1/dotnet-install.ps1 -OutFile '{script}'"])
            run(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', script, '-Channel', '10.0', '-InstallDir', home / 'dotnet', '-NoPath'])
        else:
            raise KitError('install the .NET 10 SDK (https://dot.net)')
        tool_env(home)
    checkout(home)
    gh('auth', 'status', capture=True)
    gh('secret', 'set', 'KIT_PASSWORD', '--repo', a.repo, '--body', cfg['password'])
    CONFIG.write_text(json.dumps(cfg, indent=1))
    say(f'ready: tools in {home}, kit password saved in {CONFIG.name} and as {a.repo}\'s KIT_PASSWORD secret')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('setup', help='one-time setup on the PC')
    s.add_argument('--repo', required=True, help='your GitHub repository holding this workflow, owner/name')
    s.add_argument('--home', default=str(HERE / '.nxkit'), help='folder for the tools, nxnative and temporary files (pick a drive with free space)')
    s.add_argument('--new-password', action='store_true', help='make a new kit password')
    s = sub.add_parser('game', help='build one game\'s IPA (PC + cloud)')
    s.add_argument('nsp_dir', help='folder holding one game\'s NSPs (base game, update, DLC)')
    s.add_argument('-k', '--keys', required=True, help='path of prod.keys')
    s.add_argument('-p', '--package', help='version to pack, e.g. v589824 (default: the newest in the folder)')
    s.add_argument('-o', '--out', help='output IPA (default: in the NSP folder)')
    s.add_argument('--app-name'); s.add_argument('--bundle-id'); s.add_argument('-l', '--language')
    s.add_argument('--no-fps', action='store_true', help='hide the frame-rate counter')
    s.add_argument('--keep-extracted', action='store_true', help='keep the extracted game files (faster next build of the same game)')
    s.add_argument('--nxnative-ref', help='nxnative commit or branch (default: the commit the patches are made for; main: the newest)')
    s = sub.add_parser('rebuild', help='build a game\'s IPA again without its NSPs, from the last build\'s files and IPA')
    s.add_argument('nsp_dir', help='the game\'s folder (with <title ID>_build from the last build)')
    s.add_argument('--ipa', help='the IPA to take the game files from (default: the last build\'s)'); s.add_argument('-o', '--out', help='output IPA (default: replaces that IPA)')
    s.add_argument('--nxnative-ref', help='nxnative commit or branch (default: the commit the patches are made for; main: the newest)')
    s = sub.add_parser('sysdata', help='system data (MiiModel) from your own firmware dump into the game\'s IPA')
    s.add_argument('nsp_dir', help='the game\'s folder (with <title ID>_build from a build)'); s.add_argument('firmware', help='folder of your firmware dump\'s .nca files')
    s.add_argument('-k', '--keys', required=True, help='prod.keys that open that firmware'); s.add_argument('--hactool', required=True, help='path of hactool')
    s = sub.add_parser('prewarm', help='the pipelines your device recorded (pso_user.tsv) into the game\'s built-in prewarm list')
    s.add_argument('nsp_dir', help='the game\'s folder (with <title ID>_build from a build)'); s.add_argument('files', nargs='+', help='pso_user.tsv files from the app\'s Documents')
    s = sub.add_parser('prepare', help='PC step: the build kit (unencrypted zip)')
    s.add_argument('repo'); s.add_argument('nsp_dir'); s.add_argument('-k', '--keys', required=True); s.add_argument('-o', '--out', required=True)
    s.add_argument('-p', '--package'); s.add_argument('--app-name'); s.add_argument('--bundle-id'); s.add_argument('-l', '--language')
    s = sub.add_parser('build', help='cloud step (macOS): the slim IPA from an unpacked kit')
    s.add_argument('repo'); s.add_argument('kit_dir'); s.add_argument('-o', '--out', required=True)
    s = sub.add_parser('merge', help='PC step: slim IPA + game files → IPA')
    s.add_argument('slim'); s.add_argument('info', help='<id>_build/nxkit.json from prepare'); s.add_argument('-o', '--out')
    for c in ('encrypt', 'decrypt'):
        s = sub.add_parser(c, help=f'{c} a file with the kit password (KIT_PASSWORD environment, else nxkit.local.json)')
        s.add_argument('src'); s.add_argument('dst')
    a = ap.parse_args(argv)
    try:
        if a.cmd == 'setup': setup_cmd(a)
        elif a.cmd == 'game': game_cmd(a)
        elif a.cmd == 'rebuild': rebuild_cmd(a)
        elif a.cmd == 'sysdata': sysdata_cmd(a)
        elif a.cmd == 'prewarm': prewarm_cmd(a)
        elif a.cmd == 'prepare':
            repo = Path(a.repo).resolve()
            commit = run(['git', '-C', repo, 'rev-parse', 'HEAD'], capture_output=True, text=True).stdout.strip()
            if CONFIG.is_file(): tool_env(load_config()['home'])
            prepare(repo, commit, a.nsp_dir, a.keys, Path(a.out).resolve(), a.package, a.app_name, a.language, a.bundle_id)
        elif a.cmd == 'build': build(Path(a.repo).resolve(), a.kit_dir, a.out)
        elif a.cmd == 'merge':
            info = json.loads(Path(a.info).read_text())
            merge(a.slim, info['romfs'], info['aoc'], info['zip_store'], a.out or info['ipa'])
        else:
            pw = os.environ.get('KIT_PASSWORD') or load_config()['password']
            (encrypt if a.cmd == 'encrypt' else decrypt)(a.src, a.dst, pw)
    except KitError as e:
        print(f'[nxkit] error: {e}', file=sys.stderr); return 1
    except Exception as e:
        if type(e).__name__ == 'BuildError': print(f'[nxkit] error: {e}', file=sys.stderr); return 1
        raise
    return 0


if __name__ == '__main__':
    if os.name == 'nt' and not sys.flags.utf8_mode:   # nxnative's scripts write their reports and tables with the default encoding, UTF-8 on the Mac; Windows' cp1252 has no '−' (the survey report)
        os.environ['PYTHONUTF8'] = '1'   # the child processes (the shader split, the rewriter) too
        sys.exit(subprocess.run([sys.executable, '-X', 'utf8', __file__, *sys.argv[1:]]).returncode)
    sys.exit(main())
