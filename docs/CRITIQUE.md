# A critique of OpenAI Skydive and Freefall

This is the analysis that Parachute was built from. Sources and the limits of
what I could verify are stated explicitly; nothing here is presented as tested
unless it was.

**How this was researched (December 2026).** I read OpenAI's launch material as
relayed by CNBC, Axios and OpenAI's developer-community announcement, plus a
detailed secondary write-up by DataCamp that digests OpenAI's help article and
system card. I cloned the Freefall repository and read its code, `SECURITY.md`,
`README.md`, CI and tests. **I have not used Skydive** (it is a paid, Mac-only
product). Every Skydive statement below is the vendor's claim or a secondary
source's report of it, and is labelled that way. Every Freefall statement is
from its own code or docs.

## What they are

* **Skydive** — OpenAI's computer-use agent inside the ChatGPT desktop app for
  macOS (launched 14 Dec 2026). It watches the screen as live video, listens to
  speech as an audio stream, and clicks/types/points on an overlay. OpenAI
  reports it is 17x–26x faster than its earlier computer use on internal tests.
* **Freefall** — an MIT-licensed, model-agnostic reimplementation of the same
  *experience* (voice + screen agent) by Walid Boulanouar, started within hours
  of Skydive's launch. A Swift menu-bar app captures screen and mic and talks to
  a Python "brain" over a local WebSocket. It is not a copy of Skydive's
  internals; it is a behavioural clone built from public behaviour.

## Skydive: problems (vendor claims and secondary reports)

| # | Problem | Why it matters | Source |
|---|---------|----------------|--------|
| S1 | **Closed source, single model.** Runs only on GPT-6.1 Terra. | You cannot audit what it does, swap the model, or run it locally. | DataCamp, ayautomate |
| S2 | **Access gating and cost.** macOS only; ChatGPT Pro (outside EEA/UK/Switzerland) and Business Premium; roughly $100–$500/month with hour caps (5 h/week at the entry tier). Shares its allowance with Codex. | Excludes most users and all Windows/Linux users; a hard meter on a tool meant to be left running. | DataCamp |
| S3 | **Listening counts toward usage even when you are not speaking.** | You pay for silence; implies the mic stream is open continuously. | DataCamp |
| S4 | **Whole-screen scope.** "Anything on screen while it runs is in scope." | No per-app boundary: a hijacked agent can act, and the model can see, everything. | DataCamp |
| S5 | **Takeover is not a guarantee.** The announcement says moving the mouse takes control; the help article says it "can pause Skydive, but some actions may continue." Esc can clear a draft in Skydive's own text field; Skydive may retake the pointer after you stop. | A stop control that does not reliably stop is the single most important safety feature failing. | DataCamp (quoting OpenAI help) |
| S6 | **Safety evidence is vendor-only and incomplete.** 0% prohibited-action completion in OpenAI's own auto-review; but in human red-teaming 6 of 24 findings still reproduced harm after safeguard updates and 2 more partly did; OpenAI says results "do not establish robustness against all attacks." | No independent evaluation; known residual failures. | DataCamp (quoting the system card) |
| S7 | **Speed claim without an accuracy figure.** The ~2 minute OSWorld time is published with no accuracy number. | "Faster" is meaningless if it is wrong more often. | DataCamp |
| S8 | **Retention on flag.** OpenAI says it does not keep screen video/audio, but a transcript, screen summary and action record may be kept when a safety check flags something. | You cannot see or control what is retained about your screen. | DataCamp |
| S9 | **No developer API** mentioned. | Cannot be scripted, tested or embedded. | ayautomate |

## Freefall: problems (from the code and docs)

Freefall is a serious project: ~68,000 lines of Python and Swift in `src/` and
`app/` (my count), 224 test modules, CI with commit-pinned actions, CodeQL and
OpenSSF Scorecard, local-only timing logs, no telemetry, a kill switch (Esc
twice), per-app capture, and a loopback-only MCP server that requires a bearer
token. (Some third-party coverage says its MCP HTTP mode has no login; the code
requires `FREEFALL_MCP_TOKEN` of 32+ characters. That claim is wrong.) The
problems below are real despite that.

| # | Problem | Evidence | Why it matters |
|---|---------|----------|----------------|
| F1 | **The safety gate is partly probabilistic.** Step 3 of `safety/gate.py` asks an LLM "decider" for a risk score; the file's own docstring says the score "varies from call to call" for the same press, and that an offline heuristic answers if the decider is slow or fails. | `src/freefall/safety/gate.py` header | The same action can be allowed once and prompted the next time. On a timeout the fallback is a heuristic, not a refusal. |
| F2 | **"Everything else … runs without a prompt."** Holds, drags, pastes, ordinary clicks and typing are not gated. Pixel clicks carry no element identity, so the "risky label" floor cannot apply to them. | same docstring | An injected instruction only has to avoid the named risky words and use pixel clicks. |
| F3 | **No provenance.** Screen text is labelled "untrusted" in prompts, but the gate never asks *why* an action was chosen. I searched the code for taint/provenance tracking and found none. | `session.py`, `loop.py` prompt labels; no taint logic | Prompt injection is defended by asking the model to be careful, not by a mechanism. |
| F4 | **Confirmations can be switched off wholesale.** `confirmations: false` turns every confirm into allow (only quit/close still ask). | `gate.py` docstring, `config.py` | One config line (or one injected setting change) removes the main safeguard for sends, deletes and purchases. |
| F5 | **Password masking is best effort and partly unverified.** `SECURITY.md` says the Chromium path "has not yet been checked on a real Mac," other password fields are hidden "on a best-effort basis," and apps that do not report to Accessibility are not covered. | `SECURITY.md` | Credentials in the most common place (a browser) may reach a cloud model. |
| F6 | **Logs hold your typing in plaintext.** `runs/*.jsonl` "contains the prompts, typed text and model output." | `SECURITY.md` | A convenient file for malware or a backup tool to harvest; not tamper-evident, so it cannot serve as evidence of what the agent did. |
| F7 | **Complexity is a risk of its own.** A 2,356-line gate with dozens of regex lists, a 2,604-line brain loop, 44 exactly-pinned runtime dependencies, two languages. | file sizes | Hard to audit for a tool that injects input into your computer; each pinned dependency is supply-chain surface. |
| F8 | **Install trust.** The app is unsigned (manual "Open Anyway"), the recommended install is `curl … \| sh` (hash-checked), signed/notarised builds are "on the roadmap." | `README.md` | Teaches users to bypass the OS's own protections for a tool with input-injection rights. |
| F9 | **Unverified claims.** Live mode against the real OpenAI Realtime API is untested; latency figures come from one machine; background mode was tested end-to-end on one small app; Windows/Linux are "preview." | `README.md` | Performance and portability claims outrun the evidence (the README is candid about this). |
| F10 | **No safety evaluation.** The author states Freefall "has no comparable evaluation" to Skydive's system card. | ayautomate summary of the project's own page | You cannot tell how often the gate stops a real attack. |
| F11 | **Stop is "pause or stop" depending on mode** ("Moving the mouse or typing pauses or stops the agent in Drive and Dry-run modes"); there is no stated guarantee about what happens after a stop request. | `README.md` | Same class of problem as S5, though Freefall's Esc-Esc kill switch is a real strength. |

## Problems both share

1. **No deterministic, testable policy as the final authority.** Both lean on
   model judgement somewhere in the safety path.
2. **Whole-screen scope by default.** The agent can act in any window.
3. **No tamper-evident record** of what the agent did and why.
4. **No published, reproducible injection evaluation** that anyone can rerun.
5. **A stop control with no stated, tested guarantee.**

## What Parachute does about each

| Problem | Parachute's answer | Where it is tested |
|---------|--------------------|--------------------|
| S1/F7 closed or complex | under 5,000 lines of Python, 1 runtime dependency on every platform (Pillow) plus a small platform one, providers on the standard library only, any OpenAI-compatible or Anthropic endpoint, local models supported | `tests/test_providers.py` |
| S2/F8 access, install | pip, npm or a tray app; Linux, Windows and macOS (experimental); no subscription; a backend is one small interface | `src/parachute/backends/base.py` |
| S3 mic always counted | Speech is push-to-talk through an external command; nothing listens unless you invoke it | `tests/test_cli.py::test_listen_*` |
| S4/F2 whole-screen scope | `--app` scope; actions outside it need approval; `--exclude` blacks out windows (e.g. a password manager) in every frame, whole rectangle, regardless of stacking | e2e: mask, scope tests |
| **new** pointer actions judged by the wrong window | Pointer actions are judged by the window under the click, not the keyboard-focus window. This was a real bug found by Parachute's own e2e test while building it | `test_pointer_actions_are_judged_by_the_window_under_the_click_not_the_focus` |
| S5/F11 stop that does not stop | Stop is checked before every primitive; typing is chunked; after a stop request at most one chunk is typed; SIGINT, a stop file and "human moved the mouse" all trigger it | e2e: stop mid-typing, SIGINT within 2 s, stop file, takeover |
| F1 probabilistic gate | No model in the decision path. Same input, same verdict. Any internal error or timeout is a DENY and stops the run | `test_fail_closed_on_internal_error`; mutation test |
| F3 no provenance | Every action carries an origin; "user" must be backed by an exact quote that occurs in the user's task, else it is downgraded; commit-class actions that trace to screen content are refused outright | `forged-origin` and `injection` eval categories; e2e |
| F4 confirmations off | There is no off switch. You may pre-approve named categories (send, submit, delete, purchase, close, install) and only for in-scope, user-traceable actions. Credential entry and shell/OS actions can never be pre-approved | `test_credentials_can_never_be_preapproved` |
| F6 plaintext logs | Typed text is stored as length + short hash by default; secrets are redacted; logs are 0600 in a 0700 directory; hash-chained so edits, deletions and reordering are detected, and tail truncation is detected if you keep the head hash | `tests/test_audit.py` |
| S6/F10 no safety evaluation | A rerunnable red-team corpus for the policy layer (`parachute eval`): 107 scored cases across 10 categories plus 3 *documented unsolved* gaps. It measures the deterministic layer, not any model | `src/parachute/evals/` |
| Secret exfiltration | Typing the value of any secret-looking environment variable is refused outright | `exfil` eval category |
| TOCTOU | An approval is void if the window under the target changed while the human was reading the prompt; the prompt shows a crop of the real screen at the click point, not only the model's description | e2e: raised-window and focus-change tests |
| Cleartext risk | Screenshots are never sent over plain `http://` to a non-loopback host | `test_cleartext_http_to_remote_hosts_is_refused` |

## What Parachute does *not* do better (be honest)

* **It is slower.** Skydive's headline advantage is streaming live video and
  audio to a purpose-built model. Parachute sends one (downscaled) screenshot
  per step. It cuts round trips with batching (up to 5 actions per reply),
  model-free instant commands and frame downscaling, but it will not match a
  vendor's realtime stack.
* **Backends.** Linux/X11 and Windows are tested; macOS is written but untested on real hardware.
  Wayland is unsupported by design (compositors block synthetic input).
* **No accessibility tree.** Targets are identified by the model's label, which
  is untrusted. A hijacked model can omit the label and click Send's pixels
  while quoting the user truthfully; guarded mode lets that through. `--strict`
  puts a human in the loop with a crop of the real screen. This is documented,
  tested (`test_strict_mode_catches_the_unlabeled_pixel_click_known_gap`) and
  listed as an open gap in the eval.
* **No overlay, no companion cursor, no password-field masking** (use
  `--exclude` for password managers).
* **X11 has no client isolation.** Any other X client can synthesise input or
  read the screen, so a hostile local process can defeat the kill switch.
* **Latin-1 typing only** on X11 today.
* **Not benchmarked against real models.** Provider adapters are tested against
  local fake servers that mirror the documented wire formats, not live APIs.

## Sources

* OpenAI developer community announcement: https://community.openai.com/t/meet-skydive-use-your-computer-at-the-speed-of-thought/1431315
* CNBC, 14 Dec 2026: https://www.cnbc.com/2026/12/14/openai-rolls-out-skydive-lets-users-control-computer-by-talking-to-it.html
* Axios: https://www.axios.com/2026/12/14/openai-skydive-speech-computing
* DataCamp, "What Is OpenAI Skydive?": https://www.datacamp.com/blog/openai-skydive
* Freefall repository: https://github.com/walidboulanouar/freefall
* ayautomate, "OpenAI Skydive Alternative: Freefall": https://www.ayautomate.com/blog/openai-skydive-alternative
* BigGo Finance on Freefall's origin: https://finance.biggo.com/news/02daac63-9f31-4449-aeec-262ff6de9688


## v0.2: speed, availability and ease of use

The first release answered "is it safe?". The follow-up question was "is it
fast, always up and easy enough that people actually use it?". Each item below
is something a user would otherwise have to work around, and what changed.

| Friction | v0.1 | v0.2 |
|----------|------|------|
| Waiting for the whole model reply before acting | yes | actions run as they stream in; policy per action |
| Large lossless PNG frames, fixed sleep after each action | yes | 1024 px JPEG; adaptive settle that returns when the screen stops changing |
| One provider outage ends the run | yes | ordered failover chain with a circuit breaker |
| Many flags per run | yes | `init` writes a config; `parachute "task"`; recipes |
| Prompts only in a terminal | yes | zenity/kdialog dialog from the hotkey daemon |
| Stop needs you to bind a hotkey yourself | yes | daemon grabs ctrl+alt+Escape itself |
| Scope is opt-in (forgetting `--app` = unrestricted) | yes | scoped to the starting window by default; refuses if unknown |

What it does **not** claim: that it is as fast as Skydive's continuous
audio/video stream (it is not), or any real-model latency number (`bench` uses a
simulated model and says so).
