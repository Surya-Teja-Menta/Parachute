"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const p = require("../lib/python");

test("parses versions from both stdout and stderr styles", () => {
  assert.deepEqual(p.parseVersion("Python 3.12.4\n"), [3, 12, 4]);
  assert.deepEqual(p.parseVersion("Python 3.11.0rc1"), [3, 11, 0]);
  assert.equal(p.parseVersion(""), null);
  assert.equal(p.parseVersion("command not found"), null);
});

test("3.11 is the minimum", () => {
  assert.ok(p.atLeast([3, 11, 0]));
  assert.ok(p.atLeast([3, 13, 1]));
  assert.ok(p.atLeast([4, 0, 0]));
  assert.ok(!p.atLeast([3, 10, 9]));
  assert.ok(!p.atLeast([2, 7, 18]));
  assert.ok(!p.atLeast(null));
});

test("picks the first interpreter that is new enough, skipping old and missing ones", () => {
  const fake = { python3: "Python 3.9.2", python: "Python 3.12.1" };
  const run = (cmd) => fake[cmd] || "";
  const found = p.findPython(run, "linux");
  assert.equal(found.cmd, "python");
  assert.equal(found.version, "3.12.1");
});

test("returns null when nothing is new enough", () => {
  assert.equal(p.findPython(() => "Python 3.8.10", "linux"), null);
  assert.equal(p.findPython(() => "", "linux"), null);
});

test("Windows tries the py launcher first", () => {
  assert.deepEqual(p.candidates("win32")[0], ["py", "-3.13"]);
  assert.deepEqual(p.candidates("linux")[0], ["python3.13"]);
  const seen = [];
  p.findPython((cmd, args) => { seen.push([cmd, ...args].join(" ")); return cmd === "py" && args[0] === "-3.12" ? "Python 3.12.0" : ""; }, "win32");
  assert.deepEqual(seen, ["py -3.13", "py -3.12"]);
});

test("the private environment's interpreter path depends on the OS", () => {
  assert.match(p.venvPython("/x", "win32").replace(/\\/g, "/"), /\.venv\/Scripts\/python\.exe$/);
  assert.match(p.venvPython("/x", "linux").replace(/\\/g, "/"), /\.venv\/bin\/python$/);
  assert.equal(p.installedPython("/x", "linux", () => false), null);
  assert.ok(p.installedPython("/x", "linux", () => true));
});
