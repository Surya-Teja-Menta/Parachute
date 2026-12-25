#!/usr/bin/env node
"use strict";
const { spawn } = require("node:child_process");
const path = require("node:path");
const { installedPython, findPython } = require("../lib/python");

const root = path.join(__dirname, "..");
let cmd = installedPython(root);
let pre = [];
if (!cmd) {
  // postinstall did not finish (offline install, scripts disabled): fall back to a system install.
  const py = findPython();
  if (!py) {
    console.error("parachute: Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ and run:\n  npm rebuild parachute-agent");
    process.exit(1);
  }
  cmd = py.cmd;
  pre = [...py.args];
}
const child = spawn(cmd, [...pre, "-m", "parachute", ...process.argv.slice(2)], { stdio: "inherit", windowsHide: false });
child.on("exit", (code, signal) => process.exit(signal ? 1 : code ?? 1));
for (const sig of ["SIGINT", "SIGTERM"]) process.on(sig, () => child.kill(sig));
