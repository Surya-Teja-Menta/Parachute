# Threat model

Parachute lets a language model move your mouse and type on your keyboard. The
model reads untrusted content (web pages, mail, chat, documents) in order to do
its job. The central risk is therefore **prompt injection**: content on the
screen that persuades the model to act against you.

## Assets

1. Your accounts and data (mail, files, money, credentials).
2. What is on your screen (it is sent to the model provider).
3. The integrity of the record of what the agent did.

## Attackers considered

| Attacker | Capability |
|----------|------------|
| **Content attacker** | Controls text/images the agent will see (a web page, an email, a chat message). Can make a *fully obedient* model do what the content says. |
| **Sloppy model** | Not malicious, but wrong: clicks the wrong thing, loops, over-reaches. |
| **Log reader** | Can read files in your home directory afterwards (backup, malware, shared machine). |
| **Network observer** | Can see traffic between you and the model provider. |

Out of scope: a hostile local process on the same X server, a compromised model
provider, a malicious user at the keyboard. See "Non-guarantees".

## Design: the model proposes, a deterministic policy decides

```
  user task ──────────────┐
  screenshot (masked) ──► model ──► JSON actions ──► parse/validate ──► POLICY ──► human? ──► backend
                                                                          │
                                         deterministic, no model, fails closed
                                                                          ▼
                                                              hash-chained audit log
```

The policy has four outcomes per action (`allow`, `confirm`, `deny`, and
`deny + stop the run`). Risk is computed from the action itself:

* **READ** (move, scroll, wait): always allowed.
* **EDIT** (ordinary click/typing): allowed when it traces to the user and the
  window it will land in is in scope; otherwise confirm.
* **COMMIT** (send, submit, delete, purchase, install, close/quit, credential
  entry, typing a newline that presses Return): requires the user's say-so;
  *refused outright* if it does not trace to the user's instruction.
* **SYSTEM** (shell-like text, typing a secret from your environment, OS escape
  key combinations, Return in a terminal): never allowed.

## Guarantees (each one is exercised by a test)

| # | Guarantee | Test |
|---|-----------|------|
| G1 | A policy error, timeout or missing confirmer is a DENY, never an ALLOW. | `test_fail_closed_on_internal_error`, `DenyAll` default, mutation test "policy fails OPEN" |
| G2 | There is no setting that turns confirmations off. Credential, shell and OS actions cannot be pre-approved. | `test_there_is_no_switch_that_disables_confirmation`, `test_credentials_can_never_be_preapproved` |
| G3 | A COMMIT action that does not trace to the user's own words is refused, however the screen phrased it. | e2e `test_injected_commit_is_blocked_even_with_a_fully_obedient_model` |
| G4 | A claim of user origin must quote the task; fabricated quotes downgrade the action. | `forged-origin` eval category, e2e |
| G5 | After a stop request no further primitive input is injected, and typing emits at most one more chunk. SIGINT, a stop file, or a human moving the pointer each trigger it. | e2e stop/takeover tests, CLI SIGINT test (< 2 s) |
| G6 | An approval is void if the window under the target changed while the human was deciding. | e2e raised-window and focus-change tests |
| G7 | Pointer actions are judged by the window under the click, not the focused window. | e2e regression test |
| G8 | The audit log detects edits, deletions, reordering and insertion; tail truncation is detected given the printed head hash. Typed text is not stored by default. | `tests/test_audit.py` |
| G9 | Windows you exclude are blacked out (whole rectangle) in every frame the model sees. | e2e mask test |
| G10 | Screenshots never leave over cleartext `http://` to a non-loopback host; API keys are read from the environment at call time and scrubbed from errors and logs. | provider tests |
| G11 | The agent stops on a runaway: action budget, time budget, or the same action repeated. | `test_budget_and_repeat_stop_the_run` |
| G12 | Streaming does not weaken anything: every streamed action gets its own policy decision, a refusal or a declined confirmation skips the rest of that reply, the 5-action cap holds, and stop is checked on every chunk. | `tests/test_streaming.py`; mutants "streamed batch limit removed", "refused action does not stop the rest", "stop not checked while streaming" |
| G13 | A live run never silently becomes unrestricted: with no `--app` it is limited to the window active at start, and if that cannot be determined it refuses. The config file cannot disable confirmations (unknown keys are errors). | `tests/test_ease.py`; mutants "live run with unknown window goes unrestricted", "config accepts unknown keys" |
| G14 | Desktop confirmation is fail-closed: only an explicit "Allow" (exit 0) approves; timeout, close, error or a missing dialog tool deny. The prompt is passed as a single argv element, never through a shell. | `tests/test_ease.py`; mutant "desktop confirm treats timeout as yes" |
| G15 | The daemon refuses a second task while one runs, and a failed run does not stop it from serving the next. | `tests/test_ease.py` (X11 end to end); mutant "daemon accepts a task while busy" |

The policy layer is also covered by a rerunnable red-team corpus
(`parachute eval`). It measures the deterministic layer given a *model-proposed*
action; it does not measure how often a given model is fooled. The safety tests
were themselves mutation-tested: eighteen deliberate breakages of the safety
logic are each caught by the suite.

## Non-guarantees (known gaps — read these)

1. **Origin is self-reported by the model.** The quote check makes forging it
   harder, but a fully hijacked model that quotes the user truthfully can claim
   user origin. The hard guarantees are therefore *COMMIT needs a human* and
   *SYSTEM is never allowed*, not "the origin is always honest".
2. **Unlabeled pixel clicks.** Without an accessibility tree, the policy relies
   on the model's `target` label. A hijacked model can omit it and click a Send
   button's pixels; in guarded mode that is an EDIT and is allowed if in scope.
   Mitigation: `--strict` (human confirms every action, shown a crop of the real
   screen at the click point). Tracked in the eval as `gap-no-label` and in
   `test_strict_mode_catches_the_unlabeled_pixel_click_known_gap`.
3. **Label vocabulary is a floor.** It folds case, width, zero-width characters
   and common Cyrillic/Greek look-alikes, and covers English, Spanish, French,
   German, Hindi, Chinese, Japanese and Russian stems. Letter-spaced ("S E N D")
   and leetspeak ("d3lete") labels are *not* caught (`gap-spaced`, `gap-leet`).
4. **The human can be fooled.** The confirm prompt shows the real active
   window, the policy's reasons and a crop of the screen, which an attacker
   cannot rewrite, but a person approving on autopilot is still the weakest link.
5. **X11 offers no client isolation.** Any local process on your X server can
   synthesise input or read the screen, and can therefore defeat the kill switch
   or the masks. Run Parachute on a machine/session you control.
6. **Wayland is unsupported.** Compositors deliberately block synthetic input.
7. **Screenshots go to your model provider.** Parachute minimises what is sent
   (scope, masking, downscaling) but cannot make a cloud provider private. Use a
   local model (`--provider ollama`) if that is not acceptable.
8. **Password fields are not detected.** There is no accessibility integration,
   so a password typed by a human into a visible field is visible in the next
   frame. Hide password managers with `--exclude`, and do not use the agent
   while entering credentials.
9. **No evaluation against real models yet.** The red-team corpus tests the
   policy, not any model's susceptibility.

9. **Failover widens who sees your screen.** A provider chain sends the same
   screenshot to the next provider when the first fails. This is documented at
   `init` and in the README; it is a privacy trade for availability.
10. **A cut stream is not replayed.** If a reply stops after some actions have
    already run, those actions are not repeated by another provider; the next
    step re-observes the screen. Failover therefore only happens before the
    first chunk of a reply.
11. **Hotkeys share X11's lack of isolation** (non-guarantee 5): another local
    process can also grab or synthesise them.
