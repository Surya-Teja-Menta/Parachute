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

> **Status: v0.1, Linux/X11 only.** macOS and Windows are not implemented, and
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
```

Requires Python 3.11+, an X11 session (not Wayland), and a vision-capable model.

## Use

```bash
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

# Stop a running agent from anywhere. Bind this to a global hotkey.
parachute stop

# Verify a log; pass the head hash the run printed to detect a truncated tail.
parachute audit verify ~/.parachute/runs/<file>.jsonl --head <hash>
```

Model names are never hard-coded (they go stale): `--model` is required. API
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

* **99 tests**, 26 of them end to end against a real X server (Xvfb): the agent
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
* **Live video/audio streaming** (Skydive's speed trick): it is screenshot-per-step.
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
  agent.py       the loop; TOCTOU re-check; batching
  stop.py        kill switch (signals, stop file, takeover probes)
  audit.py       hash-chained log + verifier
  confirm.py     TTY prompt with a crop of the real screen
  frame.py       masking, downscaling, crops
  backends/      base protocol, X11 (python-xlib/XTEST), mock
  providers/     OpenAI-compatible, Anthropic, scripted (stdlib only)
  evals/         red-team corpus + runner
  instant.py     model-free commands      stt.py  push-to-talk adapter
docs/CRITIQUE.md   the research and critique this is built on
docs/THREAT_MODEL.md
```

## License

MIT. Not affiliated with OpenAI, the Freefall author, or Anthropic.
