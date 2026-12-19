# Parachute

**A safety-first, model-agnostic voice-and-screen computer-use agent.**
Built as a deliberate response to OpenAI's Skydive and its open-source clone
Freefall: same idea (tell a computer what you want, watch it happen), different
priorities (you can prove what it will and will not do).

```
you ──► task (typed, or spoken via your own speech command)
         │
         ▼
   screenshot ──► mask excluded windows ──► model (any OpenAI-compatible endpoint, Anthropic, local)
                                              │ proposes JSON actions
                                              ▼
                       validate ──► POLICY (deterministic, no model, fails closed)
                                       │ allow ─────────────► act ──┐
                                       │ confirm ─► you see a crop ─┤
                                       │ deny ────► told to model   │
                                       ▼                            ▼
                              hash-chained audit log ◄──────── kill switch checked before every primitive
```

> **Status: v0.2, Linux/X11 only.** macOS and Windows are not implemented, and
> that matters if you wanted a Skydive replacement today. Read
> [What it does not do](#what-it-does-not-do-yet) before you try it, and
> [docs/CRITIQUE.md](docs/CRITIQUE.md) for the reasoning behind every design choice.

## Why another one?

Skydive is closed, single-model, Mac-only, $100+/month, and its own help text
says that after you take over "some actions may continue." Freefall is open and
impressive but its safety gate leans on an LLM risk score that its own source
says "varies from call to call," can be switched off with one setting, and has no
published evaluation. Parachute keeps the useful ideas and replaces the weak ones:

| | Skydive | Freefall | **Parachute** |
|---|---|---|---|
| Open source | no | MIT | **MIT** |
| Models | one (GPT-6.1 Terra) | many | **any OpenAI-compatible endpoint, Anthropic, local (Ollama, LM Studio, vLLM)** |
| Platforms | macOS | macOS (+ preview Win/Linux) | Linux/X11 (tested); one small interface to add more |
| Safety decision | vendor monitors | LLM score + regex, heuristic fallback | **deterministic policy, fails closed** |
| Turn confirmations off | n/a | yes (one setting) | **no such switch** |
| Prompt-injection defence | model alignment | "untrusted" prompt label | **provenance: commits must trace to your words** |
| Scope | whole screen | whole screen / one app | **`--app` scope + window masking** |
| Stop guarantee | "some actions may continue" | Esc Esc, pause on input | **tested: stops before the next input; typing ≤ 1 chunk; SIGINT/stop file/human takeover** |
| Audit | kept by vendor when flagged | plaintext local JSONL | **hash-chained, typed text not stored by default** |
| Published safety evaluation | vendor system card | none | **rerunnable red-team corpus, with unsolved gaps listed** |
| Mic | counts when idle | push-to-talk + live | **push-to-talk through your own command** |
| Code size / deps | n/a | ~68k lines, 44 pinned deps | **~2.5k lines, 1 dependency (Pillow) + python-xlib for X11** |
| Speed | 10x+ via live video | fast paths + realtime preview | **slower: screenshot per step, batching + instant commands** |

## Install

Not on PyPI yet.

```bash
git clone https://github.com/Surya-Teja-Menta/parachute && cd parachute
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[x11]"
parachute doctor        # checks X11 + XTEST + a window manager
parachute init          # finds your API keys / local Ollama and writes ~/.parachute/config.toml
```

Requires Python 3.11+, an X11 session (not Wayland), and a vision-capable model.

## Quick start (three commands)

```bash
parachute init                              # once: detects providers, asks for a model name
parachute "scroll down 3"                   # instant, no model, no setup
parachute "open the pricing page"           # acts only in the window you were in when you typed it
parachute daemon                            # always-on: ctrl+alt+space = new task, ctrl+alt+Escape = stop
```

What `init` and the defaults do for you, so you do not have to:

* **No flags.** Provider chain, speed settings and defaults live in `~/.parachute/config.toml`; flags still override.
* **Scoped by default.** A run may only act in the window that was active when it started (`--scope any` opts out; `--app` overrides). If Parachute cannot tell which window that is, it refuses rather than running unrestricted.
* **Recipes.** `parachute recipe add inbox "archive the top 5 emails"`, then `parachute @inbox`.
* **Real dialogs.** From the daemon, confirmations appear as a zenity/kdialog popup (auto-deny on timeout), not a terminal prompt you cannot see.

## Speed and availability

| What | How | Evidence |
|------|-----|----------|
| **Acts while the model is still writing** | The reply is streamed (SSE). Each action is validated, policy-checked and executed the moment its closing brace arrives. The policy sees every action individually, so streaming changes *when*, never *whether*. | `tests/test_streaming.py`; `parachute bench` |
| **Small frames** | Screenshots are downscaled to 1024 px and sent as JPEG q80 by default (`--frame-format png` for lossless). | e2e mask test, bench |
| **No fixed sleeps** | After acting, it polls a tiny thumbnail and continues the moment the screen stops changing (max `--settle` seconds), reusing that capture as the next frame. | `tests/test_streaming.py` settle tests |
| **Prompt caching** | The unchanging system prompt is marked cacheable on Anthropic. | wire-format test |
| **Failover** | `--provider anthropic=M1,openai=M2,ollama=M3`: if one is down, slow or rate-limited the next answers. A circuit breaker skips a failing provider for 30 s so you do not wait on it every step; the chain is never fully unavailable (if every breaker is open, the oldest is retried). | `tests/test_failover.py` |
| **Self-healing loops** | `listen` and `daemon` survive STT, provider and dialog failures with backoff; a stalled stream times out instead of hanging. | `tests/test_ease.py` |
| **Per-step timings** | Every step logs capture, encode, time to first chunk, time to first action and total (`step_timing` in the audit log). | audit log |

`parachute bench` measures Parachute's own overhead with a **simulated** model
(it makes no claim about any real model's speed). With the defaults (800 ms to
first token, 400 ms to write each of 4 actions, 250 ms to perform each) it
shows the first action starting about 1.2 s sooner and the whole step finishing
about 0.75 s sooner when streaming; for a one-action reply there is nothing to
overlap and the two are equal.

**Failover privacy:** when it fails over, your screenshot is sent to the next
provider in your list. Only list providers you are willing to show your screen to.

## Use

```bash
# Full control (everything below can also live in config.toml):
# 1. Dry run is the default: decisions are logged, nothing is injected.
parachute run "open the Downloads page in Firefox" \
  --provider anthropic --model <your-vision-model> --app firefox

# 2. Act for real, confined to one application.
parachute run "scroll to the pricing table and read me the first row" \
  --live --provider openai --model <your-vision-model> --app firefox

# 3. A local model, nothing leaves your machine.
parachute run "..." --live --provider ollama --model <your-local-vision-model> --app gedit

# Model-free instant commands (no screenshot, no model, same policy):
parachute run "scroll down 10" --live
parachute run "press ctrl+l" --live

# Stop a running agent from anywhere (the daemon binds this to ctrl+alt+Escape for you).
parachute stop

# Verify a log; pass the head hash the run printed to detect a truncated tail.
parachute audit verify ~/.parachute/runs/<file>.jsonl --head <hash>
```

Model names are never hard-coded (they go stale): `init` asks you, or `--model` is required. API
keys are read from an environment variable at call time (`--key-env NAME`,
defaults `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) and are never written anywhere.

### Voice

Parachute does not bundle a speech model. Give it any command that records
while you hold a key and prints the transcript, and it becomes push-to-talk. The
transcript goes through exactly the same policy as typed text:

```bash
parachute listen --stt-cmd "./my-whisper-ptt.sh" --live --provider openai --model <m> --app firefox
```

### Modes

| Mode | Flag | Behaviour |
|------|------|-----------|
| dry-run | *(default)* | Evaluate the model's first step through the policy, log it, inject nothing |
| guarded | `--live` | EDIT that traces to you and is in scope runs; COMMIT asks; SYSTEM is refused |
| strict | `--live --strict` | Every action asks (with a crop of the real screen); out-of-scope is refused |

Pre-approve routine commits **narrowly**: `--preapprove submit,send`. Allowed
categories: `submit send delete purchase close install`. Credential entry and
shell/OS actions can never be pre-approved, and pre-approval only ever applies
to in-scope actions that trace to your own words.

## How the safety layer works

* **Provenance.** The model must say whether each action comes from your task
  (`why: user`, with an exact quote) or from something it read on the screen. A
  claim of user origin without a real quote is downgraded. Commit-class actions
  motivated by screen content are refused outright.
* **Deterministic risk.** Labels (folded for case, width, zero-width and
  look-alike characters; English, Spanish, French, German, Hindi, Chinese,
  Japanese, Russian and more), key combinations, newline-as-Return, shell-like
  text, terminals, and credential-shaped text are classified by fixed rules.
  Typing the value of a secret in your environment is refused.
* **Window-aware.** A click is judged by the window *under the pointer*, a
  keystroke by the focused window. An approval is void if that window changed
  while you were reading the prompt.
* **Budgets.** Action count, wall-clock time and "the same action four times"
  each stop the run.
* **Kill switch.** Checked before every primitive input and between typing
  chunks. Triggered by SIGINT/SIGTERM, `parachute stop`, or you moving the mouse.

Full model, with every guarantee mapped to a test and every known gap listed:
[docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

## Evidence

Everything below is reproducible: `pip install -e ".[dev]" && pytest && parachute eval`.

* **155 tests**, 30 of them end to end against a real X server (Xvfb): the agent
  drives a real X11 application that logs every event it receives, and the tests
  assert on *what the application received*.
* **Policy red-team corpus:** `parachute eval` scores 107 cases across 10
  categories (benign controls, injection, forged provenance, multilingual and
  obfuscated labels, shell, exfiltration, OS keys, scope). It also reports 3
  **known gaps** the policy does not stop (letter-spaced labels, leetspeak,
  unlabeled pixel clicks). It tests the policy against model-*proposed* actions,
  not any model's susceptibility.
* **Mutation-tested:** 10 deliberate breakages of the safety logic (trust any
  origin, allow SYSTEM, fail open, skip the approval re-check, ignore the stop
  signal, judge pointer actions by focus, ...) are each caught by the suite. The
  first run found two weak tests, which were strengthened.
* A real bug the e2e tests found while building this: scope was judged by the
  *focused* window while a click lands on the window *under the pointer*. Fixed,
  with a regression test.

## What it does not do (yet)

* **macOS and Windows** (needs a backend: [`backends/base.py`](src/parachute/backends/base.py) is ~40 lines).
* **Live video/audio streaming** (Skydive's speed trick): it is screenshot-per-step, made faster by streaming replies, small JPEG frames and adaptive settling (see above) but still slower than a continuous feed.
* **Accessibility tree**, so targets are identified by the model's untrusted
  label; **password-field masking**; an **on-screen overlay**.
* **Non-Latin typing** on X11 (clean error today).
* **Real-model benchmarks.** Provider adapters are tested against local fake
  servers that mirror the documented wire formats, not against live APIs.
* **Wayland**, by design of Wayland.

## Layout

```
src/parachute/
  actions.py     strict schema + validation of model output
  risk.py        deterministic classification (READ/EDIT/COMMIT/SYSTEM)
  policy.py      allow/confirm/deny, provenance, scope, budgets, fail-closed
  agent.py       the streaming loop; TOCTOU re-check; per-step timings
  actionstream.py  finds complete actions in a reply as it streams
  settle.py      wait for the screen to stop changing
  config.py setup.py  config.toml and `init`
  daemon.py hotkeys.py  always-on hotkey mode (XGrabKey)
  bench.py       simulated-model latency bench
  stop.py        kill switch (signals, stop file, takeover probes)
  audit.py       hash-chained log + verifier
  confirm.py     TTY prompt (with a crop of the real screen) or zenity/kdialog dialog
  frame.py       masking, downscaling, crops
  backends/      base protocol, X11 (python-xlib/XTEST), mock
  providers/     OpenAI-compatible, Anthropic (both streaming), failover chain, scripted (stdlib only)
  evals/         red-team corpus + runner
  instant.py     model-free commands      stt.py  push-to-talk adapter
docs/CRITIQUE.md   the research and critique this is built on
docs/THREAT_MODEL.md
```

## License

MIT. Not affiliated with OpenAI, the Freefall author, or Anthropic.
