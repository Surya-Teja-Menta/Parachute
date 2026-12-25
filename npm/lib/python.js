"use strict";
// Finding a usable Python (3.11+) and the private environment Parachute lives in.
const { spawnSync } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const MIN = [3, 11];

function parseVersion(text) {
  const m = /Python (\d+)\.(\d+)\.(\d+)/.exec(String(text || ""));
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
}

function atLeast(v, min = MIN) {
  return !!v && (v[0] > min[0] || (v[0] === min[0] && v[1] >= min[1]));
}

// Candidate commands, most specific first. On Windows the `py` launcher can pick a version.
function candidates(platform = process.platform) {
  const list = [];
  if (platform === "win32") list.push(["py", "-3.13"], ["py", "-3.12"], ["py", "-3.11"], ["py", "-3"]);
  list.push(["python3.13"], ["python3.12"], ["python3.11"], ["python3"], ["python"]);
  return list;
}

function defaultRun(cmd, args) {
  const r = spawnSync(cmd, [...args, "--version"], { encoding: "utf8", windowsHide: true });
  return r.error || r.status !== 0 ? "" : `${r.stdout}${r.stderr}`;
}

// `run(cmd, args)` returns the --version text ("" when the command is missing). Injectable for tests.
function findPython(run = defaultRun, platform = process.platform) {
  for (const [cmd, ...args] of candidates(platform)) {
    const v = parseVersion(run(cmd, args));
    if (atLeast(v)) return { cmd, args, version: v.join(".") };
  }
  return null;
}

function venvDir(root = path.join(__dirname, "..")) {
  return path.join(root, ".venv");
}

function venvPython(root, platform = process.platform) {
  const dir = venvDir(root);
  return platform === "win32" ? path.join(dir, "Scripts", "python.exe") : path.join(dir, "bin", "python");
}

function installedPython(root, platform = process.platform, exists = fs.existsSync) {
  const p = venvPython(root, platform);
  return exists(p) ? p : null;
}

module.exports = { parseVersion, atLeast, candidates, findPython, venvDir, venvPython, installedPython, MIN };
