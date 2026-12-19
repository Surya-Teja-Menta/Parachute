# Contributing

## Before you open a pull request
Run the tests and make sure they pass:

`pytest -q && parachute eval`

Keep changes small and focused. If you notice something unrelated that looks wrong,
open a separate issue or pull request for it.

## Handling untrusted input
Treat everything that comes from outside as untrusted: model output, screen contents and anything read from the screen.

When a change touches parsing, files, auth, network calls or secrets:
- Add a test that reproduces the problem next to the fix.
- Never commit secrets, tokens or personal data, including in tests and logs.
