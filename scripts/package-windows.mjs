#!/usr/bin/env node
// One-command Windows packaging: frontend build -> cached stage assembly ->
// package scan -> NSIS installer -> release artifact + report.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const BUILD = path.join(ROOT, 'build', 'phase4');
const CACHE = path.join(BUILD, 'cache');
const STAGE = path.join(BUILD, 'stage');
const RELEASE = path.join(BUILD, 'release');
const args = new Set(process.argv.slice(2));
const skipFrontend = args.has('--skip-frontend');
const skipInstaller = args.has('--skip-installer');
const skipScan = args.has('--skip-scan');
const rebuildRuntime = args.has('--rebuild-runtime');

const RUNTIME = {
  pythonVersion: '3.12.4',
  zipName: 'python-3.12.4-embed-amd64.zip',
  zipUrl: 'https://www.python.org/ftp/python/3.12.4/python-3.12.4-embed-amd64.zip',
};
const FFMPEG = {
  assetName: 'ffmpeg-n9.1-latest-win64-lgpl-9.1.zip',
  zipSha256: 'deddaed10b3f66826c37fb1cebbee54269f0657255f9317a55a67318449b0737',
  targetUrl: 'https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/latest/ffmpeg-n9.1-latest-win64-lgpl-9.1.zip',
  mirrors: ['https://ghfile.geekertao.top/', 'https://gh.monlor.com/', 'https://ghfast.top/', 'https://gh-proxy.com/'],
  ffmpegSha256: '7fbe032ef8f8dfde7f0f69a3880b8b1d5c022464173a4337ef56639ef8d2619f',
  ffprobeSha256: '4946b6a1cf609a8c8ba9ea9f93cbf9aa5c66fc203f29a30e5284595f936a3f1b',
};
const FONT = {
  name: 'NotoSansSC-Regular.otf',
  url: 'https://cdn.jsdelivr.net/gh/notofonts/noto-cjk@main/Sans/OTF/SimplifiedChinese/NotoSansCJKsc-Regular.otf',
  sha256: '2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b',
};
const timings = {};
const cacheFlags = { runtimeReused: false, ffmpegReused: false, electronDepsReused: false };

function log(message) { console.log('[package] ' + message); }
function fail(message) { console.error('[package] ERROR: ' + message); process.exit(1); }

function run(command, commandArgs, options = {}) {
  const result = spawnSync(command, commandArgs, {
    cwd: options.cwd || ROOT,
    env: { ...process.env, ...(options.env || {}) },
    stdio: options.stdio || 'inherit',
    shell: Boolean(options.shell),
    encoding: 'utf8',
  });
  if (result.status !== 0) {
    fail((options.label || command) + ' failed with exit code ' + result.status);
  }
  return result;
}

function timed(name, fn) {
  const started = Date.now();
  const value = fn();
  timings[name + 'Seconds'] = Number(((Date.now() - started) / 1000).toFixed(1));
  log(name + ' done in ' + timings[name + 'Seconds'] + 's');
  return value;
}

function sha256File(file) {
  const hash = crypto.createHash('sha256');
  hash.update(fs.readFileSync(file));
  return hash.digest('hex');
}

function ensureDir(dir) { fs.mkdirSync(dir, { recursive: true }); }

const SEMVER_PATTERN = /^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$/;

function normalizeVersion(raw, source) {
  const value = String(raw ?? '').trim().replace(/^v/i, '');
  if (!SEMVER_PATTERN.test(value)) {
    fail('版本号格式无效（' + source + '）：' + JSON.stringify(raw) + '，应类似 0.4.0');
  }
  return value;
}

// Single source of truth: root VERSION.txt (legacy VERSION is still accepted,
// then fallback to electron/package.json when neither file exists).
const VERSION_FILE_NAMES = ['VERSION.txt', 'VERSION'];

function findVersionFileName(root = ROOT) {
  return VERSION_FILE_NAMES.find((name) => fs.existsSync(path.join(root, name))) || null;
}

function resolveAppVersion(root = ROOT) {
  const versionFileName = findVersionFileName(root);
  if (versionFileName) {
    const versionPath = path.join(root, versionFileName);
    const declared = fs.readFileSync(versionPath, 'utf8').trim();
    if (!declared) fail(versionFileName + ' 文件为空');
    return normalizeVersion(declared, versionFileName);
  }
  const pkgPath = path.join(root, 'electron', 'package.json');
  if (!fs.existsSync(pkgPath)) fail('缺少 VERSION.txt 与 electron/package.json，无法确定版本号');
  const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
  return normalizeVersion(pkg.version, 'electron/package.json');
}

// Keep electron-builder, packaged app.getVersion() and lockfile metadata in
// sync with VERSION.txt without requiring a manual second edit.
function syncElectronVersion(root, version) {
  const normalized = normalizeVersion(version, '同步目标');
  const electronDir = path.join(root, 'electron');
  const changedPaths = [];
  for (const [fileName, updateLock] of [['package.json', false], ['package-lock.json', true]]) {
    const filePath = path.join(electronDir, fileName);
    if (!fs.existsSync(filePath)) continue;
    const raw = fs.readFileSync(filePath, 'utf8');
    let data;
    try {
      data = JSON.parse(raw);
    } catch (error) {
      fail(filePath + ' 不是合法 JSON：' + error.message);
    }
    let changed = false;
    if (data.version !== normalized) {
      data.version = normalized;
      changed = true;
    }
    if (updateLock && data.packages && data.packages[''] && data.packages[''].version !== normalized) {
      data.packages[''].version = normalized;
      changed = true;
    }
    if (!changed) continue;
    const trailingNewline = raw.endsWith('\n') ? '\n' : '';
    fs.writeFileSync(filePath, JSON.stringify(data, null, 2) + trailingNewline, 'utf8');
    changedPaths.push(path.relative(root, filePath));
  }
  const pkgPath = path.join(electronDir, 'package.json');
  if (!fs.existsSync(pkgPath)) fail('缺少 electron/package.json，无法同步版本号');
  const synced = JSON.parse(fs.readFileSync(pkgPath, 'utf8')).version;
  if (synced !== normalized) {
    fail('版本号同步失败：electron/package.json 为 ' + synced + '，期望 ' + normalized);
  }
  if (changedPaths.length) {
    log('version synced to ' + normalized + ' -> ' + changedPaths.join(', '));
  }
  return changedPaths;
}

// App version changes should not invalidate the node_modules install cache.
function electronDepsHash(electronDir) {
  const pkgPath = path.join(electronDir, 'package.json');
  const lockPath = path.join(electronDir, 'package-lock.json');
  const pkg = JSON.parse(fs.readFileSync(pkgPath, 'utf8'));
  delete pkg.version;
  const hash = crypto.createHash('sha256').update(JSON.stringify(pkg));
  if (fs.existsSync(lockPath)) {
    const lock = JSON.parse(fs.readFileSync(lockPath, 'utf8'));
    delete lock.version;
    if (lock.packages && lock.packages['']) delete lock.packages[''].version;
    hash.update(JSON.stringify(lock));
  } else {
    hash.update(Buffer.from(''));
  }
  return hash.digest('hex');
}

function legacyElectronDepsHash(electronDir) {
  const packageLock = path.join(electronDir, 'package-lock.json');
  return crypto.createHash('sha256')
    .update(fs.readFileSync(path.join(electronDir, 'package.json')))
    .update(fs.existsSync(packageLock) ? fs.readFileSync(packageLock) : Buffer.from(''))
    .digest('hex');
}

function copyFiltered(src, dest, predicate) {
  if (!fs.existsSync(src)) return;
  const stat = fs.statSync(src);
  if (stat.isDirectory()) {
    ensureDir(dest);
    for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
      if (predicate && !predicate(entry.name, true)) continue;
      copyFiltered(path.join(src, entry.name), path.join(dest, entry.name), predicate);
    }
  } else {
    ensureDir(path.dirname(dest));
    fs.copyFileSync(src, dest);
  }
}

function copyFileCached(src, dest) {
  if (!fs.existsSync(src)) fail('missing source file: ' + src);
  if (fs.existsSync(dest) && fs.statSync(dest).size === fs.statSync(src).size) return false;
  ensureDir(path.dirname(dest));
  fs.copyFileSync(src, dest);
  return true;
}

function downloadTo(url, dest) {
  ensureDir(path.dirname(dest));
  const result = spawnSync('curl.exe', ['-sL', '--retry', '3', '--retry-delay', '2', '--connect-timeout', '20', '--max-time', '900', '-o', dest, url], { stdio: 'inherit' });
  if (result.status !== 0 || !fs.existsSync(dest)) fail('download failed: ' + url);
}

function extractZipWithPython(zipPath, destDir, names) {
  ensureDir(destDir);
  const code = [
    'import sys, zipfile, pathlib',
    'zip_path, out_dir = sys.argv[1], pathlib.Path(sys.argv[2])',
    'wanted = set(x.lower() for x in sys.argv[3:])',
    'with zipfile.ZipFile(zip_path) as z:',
    '    for info in z.infolist():',
    '        base = pathlib.PurePosixPath(info.filename).name',
    '        if wanted and base.lower() not in wanted: continue',
    '        target = out_dir / base',
    '        with z.open(info) as src, open(target, "wb") as dst:',
    '            while True:',
    '                chunk = src.read(1024*1024)',
    '                if not chunk: break',
    '                dst.write(chunk)',
    '        print("extracted", info.filename, "->", target)',
  ].join('\n');
  run('python', ['-c', code, zipPath, destDir, ...names], { label: 'extract zip' });
}

function ensurePythonRuntime() {
  const runtimeDir = path.join(STAGE, 'runtime');
  const markerPath = path.join(runtimeDir, '.package-cache.json');
  const lockPath = path.join(ROOT, 'backend', 'requirements-lock.txt');
  const lockSha = sha256File(lockPath);
  const zipCache = path.join(CACHE, 'runtime', RUNTIME.zipName);
  const stage1Zip = path.join(ROOT, 'build', 'phase1', 'runtime', RUNTIME.zipName);
  if (!fs.existsSync(zipCache)) {
    ensureDir(path.dirname(zipCache));
    if (fs.existsSync(stage1Zip)) fs.copyFileSync(stage1Zip, zipCache);
    else downloadTo(RUNTIME.zipUrl, zipCache);
  }
  const zipSha = sha256File(zipCache);
  if (!rebuildRuntime && fs.existsSync(markerPath) && fs.existsSync(path.join(runtimeDir, 'python.exe'))) {
    try {
      const marker = JSON.parse(fs.readFileSync(markerPath, 'utf8'));
      if (marker.lockSha256 === lockSha && marker.zipSha256 === zipSha) {
        cacheFlags.runtimeReused = true;
        log('runtime cache hit (lock unchanged, ' + marker.builtAt + ')');
        return;
      }
    } catch (_error) { /* rebuild */ }
  }
  log('assembling unified Python runtime (requirements changed or first run)');
  fs.rmSync(runtimeDir, { recursive: true, force: true });
  ensureDir(runtimeDir);
  run('powershell.exe', ['-NoProfile', '-Command', "Expand-Archive -LiteralPath '" + zipCache.replace(/'/g, "''") + "' -DestinationPath '" + runtimeDir.replace(/'/g, "''") + "' -Force"], { label: 'extract python embeddable' });
  fs.writeFileSync(path.join(runtimeDir, 'python312._pth'), ['python312.zip', '.', 'site-packages', '..\\app\\backend', '..\\app\\analysis_engine', 'import site'].join('\n') + '\n', 'utf8');
  const sitePackages = path.join(runtimeDir, 'site-packages');
  ensureDir(sitePackages);
  run('python', ['-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--no-deps', '--target', sitePackages, '-r', lockPath, '-i', 'https://mirrors.aliyun.com/pypi/simple/'], { label: 'install runtime site-packages' });
  const prune = (dir) => {
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) {
        if (entry.name === '__pycache__') fs.rmSync(full, { recursive: true, force: true });
        else prune(full);
      }
    }
  };
  prune(sitePackages);
  fs.rmSync(path.join(sitePackages, 'bin'), { recursive: true, force: true });
  fs.writeFileSync(markerPath, JSON.stringify({ lockSha256: lockSha, zipSha256: zipSha, builtAt: new Date().toISOString() }, null, 2) + '\n', 'utf8');
}

function ensureFfmpeg() {
  const zipPath = path.join(CACHE, 'ffmpeg', FFMPEG.assetName);
  if (!fs.existsSync(zipPath)) {
    let downloaded = false;
    for (const mirror of FFMPEG.mirrors) {
      try {
        log('downloading LGPL FFmpeg via ' + mirror);
        downloadTo(mirror + FFMPEG.targetUrl, zipPath);
        if (fs.existsSync(zipPath) && sha256File(zipPath) === FFMPEG.zipSha256) { downloaded = true; break; }
        log('mirror hash mismatch, trying next');
      } catch (_error) { /* try next */ }
    }
    if (!downloaded) fail('could not download pinned LGPL FFmpeg zip (expected sha256 ' + FFMPEG.zipSha256 + ')');
  }
  if (sha256File(zipPath) !== FFMPEG.zipSha256) fail('cached FFmpeg zip sha256 mismatch: ' + zipPath);
  const extracted = path.join(CACHE, 'ffmpeg', 'extracted');
  const ffmpeg = path.join(extracted, 'ffmpeg.exe');
  const ffprobe = path.join(extracted, 'ffprobe.exe');
  const license = path.join(extracted, 'LICENSE.txt');
  if (!fs.existsSync(ffmpeg) || !fs.existsSync(ffprobe) || sha256File(ffmpeg) !== FFMPEG.ffmpegSha256 || sha256File(ffprobe) !== FFMPEG.ffprobeSha256) {
    fs.rmSync(extracted, { recursive: true, force: true });
    extractZipWithPython(zipPath, extracted, ['ffmpeg.exe', 'ffprobe.exe', 'LICENSE.txt']);
    if (sha256File(ffmpeg) !== FFMPEG.ffmpegSha256 || sha256File(ffprobe) !== FFMPEG.ffprobeSha256) fail('extracted FFmpeg binaries sha256 mismatch');
  } else {
    cacheFlags.ffmpegReused = true;
    log('FFmpeg cache hit (pinned LGPL 9.1 build)');
  }
  return { ffmpeg, ffprobe, license };
}

function ensureFont() {
  const cached = path.join(CACHE, 'fonts', FONT.name);
  const licenseCached = path.join(CACHE, 'fonts', 'OFL-NotoSansCJK.txt');
  if (!fs.existsSync(cached)) {
    log('downloading OFL font');
    downloadTo(FONT.url, cached);
  }
  if (sha256File(cached) !== FONT.sha256) fail('font sha256 mismatch');
  if (!fs.existsSync(licenseCached)) {
    downloadTo('https://cdn.jsdelivr.net/gh/notofonts/noto-cjk@main/Sans/LICENSE', licenseCached);
  }
  return { font: cached, license: licenseCached };
}

function ensureElectronDeps() {
  const electronDir = path.join(ROOT, 'electron');
  const markerPath = path.join(electronDir, '.install-hash');
  const inputHash = electronDepsHash(electronDir);
  // Accept the previous raw-file hash once so existing installs do not need a
  // network reinstall just because the hash now ignores the app version field.
  const legacyInputHash = legacyElectronDepsHash(electronDir);
  const binary = path.join(electronDir, 'node_modules', 'electron', 'dist', 'electron.exe');
  if (fs.existsSync(markerPath) && fs.existsSync(binary)) {
    try {
      const marker = JSON.parse(fs.readFileSync(markerPath, 'utf8'));
      if (marker.inputHash === inputHash || marker.inputHash === legacyInputHash) {
        if (marker.inputHash !== inputHash) {
          fs.writeFileSync(markerPath, JSON.stringify({ ...marker, inputHash }, null, 2) + '\n', 'utf8');
        }
        cacheFlags.electronDepsReused = true;
        log('Electron dependencies cache hit');
        return electronDir;
      }
    } catch (_error) { /* reinstall */ }
  }
  log('installing Electron dependencies');
  run('npm', ['install', '--no-audit', '--no-fund'], { cwd: electronDir, shell: true, env: { npm_config_registry: 'https://registry.npmmirror.com' }, label: 'npm install (electron)' });
  if (!fs.existsSync(binary)) {
    log('downloading Electron binary via npmmirror');
    run('node', ['install.js'], { cwd: path.join(electronDir, 'node_modules', 'electron'), env: { ELECTRON_MIRROR: 'https://npmmirror.com/mirrors/electron/' }, label: 'electron binary download' });
  }
  if (!fs.existsSync(binary)) fail('Electron binary missing after install');
  fs.writeFileSync(markerPath, JSON.stringify({ inputHash, installedAt: new Date().toISOString() }, null, 2) + '\n', 'utf8');
  return electronDir;
}

function buildFrontend() {
  const frontendDir = path.join(ROOT, 'frontend');
  if (!fs.existsSync(path.join(frontendDir, 'node_modules'))) {
    run('npm', ['install', '--no-audit', '--no-fund'], { cwd: frontendDir, shell: true, label: 'npm install (frontend)' });
  }
  run('npm', ['run', 'build'], { cwd: frontendDir, shell: true, label: 'frontend build' });
}

function prunePythonCaches(dir) {
  if (!fs.existsSync(dir)) return;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (!entry.isDirectory()) {
      if (entry.name.endsWith('.pyc') || entry.name.endsWith('.pyo')) fs.rmSync(full, { force: true });
      continue;
    }
    if (entry.name === '__pycache__') fs.rmSync(full, { recursive: true, force: true });
    else prunePythonCaches(full);
  }
}

function scrubCedDebugPaths(file) {
  const original = fs.readFileSync(file);
  const pattern = /C:\\Users\\[^\\\x00]+\\[^\x00]*?\\ced\.cpp\\/g;
  let replaced = 0;
  const patched = Buffer.from(original);
  for (const match of original.toString('latin1').matchAll(/C:\\Users\\[^\\\x00]+\\[^\x00]*?\\ced\.cpp\\/g)) {
    const start = match.index;
    const length = match[0].length;
    const replacement = Buffer.from('ced.cpp\\', 'latin1');
    if (length < replacement.length) continue;
    patched.fill(0, start, start + length);
    replacement.copy(patched, start);
    replaced += 1;
  }
  if (replaced > 0) {
    fs.chmodSync(file, 0o666);
    fs.writeFileSync(file, patched);
    log('scrubbed ' + replaced + ' compile-time debug path(s) from ' + path.basename(file));
  }
}

function stageResources() {
  fs.rmSync(path.join(STAGE, 'app'), { recursive: true, force: true });
  fs.rmSync(path.join(STAGE, 'bin'), { recursive: true, force: true });
  fs.rmSync(path.join(STAGE, 'runtime', 'site-packages', 'bin'), { recursive: true, force: true });
  prunePythonCaches(path.join(STAGE, 'runtime'));
  ensureDir(path.join(STAGE, 'app', 'backend'));
  ensureDir(path.join(STAGE, 'app', 'analysis_engine'));
  ensureDir(path.join(STAGE, 'app', 'frontend'));
  ensureDir(path.join(STAGE, 'app', 'assets'));
  ensureDir(path.join(STAGE, 'bin'));

  const skipPythonCache = (name) => name !== '__pycache__' && !name.endsWith('.pyc') && name !== '.pytest_cache' && name !== '.env';
  copyFiltered(path.join(ROOT, 'backend', 'app'), path.join(STAGE, 'app', 'backend', 'app'), (name, isDir) => skipPythonCache(name) && !(isDir && name === 'tests'));
  copyFiltered(path.join(ROOT, 'backend', 'model_gateway'), path.join(STAGE, 'app', 'backend', 'model_gateway'), skipPythonCache);
  copyFileCached(path.join(ROOT, 'backend', 'desktop_entry.py'), path.join(STAGE, 'app', 'backend', 'desktop_entry.py'));

  const engineSrc = path.join(ROOT, 'backend', 'analysis_engine');
  copyFiltered(path.join(engineSrc, 'storyforge'), path.join(STAGE, 'app', 'analysis_engine', 'storyforge'), skipPythonCache);
  for (const rel of ['main.py', 'config.json', 'models/silero_vad.onnx', 'ced.cpp/ced-cli.exe', 'ced.cpp/ced-base-f16.gguf']) {
    copyFileCached(path.join(engineSrc, rel), path.join(STAGE, 'app', 'analysis_engine', rel));
  }
  scrubCedDebugPaths(path.join(STAGE, 'app', 'analysis_engine', 'ced.cpp', 'ced-cli.exe'));

  copyFiltered(path.join(ROOT, 'frontend', 'dist'), path.join(STAGE, 'app', 'frontend', 'dist'), null);
  copyFiltered(path.join(ROOT, 'storage', 'asset_library'), path.join(STAGE, 'app', 'assets', 'asset_library'), (name) => name !== '.gitkeep');

  const ff = ensureFfmpeg();
  copyFileCached(ff.ffmpeg, path.join(STAGE, 'bin', 'ffmpeg.exe'));
  copyFileCached(ff.ffprobe, path.join(STAGE, 'bin', 'ffprobe.exe'));
  copyFileCached(path.join(ROOT, 'backend', 'bin', 'resvg.exe'), path.join(STAGE, 'bin', 'resvg.exe'));
  copyFileCached(ff.license, path.join(STAGE, 'bin', 'FFmpeg-LICENSE.txt'));

  const font = ensureFont();
  copyFileCached(font.font, path.join(STAGE, 'app', 'assets', 'fonts', FONT.name));
  copyFileCached(font.license, path.join(STAGE, 'app', 'assets', 'fonts', 'OFL-NotoSansCJK.txt'));

  const notices = [
    'StoryForge Windows package third-party notices',
    '',
    'FFmpeg / ffprobe: BtbN FFmpeg-Builds LGPL build',
    '  version: ffmpeg version n9.1-55-g7b14643730-20261222',
    '  archive sha256: ' + FFMPEG.zipSha256,
    '  license: LGPL (no --enable-gpl / --enable-nonfree / --enable-libx264)',
    '  included under resources/bin/ with FFmpeg-LICENSE.txt',
    '',
    'Noto Sans CJK SC (NotoSansSC-Regular.otf): SIL Open Font License 1.1',
    '  sha256: ' + FONT.sha256,
    '  license text: resources/app/assets/fonts/OFL-NotoSansCJK.txt',
    '',
    'CED audio event model (ced-cli.exe + ced-base-f16.gguf): bundled as-is;',
    '  license terms were not provided with the upstream files (risk recorded in release plan).',
    '',
    'resvg.exe and Silero VAD model: bundled from the project repository.',
    '',
  ].join('\n');
  fs.writeFileSync(path.join(STAGE, 'THIRD_PARTY_NOTICES.txt'), notices, 'utf8');
}

function main() {
  log('StoryForge Windows packaging started');
  // Resolve and sync the single-source version before the electron dependency
  // cache check so electron-builder and app.getVersion() always agree.
  const appVersion = resolveAppVersion();
  const versionSource = findVersionFileName(ROOT) || 'electron/package.json';
  syncElectronVersion(ROOT, appVersion);
  log('version: ' + appVersion + ' (source: ' + versionSource + ')');
  ensureDir(BUILD); ensureDir(CACHE); ensureDir(STAGE); ensureDir(RELEASE);
  const electronDir = timed('electron-deps', ensureElectronDeps);
  if (!skipFrontend) timed('frontend-build', buildFrontend);
  timed('runtime', ensurePythonRuntime);
  timed('stage', stageResources);
  if (!skipScan) {
    timed('package-scan', () => {
      run('python', [path.join(ROOT, 'scripts', 'verify_package.py'), '--target', STAGE, '--output', path.join(BUILD, 'scan-report.json')], { label: 'package scan' });
    });
  }
  if (skipInstaller) {
    log('--skip-installer set; stopping before electron-builder');
    return;
  }
  timed('electron-builder', () => {
    run('npx', ['--no-install', 'electron-builder', '--win', 'nsis', '--x64', '--config', 'electron-builder.yml'], {
      cwd: electronDir,
      shell: true,
      env: {
        CSC_IDENTITY_AUTO_DISCOVERY: 'false',
        ELECTRON_MIRROR: 'https://npmmirror.com/mirrors/electron/',
        ELECTRON_BUILDER_BINARIES_MIRROR: 'https://npmmirror.com/mirrors/electron-builder-binaries/',
      },
      label: 'electron-builder',
    });
  });
  const pkg = JSON.parse(fs.readFileSync(path.join(electronDir, 'package.json'), 'utf8'));
  const artifact = path.join(BUILD, 'electron-dist', 'StoryForge-Setup-' + pkg.version + '.exe');
  if (!fs.existsSync(artifact)) fail('installer artifact missing: ' + artifact);
  const releaseInstaller = path.join(RELEASE, path.basename(artifact));
  fs.copyFileSync(artifact, releaseInstaller);
  const stats = (dir) => {
    let files = 0; let bytes = 0;
    const walk = (d) => {
      for (const entry of fs.readdirSync(d, { withFileTypes: true })) {
        const full = path.join(d, entry.name);
        if (entry.isDirectory()) walk(full);
        else { files += 1; bytes += fs.statSync(full).size; }
      }
    };
    walk(dir);
    return { files, bytes };
  };
  const stageStats = stats(STAGE);
  const report = {
    version: pkg.version,
    generatedAt: new Date().toISOString(),
    installer: releaseInstaller,
    installerSha256: sha256File(releaseInstaller),
    installerBytes: fs.statSync(releaseInstaller).size,
    stageBytes: stageStats.bytes,
    stageFiles: stageStats.files,
    cache: cacheFlags,
    timingsSeconds: timings,
    scanReport: path.join(BUILD, 'scan-report.json'),
  };
  fs.writeFileSync(path.join(BUILD, 'package-report.json'), JSON.stringify(report, null, 2) + '\n', 'utf8');
  log('installer: ' + releaseInstaller);
  log('size: ' + (report.installerBytes / 1024 / 1024).toFixed(1) + ' MiB');
  log('sha256: ' + report.installerSha256);
  log('cache flags: ' + JSON.stringify(cacheFlags));
}

const invokedDirectly = process.argv[1]
  && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));
if (invokedDirectly) main();

export {
  electronDepsHash,
  findVersionFileName,
  legacyElectronDepsHash,
  normalizeVersion,
  resolveAppVersion,
  syncElectronVersion,
};
