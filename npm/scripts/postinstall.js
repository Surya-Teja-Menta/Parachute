"use strict";
// Builds a private Python environment next to this package and installs Parachute into it, so
// `npm i -g parachute-agent` works without touching any Python you already have.
const { spawnSync } = require("node:child_process");
const path = require("node:path");
const { findPython, venvDir, venvPython } = require("../lib/python");

const root = path.join(__dirname, "..");
const SPEC = process.env.PARACHUTE_PIP_SPEC || "parachute-agent==0.3.0";
const FALLBACK = "git+https://github.com/Surya-Teja-Menta/Parachute.git";
const EXTRAS = process.env.PARACHUTE_EXTRAS; // e.g. "voice"

function soft(msg) {
  console.warn(`parachute: ${msg}\n  The command will use a system Python instead; re-run with \`npm rebuild parachute-agent\` after fixing this.`);
  process.exit(0); // never fail someone's npm install over this
}

if (process.env.PARACHUTE_SKIP_POSTINSTALL) process.exit(0);
const py = findPython();
if (!py) soft("no Python 3.11+ found.");

let r = spawnSync(py.cmd, [...py.args, "-m", "venv", venvDir(root)], { stdio: "inherit" });
if (r.status !== 0) soft("could not create a Python environment (on Debian/Ubuntu: sudo apt install python3-venv).");

const vp = venvPython(root);
const extra = EXTRAS ? `[${EXTRAS}]` : "";
// "parachute-agent==0.3.0" -> "parachute-agent[voice]==0.3.0"; a git URL becomes "parachute-agent[voice] @ git+..."
const target = (spec) => (spec.startsWith("git+") ? `parachute-agent${extra} @ ${spec}` : spec.replace(/^parachute-agent/, `parachute-agent${extra}`));
const attempt = (spec) => spawnSync(vp, ["-m", "pip", "install", "--disable-pip-version-check", "--quiet", target(spec)], { stdio: "inherit" });
r = attempt(SPEC);
if (r.status !== 0 && SPEC === "parachute-agent==0.3.0") {
  console.warn("parachute: not found on PyPI yet, installing from GitHub");
  r = attempt(FALLBACK);
}
if (r.status !== 0) soft("pip could not install Parachute.");
console.log("parachute: ready. Try `parachute doctor`.");
