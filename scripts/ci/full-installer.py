"""Stage and verify a local-source NVIDIA installer on a disposable Windows runner."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
GPU = 'NVIDIA'
VERSION = os.environ['VEYRA_FULL_VERSION']
OUT = Path('C:/out/NVIDIA')
BUILD = Path('C:/b')
WORK = Path('C:/streaming')
ABI = Path('C:/v/installed/x64-windows')
APP = OUT / 'app-stage'
GAMESUB = WORK / 'gamesub-runtime'
DONOR = WORK / f'Veyra-{VERSION}-{GPU}-win64-portable.zip'
TARGET = OUT / f'Veyra-{VERSION}-{GPU}-win64-setup.exe'
INNO_FILE = 'innosetup-7.1.1-x64.exe'
INNO_SHA = '8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0'
RIFE = {
    'onnxruntime.dll': 'e7eedec6a6f26dc39dc948276a75ef6d2bee3fff944d874ceed0bbd3b97bff40',
    'onnxruntime_providers_shared.dll': '265c8daf29637cb259cac8be9f08f2cd45f3883f0f0e4949cbfddd5b4cbec3b6',
    'DirectML.dll': '9c9e6d822561c6c41b90e6994b3e8857cf1d66dbfb1e0c4c799c7c89b4e92da1',
    'rife_v4.26.onnx': 'af25762dfec02a4bbb949decea63988b01fa56c46c0ff9dc66ac8e2f12cbb661',
    'rife_v4.22_lite.onnx': '2a1eca144923e6f5d9b10c07f8355883361ae378d67539e50bba1616effaa0cc',
}
RIFE_PATHS = {f'runtime/rife/{name}' for name in RIFE}
NATIVE = ('gamesub_compat.dll', 'gs_stream_native.dll')
PRODUCT_FILES = {'veyra_qml_ui.exe', 'veyra_frame_analyzer.exe', 'veyra_update_worker.exe'}
PRODUCT_DIRS = ('shaders/', 'qml/Veyra/', 'virtualcam/')
LOCAL_FILES = ('LICENSE', 'THIRD_PARTY_NOTICES.md', 'i18n/catalog.json')
VIRTUAL_CAMERA = {
    'veyra-camera-setup.exe': 'virtualcam/veyra-camera-setup.exe',
    'veyra-virtualcam64.dll': 'virtualcam/veyra-virtualcam64.dll',
    'veyra-virtualcam32.dll': 'virtualcam-x86/virtualcam/veyra-virtualcam32.dll',
}


def run(*args, timeout=240, cwd=ROOT, env=None):
    print('RUN', *args, flush=True)
    subprocess.run([str(x) for x in args], timeout=timeout, cwd=cwd, env=env, check=True)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def copy(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def record(path, name):
    return dict(path=name, size=path.stat().st_size, sha256=digest(path))


def packaging():
    spec = importlib.util.spec_from_file_location('installer', ROOT / 'scripts/package-windows-installer.py')
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    return installer


def inventory(archive, installer):
    manifests = [n for n in archive.namelist() if n.endswith('/app/package-manifest.json') and n.count('/') == 2]
    require(len(manifests) == 1, f'Expected one app/ manifest in {DONOR.name}: {manifests}')
    metadata_path = manifests[0]
    prefix = metadata_path.removesuffix('package-manifest.json')
    root = prefix.removesuffix('app/')
    require(not any(n.startswith(root + 'GameSub/') for n in archive.namelist()), 'Expected the standard NVIDIA donor')
    metadata = json.loads(archive.read(metadata_path).decode('utf-8-sig'))
    require(metadata['gpuPackage'] == GPU and metadata['version'] == VERSION, 'Unexpected donor identity')
    entries = {}
    seen = set()
    for member in archive.infolist():
        if member.is_dir() or not member.filename.startswith(prefix):
            continue
        name = member.filename[len(prefix):]
        require(installer.portable.safe_path(name) and name.casefold() not in seen
                and not stat.S_ISLNK(member.external_attr >> 16), f'Unsafe donor file: {name}')
        seen.add(name.casefold())
        entries[name] = member
    rows = {}
    for row in metadata['files']:
        name = row['path']
        require(name in entries and name not in rows and name != 'package-manifest.json'
                and entries[name].file_size == row['size'] and re.fullmatch('[0-9a-fA-F]{64}', row['sha256']),
                f'Invalid donor manifest row: {name}')
        rows[name] = row
    runtime = {p for p in entries if p.startswith(('runtime/', 'runtime_local/'))}
    require(runtime == {p for p in rows if p.startswith(('runtime/', 'runtime_local/'))}, 'Runtime differs from donor manifest')
    installer.portable.check_vendor_vfg_paths(GPU, VERSION, rows)
    native_vfg = {'nvvideoeffects.dll', 'nvcvimage.dll', 'nvvfxvideoframegeneration.dll'}
    paths = {p.lower() for p in runtime}
    require(any({f'{folder}/{n}' for n in native_vfg} <= paths
                for folder in ('runtime/nvidia-vfg', 'runtime/vfg', 'runtime')), 'Native NVIDIA VFG runtime missing')
    require(any(p.endswith('/nvngx_dlssg.dll') for p in paths), 'NVIDIA DLSS-G runtime missing')
    missing = installer.qml.REQUIRED - PRODUCT_FILES - set(LOCAL_FILES) - rows.keys()
    require(not missing, f'Donor missing package files: {sorted(missing)}')
    return entries, rows, runtime


def preflight():
    installer = packaging()
    with zipfile.ZipFile(DONOR) as archive:
        _, rows, runtime = inventory(archive, installer)
    print(f'Verified donor inventory: {len(rows)} manifest entries, {len(runtime)} runtime files', flush=True)
    if RIFE_PATHS - rows.keys():
        run(sys.executable, ROOT / 'scripts/ci/streaming-inputs.py', '--rife', timeout=630)


def extract(archive, member, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(member) as source, destination.open('xb') as output:
        shutil.copyfileobj(source, output)


def add_rife(installer):
    fallback = read(WORK / 'rife-input.json')
    prefix = 'Veyra-2.2.3-RadioSub-NVIDIA-Windows-x64/versions/2.2.3/'
    with zipfile.ZipFile(WORK / fallback['name']) as archive:
        for name, expected in RIFE.items():
            rel = f'runtime/rife/{name}'
            destination = APP / rel
            if not destination.exists():
                extract(archive, prefix + rel, destination)
            require(digest(destination) == expected, f'RIFE supplementation checksum mismatch: {rel}')
        for member in archive.infolist():
            rel = member.filename.removeprefix(prefix)
            if (rel.startswith('licenses/frame-generation/') and not member.is_dir()
                    and any(key in rel.lower() for key in ('rife', 'onnx', 'directml', 'vs-mlrt'))):
                installer.qml.validate_payload(rel)
                if not (APP / rel).exists():
                    extract(archive, member, APP / rel)
    return fallback


def stage_app(installer):
    APP.mkdir()
    with zipfile.ZipFile(DONOR) as archive:
        entries, rows, runtime = inventory(archive, installer)
        for name, row in rows.items():
            if name in PRODUCT_FILES or name in LOCAL_FILES or name.startswith(PRODUCT_DIRS):
                continue
            destination = APP / name
            extract(archive, entries[name], destination)
            require(digest(destination) == row['sha256'].lower(), f'Donor file checksum mismatch: {name}')
    fallback = add_rife(installer) if any(not (APP / p).is_file() for p in RIFE_PATHS) else None
    for name in ('DirectML.dll', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll'):
        require(any((APP / 'runtime' / folder / name).is_file()
                    for folder in ('vfg-dml', 'amd-vfg', 'nvidia-vfg', 'rife')), f'DirectML VFG dependency missing: {name}')

    qt = subprocess.check_output(['pwsh', '-NoProfile', '-Command',
        "$v=(Get-Item -LiteralPath 'C:/out/NVIDIA/app-stage/Qt6Core.dll').VersionInfo; "
        '"$($v.FileMajorPart).$($v.FileMinorPart).$($v.FileBuildPart)"'], text=True).strip()
    require(qt == os.environ['QT_VERSION'], f'Donor Qt runtime is {qt}, expected {os.environ["QT_VERSION"]}')
    shaders = list((BUILD / 'shaders').rglob('*.dxil'))
    require(any(p.name == 'RecordHudNv12.dxil' for p in shaders), 'Missing v2.2.5 recording/HUD shader')
    for shader in shaders:
        copy(shader, APP / shader.relative_to(BUILD))
    shutil.copytree(BUILD / 'qml/Veyra', APP / 'qml/Veyra')
    for name in PRODUCT_FILES - {installer.portable.WORKER}:
        copy(BUILD / name, APP / name)
    for name, source in VIRTUAL_CAMERA.items():
        copy(BUILD / source, APP / 'virtualcam' / name)
    for name in LOCAL_FILES:
        copy(ROOT / name, APP / name)
    copy(ROOT / 'third_party_local/amd/FidelityFX-SDK/sdk/LICENSE.txt', APP / 'licenses/ci/FidelityFX-SDK-1.1.4/LICENSE.txt')
    ffmpeg_files = []
    for prefix in (ABI, Path('C:/dovi')):
        for p in sorted((prefix / 'bin').glob('*.dll')):
            copy(p, APP / p.name)
            ffmpeg_files.append(record(APP / p.name, p.name))
    write(APP / 'licenses/FFMPEG-VEYRA-BUILD.json', dict(vcpkgCommit=os.environ['VCPKG_COMMIT'],
          overlaySha256=os.environ['OVERLAY_HASH'], packages=Path('C:/vcpkg-list.txt').read_text(encoding='utf-8').splitlines(),
          files=ffmpeg_files))
    for prefix, directory in ((ABI, 'ci'), (Path('C:/v/installed/x64-windows-static'), 'streaming')):
        for p in (prefix / 'share').glob('*/copyright'):
            copy(p, APP / 'licenses' / directory / p.parent.name / 'copyright')
    copy(Path(os.environ['DOVI_SOURCE']) / 'LICENSE', APP / 'licenses/LIBDOVI-LICENSE.txt')
    for p in (Path(os.environ['VCToolsRedistDir']) / 'x64/Microsoft.VC143.CRT').glob('*.dll'):
        copy(p, APP / p.name)

    files = [record(p, p.relative_to(APP).as_posix()) for p in sorted(APP.rglob('*')) if p.is_file()]
    write(APP / 'package-manifest.json', dict(schema=1, version=VERSION, gpuPackage=GPU, localOnly=True,
          releaseReady=False, productSourceCommit=os.environ['GITHUB_SHA'], files=files))
    return len(runtime), len(files), fallback


def stage_gamesub():
    sys.path.insert(0, str(ROOT / 'scripts/gamesub'))
    from stage_runtime import copy_libs, copy_runtime, prepare, stage_hud

    runtime = WORK / 'gamesub-wheel-cache/python.zip'
    libs = WORK / 'gamesub-wheel-cache/libs'
    prepare(runtime, libs, compact=True)
    GAMESUB.mkdir()
    copy_runtime(runtime, GAMESUB / 'runtime')
    copy_libs(libs, GAMESUB / 'libs', compact=True)
    shutil.copytree(ROOT / 'scripts/gamesub/python/gamesub', GAMESUB / 'app/gamesub',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
    copy(ROOT / 'scripts/gamesub/engine.json', GAMESUB / 'engine.json')
    stage_hud(GAMESUB / 'ui')
    write(GAMESUB / 'update-version.json', {'plugin': 1, 'host': VERSION})
    check_gamesub_runtime(GAMESUB)


def check_gamesub_runtime(root, *, native=False):
    imports = ('import ctypes,pathlib,sys,zstandard,numba,numpy,scipy,soundfile,gamesub.prepare_resources;'
               " assert ctypes.CDLL(str(pathlib.Path(sys.executable).parent / 'libcrypto-3.dll')).EVP_DigestVerify")
    if native:
        imports += ('; p=pathlib.Path(gamesub.prepare_resources.__file__).parent; '
                    '[ctypes.CDLL(str(p/n)) for n in ("gamesub_compat.dll","gs_stream_native.dll")]')
    run(root / 'runtime/python.exe', '-B', '-c', imports, timeout=60)


def build():
    OUT.mkdir(parents=True, exist_ok=False)
    installer = packaging()
    trust = read(BUILD / 'portable-update-trust.json')
    require(trust == {'publicKey': '', 'testBuild': False}, 'Installer must not trust the official app update feed')
    verified, files, rife = stage_app(installer)
    for name in NATIVE:
        paths = list(Path('C:/gs-native').rglob(name))
        require(len(paths) == 1, f'Expected exactly one locally built {name}')
        copy(paths[0], GAMESUB / 'app/gamesub' / name)
    crt = Path(os.environ['VCToolsRedistDir']) / 'x64/Microsoft.VC143.CRT'
    for name in ('msvcp140.dll', 'msvcp140_1.dll'):
        copy(crt / name, GAMESUB / 'runtime' / name)
    check_gamesub_runtime(GAMESUB, native=True)

    compiler = WORK / 'inno-7.1.1'
    run('gh', 'release', 'download', 'is-7_1_1', '-R', 'jrsoftware/issrc', '-p', INNO_FILE, '-D', WORK, timeout=180)
    require(digest(WORK / INNO_FILE) == INNO_SHA, 'Inno Setup download checksum mismatch')
    run(WORK / INNO_FILE, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-',
        '/DIR=' + str(compiler), '/LOG=' + str(OUT / 'inno-install.log'), timeout=150)
    scratch = OUT / 'iscc-work'
    scratch.mkdir()
    installer.build_setup(argparse.Namespace(stage=APP.resolve(), build=BUILD.resolve(), local_test=True,
        output=OUT, work_dir=scratch, iscc=compiler / 'ISCC.exe', sign_tool=None, log=OUT / 'iscc.log',
        gamesub_runtime=GAMESUB.resolve()))

    source = OUT / f'Veyra-{VERSION}-{GPU}-local-source.zip'
    run('git', 'archive', '--format=zip', '--prefix=Veyra-source/', '-o', source, os.environ['GITHUB_SHA'], timeout=90)
    inputs = read(WORK / 'release-inputs.json')
    archives = [TARGET, source]
    for asset in inputs:
        if '/v2.2.5-sources/' in asset['url']:
            dependency_source = OUT / asset['name']
            copy(WORK / asset['name'], dependency_source)
            require(digest(dependency_source) == asset['sha256'], f'Invalid source archive: {dependency_source.name}')
            archives.append(dependency_source)
    (OUT / 'SHA256SUMS.txt').write_text(''.join(digest(p) + '  ' + p.name + '\n' for p in archives), encoding='ascii')
    write(OUT / 'BUILD-INFO.json', dict(version=VERSION, flavor=GPU, commit=os.environ['GITHUB_SHA'],
          installer=TARGET.name, bytes=TARGET.stat().st_size, sha256=digest(TARGET), inno='7.1.1 x64',
          inputs=inputs, supplemental_rife=rife, sdks=read(Path('C:/sdk-manifest.json')),
          donor_runtime_files_verified=verified, app_stage_files=files, official_online_update=False,
          authenticode_signed=False, gamesub_database_bundled=False, features=read(BUILD / 'streaming-features.json'),
          tests=read(BUILD / 'streaming-tests.json'), hardware_tested=False))


def smoke():
    installed = OUT / 'installed-smoke'
    app = installed / 'app'
    gamesub = installed / 'GameSub'
    profile = OUT / 'smoke-profile'
    profile.mkdir()
    env = {**os.environ, 'APPDATA': str(profile), 'LOCALAPPDATA': str(profile), 'QT_QPA_PLATFORM': 'offscreen',
           'QT_QUICK_BACKEND': 'software', 'QML_DISABLE_DISK_CACHE': '1', 'GAMESUB_OBS_PORT': '0'}

    def install(log):
        run(TARGET, '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-', '/TASKS=',
            '/DIR=' + str(installed), '/LOG=' + str(OUT / log), timeout=290, env=env)

    install('installer-smoke.log')
    require((installed / 'current-version.txt').read_text().splitlines()[0] == VERSION, 'Wrong installed version')
    require((installed / 'veyra-installation.txt').read_text() == 'Veyra.Win64.' + GPU, 'Wrong installer marker')
    require((installed / 'unins000.exe').is_file(), 'Missing uninstaller')
    require(read(installed / 'portable-update-trust.json') == {'publicKey': '', 'testBuild': False}, 'Unexpected installed update trust')
    require(digest(TARGET) == read(OUT / 'BUILD-INFO.json')['sha256'], 'Installer changed before smoke')
    for name in PRODUCT_FILES:
        require(digest(app / name) == digest(BUILD / name), f'Installed binary differs: {name}')
    for name in VIRTUAL_CAMERA:
        require(digest(app / 'virtualcam' / name) == digest(APP / 'virtualcam' / name), f'Installed virtual camera file differs: {name}')
    for name in ('Main.qml', 'SettingsPage.qml'):
        rel = 'qml/Veyra/' + name
        require(digest(app / rel) == digest(ROOT / rel), f'Installed QML differs: {rel}')
    for name in ('Hud.qml', 'VideoOverlayLayer.qml', 'PoliceChannelOverlay.qml', 'RadioLyricsOverlay.qml'):
        require(digest(gamesub / 'ui' / name) == digest(ROOT / 'qml/Veyra/overlay' / name), f'Installed HUD differs: {name}')
    require(not (gamesub / 'resources.json').exists() and not (gamesub / 'police').exists(), 'Setup bundled a subtitle database')
    check_gamesub_runtime(gamesub, native=True)
    write(gamesub / 'update-sources.json', {'enabled': False})

    # The fixture exercises the same launcher preparation path as the optional database pack.
    sys.path[:0] = [str(ROOT / 'scripts/gamesub/python'), str(ROOT / 'scripts/gamesub'), str(ROOT / 'scripts/gamesub/tests')]
    from test_prepare_resources import PrepareResourcesTests

    testcase = PrepareResourcesTests()
    try:
        testcase.setUp()
        shutil.copytree(testcase.small, gamesub, dirs_exist_ok=True)
        run(installed / 'Veyra.exe', '--portable-update-probe', VERSION, '--data-dir', profile,
            '--exit-after', '2500', cwd=installed, env=env, timeout=100)
        require((app / 'licenses/INNO-SETUP.txt').is_file(), 'Launcher removed the installed Inno Setup license')
        require((gamesub / 'prepare-ready.txt').read_bytes() == (gamesub / 'prepare-needed.txt').read_bytes(),
                'Compact resources not prepared by the launcher')
        resources = {p.relative_to(testcase.full): digest(p) for p in testcase.full.rglob('*') if p.is_file()}
        for name, expected in resources.items():
            require(digest(gamesub / name) == expected, f'Prepared resource differs: {name}')
        install('installer-repair.log')
        for name, expected in resources.items():
            require(digest(gamesub / name) == expected, f'Repair installer altered a database file: {name}')
    finally:
        testcase.doCleanups()
    write(OUT / 'installer-smoke.json', dict(silent_install=True, launch=True, compact_resources_byte_exact=True,
          existing_database_preserved_on_repair=True, hardware_tested=False))


if __name__ == '__main__':
    phases = dict(preflight=preflight, runtime=stage_gamesub, build=build, smoke=smoke)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=phases)
    phases[parser.parse_args().phase]()
