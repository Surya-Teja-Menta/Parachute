"use strict";
// What the tray menu says and does, kept free of Electron so it can be tested with plain node.

function label(state) {
  if (state.error) return `Problem: ${state.error}`;
  return state.running ? (state.live ? "Listening for your hotkey (live)" : "Listening for your hotkey (dry run)") : "Stopped";
}

function template(state, actions) {
  return [
    { label: label(state), enabled: false },
    { type: "separator" },
    { label: state.running ? "Stop listening" : "Start listening (voice)", click: actions.toggle },
    { label: "Act for real (live mode)", type: "checkbox", checked: !!state.live, click: actions.toggleLive },
    { label: "Stop everything now", click: actions.panic },
    { type: "separator" },
    { label: "Open run logs", click: actions.openLogs },
    { label: "Check this computer (doctor)", click: actions.doctor },
    { type: "separator" },
    { label: "Quit", click: actions.quit },
  ];
}

// The arguments the tray hands to `parachute daemon`. Live mode is opt-in and remembered only for this run.
function daemonArgs(state) {
  const args = ["daemon", "--voice"];
  if (state.live) args.push("--live");
  return args;
}

module.exports = { label, template, daemonArgs };
