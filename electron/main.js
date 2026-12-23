'use strict';

const { app, BrowserWindow, Tray, Menu, nativeImage, dialog, shell, ipcMain, session } = require('electron');
const { spawn, spawnSync } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');

const APP_NAME = 'StoryForge';
const PREFERRED_PORT = 17860;
const HEALTH_TIMEOUT_MS = 90000;

let mainWindow = null;
let tray = null;
let backendProcess = null;
let backendPort = null;
let apiToken = null;
let dataDir = null;
let appConfigPath = null;
let isQuitting = false;
let backendLogStream = null;
let backendStderrTail = '';
let smokeMode = process.env.STORYFORGE_SMOKE_TEST === '1';
let smokeReportPath = process.env.STORYFORGE_SMOKE_REPORT || null;

function resourcesRoot() {
  return app.isPackaged ? process.resourcesPath : path.resolve(__dirname, '..', 'build', 'phase4', 'stage');
}

function defaultDataDir() {
  const base = process.env.LOCALAPPDATA || path.join(app.getPath('home'), 'AppData', 'Local');
  return path.join(base, APP_NAME);
}

function resolveAppConfigPath() {
  const base = process.env.APPDATA || app.getPath('appData');
  return path.join(base, APP_NAME, 'app-config.json');
}

function readConfig() {
  try {
    const payload = JSON.parse(fs.readFileSync(appConfigPath, 'utf8'));
    return payload && typeof payload === 'object' ? payload : {};
  } catch (_error) {
    return {};
  }
}

function writeConfig(updates) {
  const payload = { ...readConfig(), ...updates };
  fs.mkdirSync(path.dirname(appConfigPath), { recursive: true });
  const temporary = appConfigPath + '.' + crypto.randomBytes(6).toString('hex') + '.tmp';
  fs.writeFileSync(temporary, JSON.stringify(payload, null, 2) + '\n', 'utf8');
  fs.renameSync(temporary, appConfigPath);
  return payload;
}

function validateDataDir(rawPath) {
  const text = String(rawPath || '').trim();
  if (!text) return { ok: false, message: '数据目录不能为空' };
  if (!path.isAbsolute(text)) return { ok: false, message: '数据目录必须是绝对路径' };
  const candidate = path.resolve(text);
  const programRoot = app.isPackaged ? path.dirname(process.execPath) : path.resolve(__dirname, '..');
  const lowerCandidate = candidate.toLowerCase();
  const lowerProgram = programRoot.toLowerCase();
  if (lowerCandidate === lowerProgram || lowerCandidate.startsWith(lowerProgram + path.sep)) {
    return { ok: false, message: '数据目录不能是程序目录或位于程序目录内' };
  }
  try {
    if (fs.existsSync(candidate) && !fs.statSync(candidate).isDirectory()) {
      return { ok: false, message: '数据目录路径指向一个文件' };
    }
    fs.mkdirSync(candidate, { recursive: true });
    const probe = path.join(candidate, '.storyforge-write-probe-' + crypto.randomBytes(4).toString('hex'));
    fs.writeFileSync(probe, 'ok');
    fs.unlinkSync(probe);
  } catch (error) {
    return { ok: false, message: '数据目录不可写：' + error.message };
  }
  return { ok: true, path: candidate };
}

function chooseDataDirOnFirstRun() {
  const config = readConfig();
  if (smokeMode) {
    const candidate = typeof config.data_dir === 'string' && config.data_dir.trim()
      ? path.resolve(config.data_dir.trim())
      : defaultDataDir();
    const checked = validateDataDir(candidate);
    if (!checked.ok) throw new Error('数据目录无效：' + checked.message);
    if (typeof config.data_dir !== 'string' || !config.data_dir.trim()) writeConfig({ data_dir: checked.path });
    return checked.path;
  }
  if (typeof config.data_dir === 'string' && config.data_dir.trim()) {
    const stored = path.resolve(config.data_dir.trim());
    const checked = validateDataDir(stored);
    if (checked.ok) return checked.path;
    dialog.showMessageBoxSync({
      type: 'warning',
      title: APP_NAME,
      message: '已记住的数据目录不可用',
      detail: checked.message + '\n将改用默认目录：' + defaultDataDir(),
      buttons: ['确定'],
    });
  }
  for (;;) {
    const fallback = defaultDataDir();
    const choice = dialog.showMessageBoxSync({
      type: 'question',
      title: APP_NAME + ' 首次启动',
      message: '请选择数据目录',
      detail:
        '项目、素材库、模型设置与数据库都会保存在数据目录中。\n' +
        '默认目录：' + fallback + '\n' +
        '选择后会记住，可在「设置 → 数据目录」中修改（重启生效）。',
      buttons: ['使用默认目录', '选择其他目录…', '退出'],
      defaultId: 0,
      cancelId: 2,
      noLink: true,
    });
    if (choice === 2) return null;
    let candidate = fallback;
    if (choice === 1) {
      const picked = dialog.showOpenDialogSync({
        title: '选择 StoryForge 数据目录',
        defaultPath: fallback,
        properties: ['openDirectory', 'createDirectory'],
      });
      if (!picked || !picked[0]) continue;
      candidate = picked[0];
    }
    const checked = validateDataDir(candidate);
    if (!checked.ok) {
      dialog.showMessageBoxSync({ type: 'error', title: APP_NAME, message: '数据目录无效', detail: checked.message, buttons: ['重新选择'] });
      continue;
    }
    writeConfig({ data_dir: checked.path });
    return checked.path;
  }
}

function canListen(port) {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.once('error', () => resolve(false));
    server.listen(port, '127.0.0.1', () => server.close(() => resolve(true)));
  });
}

async function pickPort() {
  if (await canListen(PREFERRED_PORT)) return PREFERRED_PORT;
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      const port = typeof address === 'object' && address ? address.port : 0;
      server.close(() => resolve(port));
    });
  });
}

function appendLauncherLog(line) {
  try {
    const logDir = path.join(dataDir, 'logs');
    fs.mkdirSync(logDir, { recursive: true });
    if (!backendLogStream) {
      backendLogStream = fs.createWriteStream(path.join(logDir, 'launcher.log'), { flags: 'a' });
    }
    backendLogStream.write('[' + new Date().toISOString() + '] ' + line + '\n');
  } catch (_error) {
    // Logging must never break startup.
  }
}

function backendEnvironment() {
  const root = resourcesRoot();
  const appHome = path.join(root, 'app');
  const python = path.join(root, 'runtime', 'python.exe');
  const fontPath = path.join(root, 'app', 'assets', 'fonts', 'NotoSansSC-Regular.otf');
  const env = {
    ...process.env,
    STORYFORGE_DATA_DIR: dataDir,
    STORYFORGE_APP_HOME: appHome,
    STORYFORGE_APP_CONFIG: appConfigPath,
    STORYFORGE_PORT: String(backendPort),
    STORYFORGE_API_TOKEN: apiToken,
    FFMPEG_BIN: path.join(root, 'bin', 'ffmpeg.exe'),
    FFPROBE_BIN: path.join(root, 'bin', 'ffprobe.exe'),
    RESVG_BIN: path.join(root, 'bin', 'resvg.exe'),
    ANALYSIS_PYTHON: python,
    ANALYSIS_ENGINE_ROOT: path.join(appHome, 'analysis_engine'),
    ANALYSIS_CONFIG: path.join(appHome, 'analysis_engine', 'config.json'),
    RENDER_VIDEO_ENCODER: process.env.STORYFORGE_RENDER_ENCODER || 'h264_mf',
    PYTHONUTF8: '1',
    PYTHONIOENCODING: 'utf-8',
  };
  if (fs.existsSync(fontPath)) env.EDITING_DEFAULT_FONT_PATH = fontPath;
  return { env, root, python };
}

function startBackend() {
  return new Promise(async (resolve, reject) => {
    try {
      backendPort = await pickPort();
    } catch (error) {
      reject(new Error('无法选择本机端口：' + error.message));
      return;
    }
    apiToken = crypto.randomBytes(32).toString('hex');
    const { env, root, python } = backendEnvironment();
    const entry = path.join(root, 'app', 'backend', 'desktop_entry.py');
    if (!fs.existsSync(python) || !fs.existsSync(entry)) {
      reject(new Error('程序文件不完整：缺少运行时或后端入口（' + root + '）'));
      return;
    }
    backendStderrTail = '';
    backendProcess = spawn(python, [entry], {
      cwd: path.join(root, 'app', 'backend'),
      env,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    backendProcess.stdout.on('data', (chunk) => appendLauncherLog('[backend:out] ' + chunk.toString().trimEnd()));
    backendProcess.stderr.on('data', (chunk) => {
      const text = chunk.toString();
      backendStderrTail = (backendStderrTail + text).slice(-8000);
      appendLauncherLog('[backend:err] ' + text.trimEnd());
    });
    backendProcess.once('exit', (code, signal) => {
      appendLauncherLog('backend exited code=' + code + ' signal=' + signal);
      if (!isQuitting && mainWindow) {
        appendLauncherLog('backend exited unexpectedly');
      }
    });
    let settled = false;
    const startedAt = Date.now();
    const poll = async () => {
      if (settled) return;
      if (!backendProcess || backendProcess.exitCode !== null) {
        settled = true;
        reject(new Error('后端进程提前退出（code=' + backendProcess.exitCode + '）\n' + backendStderrTail.slice(-2000)));
        return;
      }
      try {
        const response = await fetch('http://127.0.0.1:' + backendPort + '/api/health', {
          headers: { 'X-StoryForge-Token': apiToken },
        });
        if (response.ok) {
          const payload = await response.json();
          if (payload && payload.status === 'ok') {
            settled = true;
            resolve({ port: backendPort, health: payload });
            return;
          }
        }
      } catch (_error) {
        // Backend is still starting.
      }
      if (Date.now() - startedAt > HEALTH_TIMEOUT_MS) {
        settled = true;
        reject(new Error('等待后端就绪超时（' + HEALTH_TIMEOUT_MS + 'ms）\n' + backendStderrTail.slice(-2000)));
        return;
      }
      setTimeout(poll, 350);
    };
    poll();
  });
}

function isLocalUrl(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' && parsed.hostname === '127.0.0.1' && Number(parsed.port) === backendPort;
  } catch (_error) {
    return false;
  }
}

function installSecurity(ses) {
  ses.webRequest.onHeadersReceived((details, callback) => {
    if (isLocalUrl(details.url)) {
      const headers = { ...(details.responseHeaders || {}) };
      headers['Content-Security-Policy'] = [
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob: data:; connect-src 'self'; font-src 'self' data:; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-src 'none'",
      ];
      callback({ responseHeaders: headers });
    } else {
      callback({ responseHeaders: details.responseHeaders });
    }
  });
  ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
    const origin = (details && details.requestingUrl) || (webContents && webContents.getURL()) || '';
    callback(permission === 'media' && isLocalUrl(origin));
  });
  ses.setPermissionCheckHandler((_webContents, permission, requestingOrigin) => {
    return permission === 'media' && isLocalUrl(requestingOrigin || '');
  });
}

function createWindow() {
  const iconPath = path.join(__dirname, 'assets', 'icon.png');
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1100,
    minHeight: 700,
    show: false,
    title: APP_NAME,
    backgroundColor: '#1b1612',
    icon: fs.existsSync(iconPath) ? iconPath : undefined,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
      webviewTag: false,
      spellcheck: false,
    },
  });
  mainWindow.once('ready-to-show', () => {
    if (!smokeMode) mainWindow.show();
  });
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!isLocalUrl(url)) {
      event.preventDefault();
      if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    }
  });
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (isLocalUrl(url)) return { action: 'allow' };
    if (/^https?:\/\//i.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.on('close', (event) => {
    if (!isQuitting && !smokeMode) {
      event.preventDefault();
      mainWindow.hide();
    }
  });
  mainWindow.on('closed', () => {
    mainWindow = null;
  });
  mainWindow.loadURL('http://127.0.0.1:' + backendPort + '/?token=' + apiToken);
}

function setupTray() {
  const iconPath = path.join(__dirname, 'assets', 'icon.png');
  let image = nativeImage.createFromPath(iconPath);
  if (!image.isEmpty()) image = image.resize({ width: 16, height: 16 });
  tray = new Tray(image);
  tray.setToolTip(APP_NAME);
  const showWindow = () => {
    if (!mainWindow) createWindow();
    if (mainWindow) {
      mainWindow.show();
      mainWindow.focus();
    }
  };
  tray.setContextMenu(
    Menu.buildFromTemplate([
      { label: '显示主窗口', click: showWindow },
      { label: '重启后端', click: () => void restartBackend() },
      { type: 'separator' },
      { label: '退出', click: () => app.quit() },
    ]),
  );
  tray.on('click', showWindow);
}

async function stopBackend() {
  const proc = backendProcess;
  backendProcess = null;
  if (!proc || proc.exitCode !== null) return;
  appendLauncherLog('Requesting graceful backend shutdown');
  try {
    await Promise.race([
      fetch('http://127.0.0.1:' + backendPort + '/api/system/shutdown', {
        method: 'POST',
        headers: { 'X-StoryForge-Token': apiToken },
      }),
      new Promise((resolve) => setTimeout(resolve, 1500)),
    ]);
  } catch (_error) {
    // Fall through to taskkill below.
  }
  const exited = await new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), 5000);
    proc.once('exit', () => {
      clearTimeout(timer);
      resolve(true);
    });
  });
  if (!exited && proc.pid) {
    appendLauncherLog('Backend did not exit gracefully; terminating process tree pid=' + proc.pid);
    spawnSync('taskkill', ['/PID', String(proc.pid), '/T', '/F'], { windowsHide: true });
  }
  appendLauncherLog('Backend stopped');
}

async function restartBackend() {
  await stopBackend();
  try {
    await startBackend();
    if (mainWindow) {
      mainWindow.loadURL('http://127.0.0.1:' + backendPort + '/?token=' + apiToken);
    }
  } catch (error) {
    dialog.showErrorBox(APP_NAME + ' 后端重启失败', String(error && error.message ? error.message : error));
  }
}

async function writeSmokeReport(extra) {
  if (!smokeReportPath) return;
  try {
    const report = {
      pid: process.pid,
      backendPid: backendProcess ? backendProcess.pid : null,
      port: backendPort,
      dataDir,
      windowCreated: Boolean(mainWindow),
      ...extra,
    };
    fs.mkdirSync(path.dirname(smokeReportPath), { recursive: true });
    fs.writeFileSync(smokeReportPath, JSON.stringify(report, null, 2) + '\n', 'utf8');
  } catch (_error) {
    // ignore
  }
}

async function boot() {
  appConfigPath = resolveAppConfigPath();
  dataDir = chooseDataDirOnFirstRun();
  if (!dataDir) {
    app.exit(0);
    return;
  }
  fs.mkdirSync(path.join(dataDir, 'logs'), { recursive: true });
  appendLauncherLog('Boot dataDir=' + dataDir + ' resources=' + resourcesRoot());
  const started = await startBackend();
  installSecurity(session.defaultSession);
  createWindow();
  setupTray();
  if (smokeMode) {
    mainWindow.webContents.once('did-finish-load', async () => {
      let screenshotOk = false;
      try {
        mainWindow.showInactive();
        await new Promise((resolve) => setTimeout(resolve, 1200));
        const image = await mainWindow.webContents.capturePage();
        const shotPath = path.join(dataDir, 'logs', 'smoke-window.png');
        fs.writeFileSync(shotPath, image.toPNG());
        screenshotOk = true;
      } catch (_error) {
        screenshotOk = false;
      }
      let security = null;
      try {
        const base = 'http://127.0.0.1:' + backendPort;
        const noToken = await fetch(base + '/api/health');
        const noTokenDataDir = await fetch(base + '/api/system/data-dir');
        const withToken = await fetch(base + '/api/system/data-dir', { headers: { 'X-StoryForge-Token': apiToken } });
        const cookies = await session.defaultSession.cookies.get({ url: base });
        const tokenCookie = cookies.find((cookie) => cookie.name === 'storyforge_token');
        security = {
          healthWithoutTokenStatus: noToken.status,
          dataDirWithoutTokenStatus: noTokenDataDir.status,
          dataDirWithTokenStatus: withToken.status,
          tokenCookiePresent: Boolean(tokenCookie),
          tokenCookieHttpOnly: tokenCookie ? Boolean(tokenCookie.httpOnly) : false,
          tokenCookieSameSite: tokenCookie ? tokenCookie.sameSite : null,
        };
      } catch (error) {
        security = { error: String(error && error.message ? error.message : error) };
      }
      await writeSmokeReport({
        health: started.health,
        loaded: true,
        url: mainWindow.webContents.getURL(),
        title: mainWindow.webContents.getTitle(),
        screenshot: screenshotOk,
        security,
      });
      setTimeout(() => app.quit(), 400);
    });
  }
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.setAppUserModelId('com.storyforge.desktop');
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.show();
      mainWindow.focus();
    }
  });
  app.whenReady().then(async () => {
    ipcMain.handle('app:version', () => app.getVersion());
    ipcMain.handle('app:openExternal', (_event, url) => {
      if (typeof url === 'string' && /^https:\/\//i.test(url)) {
        return shell.openExternal(url).then(() => true).catch(() => false);
      }
      return false;
    });
    try {
      await boot();
    } catch (error) {
      const detail = String(error && error.message ? error.message : error);
      appendLauncherLog('Startup failed: ' + detail);
      if (smokeMode) await writeSmokeReport({ error: detail });
      dialog.showErrorBox(APP_NAME + ' 启动失败', detail);
      await stopBackend();
      app.exit(1);
    }
  });
  app.on('activate', () => {
    if (mainWindow) mainWindow.show();
  });
  app.on('before-quit', (event) => {
    if (isQuitting) return;
    isQuitting = true;
    event.preventDefault();
    stopBackend().finally(() => app.exit(0));
  });
}
