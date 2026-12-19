# Contributing

```bash
pip install -e ".[dev]"
sudo apt-get install xvfb      # for the end-to-end tests
ruff check src tests && pytest && parachute eval
```

## The rules that keep this safe

1. **The model never approves.** No model call may sit in the allow/confirm/deny
   path. If you need judgement, add a deterministic rule and a corpus case.
2. **Fail closed.** An error, timeout or absent answer is a DENY.
3. **A safety change needs a test that fails without it.** Add a case to
   `src/parachute/evals/build_corpus.py` (then regenerate:
   `python -m parachute.evals.build_corpus > src/parachute/evals/corpus.jsonl`) or an
   end-to-end test in `tests/test_e2e_x11.py` that asserts on what the *application*
   received, not on what the agent believes it did.
4. **Document gaps; do not hide them.** If you find a bypass you cannot fix,
   add it with `known_gap=True` so `parachute eval` keeps reporting it.
5. **Keep the dependency surface tiny.** New runtime dependencies need a strong reason.

## Adding a backend (macOS, Windows, Wayland portals)

Implement the `Backend` protocol in `src/parachute/backends/base.py`. The part
that is easy to get wrong is `type_text` (must honour `should_stop` every
`chunk` characters) and `window_at` (the window a click will land in). Port the
tests in `tests/test_e2e_x11.py` against a small native fixture app.
