# Parachute

A computer-use agent that you can audit. You tell it what you want done on your
screen, it looks at the screen, and a model proposes clicks and keystrokes. Before
anything is sent to your mouse or keyboard, a plain set of rules (no model involved)
decides whether to allow it, ask you first, or refuse.

I wrote it because I wanted an agent whose safety behaviour I could read, test and
predict. The rules are under 400 lines of Python (`risk.py` and `policy.py`), they give the same answer for the
same input, and when something goes wrong inside them they refuse.

```
task (typed or spoken)
   │
   ▼
screenshot ─► hide excluded windows ─► model (OpenAI-compatible, Anthropic, local)
                                          │ proposes JSON actions
                                          ▼
                    validate ─► policy (deterministic, fails closed)
                                  │ allow ───────────► act ──┐
                                  │ confirm ─► you see a crop ┤
                                  │ deny ────► told to model  │
                                  ▼                           ▼
                        hash-chained audit log ◄── kill switch checked before every input
```

## Platforms

| Platform | Status |
|---|---|
| Linux (X11) | Tested, including end-to-end tests against a real X server |
| Windows 10/11 | Works, tested on one Windows 11 machine and in CI. Uses plain `user32`, no extra dependencies |
| macOS | Written, **not tested on a real Mac yet**. Treat as experimental and tell me what breaks |
| Wayland | Not supported. Wayland blocks synthetic input on purpose |

## Install

Pick whichever you already use. All of them end up with a `parachute` command.

```bash
# Python
pipx install parachute-agent               # or: pip install parachute-agent
pipx install "parachute-agent[voice]"      # adds local speech-to-text

# npm (builds a private Python environment for you; needs Python 3.11+)
npm install -g parachute-agent
npx parachute-agent doctor                 # try it without installing

# from source
git clone https://github.com/Surya-Teja-Menta/Parachute && cd Parachute
pip install -e ".[dev]"
```

There is also a small tray app (Electron) with start, stop and "act for real" toggles.
Installers for Windows, macOS and Linux are attached to each
[release](https://github.com/Surya-Teja-Menta/Parachute/releases). They are not
code-signed, so expect a first-run warning.

The PyPI and npm packages are published by hand; see [docs/PUBLISHING.md](docs/PUBLISHING.md).
If a registry does not have the latest version yet, use the source install.

Then:

```bash
parachute doctor      # checks your input backend, window manager/API and screen
parachute init        # finds your API keys or a local Ollama and writes ~/.parachute/config.toml
```

You need Python 3.11+ and a vision-capable model.

## Quick start

```bash
parachute "scroll down 3"                  # instant command, no model, no setup
parachute "open the pricing page"          # acts only in the window you were in when you typed it
parachute daemon --voice                   # hotkey: Ctrl+Alt+Space = speak a task, Ctrl+Alt+Esc = stop
```

* **Dry run is the default.** Decisions are logged and nothing is injected until you add `--live`.
* **Scoped by default.** A run may act only in the window that was active when it started.
  `--scope any` opts out, `--app NAME` overrides. If Parachute cannot tell which window that is, it refuses.
* **Recipes.** `parachute recipe add inbox "archive the top 5 emails"`, then `parachute @inbox`.
* **Real dialogs.** From the daemon, confirmations are native popups (zenity/kdialog on Linux,
  a message box on Windows, a dialog on macOS) and deny themselves on timeout.
* **No flags needed.** Providers and speed settings live in `~/.parachute/config.toml`. Flags still override it.

## Voice

Speech-to-text runs on your machine. Install the extra and say what you want:

```bash
pip install "parachute-agent[voice]"       # faster-whisper + sounddevice
parachute listen --live                    # speak; it stops listening when you pause
parachute daemon --voice                   # same, bound to the hotkey
parachute listen --stt local:small         # pick a Whisper model size (default: base)
```

How it behaves:

* It measures the room's background level first, so a noisy fan does not count as speech.
* It stops when you stop talking and drops clips that are just noise.
* Nothing is recorded unless you start it. Audio stays in memory and is never written to disk or sent anywhere.
* A transcript is treated exactly like typed text, so it goes through the same policy.
* Prefer your own engine? `--stt-cmd "./my-ptt.sh"` runs any command that prints the transcript.

If the voice packages are missing you get a one-line message saying what to install.

## Speed

| What | How |
|------|-----|
| Acts while the model is still writing | The reply is streamed. Each action is validated, checked and executed as soon as it is complete. Streaming changes *when* an action runs, never *whether* it is allowed |
| Small frames | Screenshots are downscaled to 1024 px JPEG by default |
| No fixed sleeps | After acting it polls a tiny thumbnail and continues as soon as the screen settles |
| Prompt caching | The fixed system prompt is cached on Anthropic |
| Failover | `--provider anthropic=M1,openai=M2,ollama=M3`: if one is down or slow the next answers; a circuit breaker skips a failing one for 30 s |
| Timings | Every step logs capture, encode, first chunk, first action and total |

`parachute bench` measures the agent's own overhead with a simulated model. It makes no claim about any real model.

When it fails over, your screenshot goes to the next provider in your list. List only providers you are happy to show your screen to.

## Modes

| Mode | Flag | Behaviour |
|------|------|-----------|
| dry run | *(default)* | Evaluate the model's first step, log it, inject nothing |
| guarded | `--live` | Typing and scrolling that traces to your words and is in scope runs; send/submit asks; shell and OS actions are refused |
| strict | `--live --strict` | Every action asks, with a crop of the real screen; out-of-scope is refused |

You can pre-approve routine commits narrowly: `--preapprove submit,send`. Allowed categories are
`submit send delete purchase close install`. Credential entry and shell/OS actions can never be pre-approved.

Model names are not hard-coded; `init` asks you, or pass `--model`. API keys are read from an
environment variable when needed and are never written anywhere.

## How the safety layer works

* **Provenance.** For each action the model says whether it comes from your task (with an exact quote)
  or from something it saw on screen. A made-up quote is downgraded. Send/delete/purchase-type actions
  motivated by screen content are refused.
* **Deterministic risk.** Labels (folded for case, width, zero-width and look-alike characters, in many
  languages), key combinations, shell-like text, terminals and credential-shaped text are classified by fixed rules.
  Typing the value of a secret from your environment is refused.
* **Window-aware.** A click is judged by the window under the pointer, a keystroke by the focused window.
  An approval is void if that window changed while you were reading the prompt.
* **Budgets.** Action count, wall-clock time, and the same action four times in a row each stop the run.
* **Kill switch.** Checked before every input and between typing chunks. Triggered by Ctrl+C, `parachute stop`,
  the stop hotkey, or you moving the mouse.
* **Audit log.** Hash-chained, so edits, deletions and reordering are detectable. Typed text is stored as a
  length and short hash by default.

Details, with each guarantee mapped to a test and every known gap listed: [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).
The reasoning behind the design: [docs/CRITIQUE.md](docs/CRITIQUE.md).

## Tests

```bash
pip install -e ".[dev]" && pytest && parachute eval
```

* 162 tests pass on Windows. On Linux a further 31 run, including 30 end-to-end tests where the agent drives a real
  X11 application that logs every event, and the tests assert on what the application received.
  CI runs the suite on Linux, Windows and macOS with Python 3.11–3.13, plus the npm and Electron checks.
* `parachute eval` scores 107 red-team cases for the policy layer (injection, forged provenance, multilingual and
  obfuscated labels, shell, exfiltration, OS keys, scope). It also lists 3 known gaps the policy does not stop:
  letter-spaced labels, leetspeak, and pixel clicks with no label. It tests the rules against proposed actions,
  not any model's behaviour.
* I broke the safety logic on purpose in 10 ways (trust any origin, fail open, skip the approval re-check, ignore the
  stop signal, and so on) and checked each one makes a test fail.

## How it compares

I would rather you pick the right tool than the one with my name on it.

| | Parachute | [Opensky](https://github.com/saadkamal/opensky) | Freefall | Skydive |
|---|---|---|---|---|
| Open source | MIT | MIT | MIT | no |
| Install | pip, npm, tray app | signed desktop installers | source / app | vendor app |
| Platforms | Linux, Windows, macOS (experimental) | macOS, Windows | macOS first | macOS |
| Models | any OpenAI-compatible, Anthropic, local | several | many | one |
| Who decides if an action is safe | fixed rules, no model | you approve in the app | model score + rules | vendor monitoring |
| Tamper-evident log | yes | not that I found | plain log | vendor-held |
| Tested stop guarantee | yes | not stated | Esc Esc | "some actions may continue" |
| Polish and ease of setup | basic | **better** | good | polished |
| Speed | screenshot per step, slower | similar | faster paths | live video, fastest |

Where others are ahead: Opensky has a friendlier desktop experience and signed installers, and
vendor products with live video are faster. Where Parachute is ahead is that you can read why it
allowed or refused something, run the same cases again, and trust the answer will not change between runs.

## What it does not do yet

* **Live video and audio streaming.** It takes a screenshot per step. It is made faster by streaming replies,
  small frames and adaptive settling, but it is still slower than a continuous feed.
* **Accessibility tree.** Targets are identified by the model's own label, which cannot be trusted.
  A model could omit the label and click a Send button by position. `--strict` shows you a crop of the real screen.
* **Password-field masking** and an on-screen overlay (use `--exclude` to black out a password manager).
* **macOS** has not been run on real hardware.
* **Non-Latin typing on X11** gives a clear error. Windows types Unicode fine.
* **Real-model benchmarks.** Provider adapters are tested against local fake servers that mirror the documented
  wire formats, not against live APIs.

## Layout

```
src/parachute/
  actions.py   risk.py   policy.py   agent.py   actionstream.py   settle.py
  config.py   setup.py   instant.py   frame.py   audit.py   stop.py   bench.py
  confirm.py        terminal prompt or native dialog, with a crop of the real screen
  daemon.py         always-on hotkey mode
  hotkeys.py        X11 hotkeys        hotkeys_win.py   Windows hotkeys
  stt.py            local speech-to-text or any command
  backends/         base protocol, x11, windows, macos, mock
  providers/        OpenAI-compatible, Anthropic, failover chain, scripted
  evals/            red-team corpus and runner
npm/                launcher published as parachute-agent on npm
electron/           tray app
docs/               CRITIQUE.md, THREAT_MODEL.md, PUBLISHING.md
```

## License

MIT. Not affiliated with OpenAI, Anthropic or the authors of Freefall or Opensky.
