# Security

Parachute can see your screen and, with `--live`, control your mouse and
keyboard. Treat it like any tool with those powers.

* Read [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) first: it lists what is
  guaranteed (and tested) and, just as importantly, what is **not**.
* Default is a dry run. Nothing is injected without `--live`.

## Reporting a vulnerability

Please use GitHub's **private vulnerability reporting** on this repository
(Security tab -> "Report a vulnerability"). Do not open a public issue for a
vulnerability. A bypass of the policy (an action that should be denied or
confirmed but is allowed) counts as a vulnerability; a corpus case that
demonstrates it is the ideal report. Add it to `src/parachute/evals/build_corpus.py`
with `known_gap=True` in your PR once it is fixed or accepted.

## What is stored on your machine

* `~/.parachute/runs/*.jsonl` (mode 0600, directory 0700): the hash-chained audit
  log. Typed text is stored as length + a short hash unless you pass
  `--log-text redacted`. Screenshots are never stored unless you pass
  `--keep-frames`.
* No telemetry of any kind. The only network traffic is to the model provider you
  configure.
