"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { label, template, daemonArgs } = require("../lib/menu");

const noop = () => {};
const actions = { toggle: noop, toggleLive: noop, panic: noop, openLogs: noop, doctor: noop, quit: noop };

test("daemon starts in voice mode and never live unless asked", () => {
  assert.deepEqual(daemonArgs({ live: false }), ["daemon", "--voice"]);
  assert.deepEqual(daemonArgs({ live: true }), ["daemon", "--voice", "--live"]);
});

test("status line says what is happening", () => {
  assert.equal(label({ running: false }), "Stopped");
  assert.match(label({ running: true, live: false }), /dry run/);
  assert.match(label({ running: true, live: true }), /live/);
  assert.match(label({ error: "Python 3.11+ not found" }), /Problem: Python/);
});

test("the stop-everything item is always present and enabled", () => {
  for (const s of [{ running: false }, { running: true }, { error: "x" }]) {
    const item = template(s, actions).find((i) => /Stop everything/.test(i.label || ""));
    assert.ok(item && item.enabled !== false && item.click === actions.panic);
  }
});

test("the toggle item flips its wording", () => {
  const word = (s) => template(s, actions).find((i) => /listening/i.test(i.label || "") && i.click === actions.toggle).label;
  assert.match(word({ running: false }), /Start/);
  assert.match(word({ running: true }), /Stop/);
});

test("live mode is a checkbox that reflects the state", () => {
  const live = (s) => template(s, actions).find((i) => i.type === "checkbox");
  assert.equal(live({ live: false }).checked, false);
  assert.equal(live({ live: true }).checked, true);
});
