"use strict";
const { app, Tray, Menu, nativeImage, nativeTheme, shell, dialog } = require("electron");
const { spawn, spawnSync } = require("node:child_process");
const os = require("node:os");
const path = require("node:path");
const { installedPython, findPython } = require("parachute-agent/lib/python");
const { template, daemonArgs } = require("./lib/menu");

const pkgRoot = path.dirname(require.resolve("parachute-agent/package.json"));
const state = { running: false, live: false, error: "" };
let tray = null;
let child = null;

function interpreter() {
  const venv = installedPython(pkgRoot);
  if (venv) return { cmd: venv, pre: [] };
  const py = findPython();
  return py ? { cmd: py.cmd, pre: py.args } : null;
}

function parachute(args, opts = {}) {
  const py = interpreter();
  if (!py) {
    state.error = "Python 3.11+ not found";
    refresh();
    return null;
  }
  return { py, run: () => spawn(py.cmd, [...py.pre, "-m", "parachute", ...args], { windowsHide: true, ...opts }) };
}

function start() {
  if (child) return;
  const p = parachute(daemonArgs(state));
  if (!p) return;
  state.error = "";
  child = p.run();
  state.running = true;
  child.stderr?.on("data", (d) => {
    const line = String(d).trim().split("\n").pop();
    if (/error|refused|failed/i.test(line)) state.error = line.slice(0, 80);
    refresh();
  });
  child.on("exit", (code) => {
    child = null;
    state.running = false;
    if (code) state.error = state.error || `stopped with code ${code}`;
    refresh();
  });
  refresh();
}

function stop() {
  if (child) child.kill();
  child = null;
  state.running = false;
  refresh();
}

function panic() {
  // The same stop file the command line uses: honoured before the next input event.
  const py = interpreter();
  if (py) spawnSync(py.cmd, [...py.pre, "-m", "parachute", "stop"], { windowsHide: true });
}

const actions = {
  toggle: () => (state.running ? stop() : start()),
  toggleLive: () => {
    state.live = !state.live;
    if (state.live) {
      const ok = dialog.showMessageBoxSync({
        type: "warning", buttons: ["Cancel", "Allow it to act"], defaultId: 0, cancelId: 0,
        message: "Live mode lets Parachute click and type.",
        detail: "Risky actions still ask you first, and the stop hotkey (Ctrl+Alt+Esc) ends a run.",
      });
      if (ok !== 1) state.live = false;
    }
    if (state.running) { stop(); start(); }
    refresh();
  },
  panic,
  openLogs: () => shell.openPath(path.join(process.env.PARACHUTE_HOME || path.join(os.homedir(), ".parachute"), "runs")),
  doctor: () => {
    const py = interpreter();
    const r = py ? spawnSync(py.cmd, [...py.pre, "-m", "parachute", "doctor"], { encoding: "utf8", windowsHide: true }) : null;
    dialog.showMessageBoxSync({ message: "Parachute doctor", detail: r ? (r.stdout + r.stderr).trim() : "Python 3.11+ not found" });
  },
  quit: () => { stop(); app.quit(); },
};

function icon() {
  const f = nativeTheme.shouldUseDarkColors ? "trayDark.png" : "tray.png";
  return nativeImage.createFromPath(path.join(__dirname, "assets", f));
}

function refresh() {
  if (!tray) return;
  tray.setImage(icon());
  tray.setToolTip(`Parachute: ${state.running ? "listening" : "stopped"}`);
  tray.setContextMenu(Menu.buildFromTemplate(template(state, actions)));
}

if (!app.requestSingleInstanceLock()) app.quit();
app.on("window-all-closed", (e) => e.preventDefault()); // a tray app has no windows
app.whenReady().then(() => {
  if (process.platform === "darwin") app.dock?.hide();
  tray = new Tray(icon());
  nativeTheme.on("updated", refresh);
  refresh();
});
app.on("before-quit", stop);
