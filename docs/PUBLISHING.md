# Publishing

Publishing needs accounts only the maintainer has, so it is a manual step.
Everything else (build, tests, installers) is automated.

## 1. Python package (PyPI)

```bash
pip install build twine
python -m build
twine check dist/*
twine upload dist/*          # needs a PyPI token
```

After that, `pip install parachute-agent` and `pipx install parachute-agent` work.
Optional extras: `parachute-agent[voice]`, `parachute-agent[x11]`.

## 2. npm package

The npm package is a thin launcher. On install it builds a private Python
environment inside the package and installs the same Python release into it,
so the Python version on npm must match the one on PyPI. Publish PyPI first.

```bash
cd npm
npm test
npm publish --access public   # needs an npm login
```

Then `npm install -g parachute-agent` gives you a `parachute` command, and
`npx parachute-agent doctor` runs without installing.

## 3. Desktop installers (Electron tray app)

Push a tag and the release workflow builds Windows (`.exe`), macOS (`.dmg`),
and Linux (`.AppImage`, `.deb`) installers and attaches them to a GitHub release:

```bash
git tag v0.3.0 && git push origin v0.3.0
```

The installers are not code-signed. Windows will show a SmartScreen warning
and macOS will ask you to open the app from the context menu the first time.
Signing needs a paid certificate; add it to `electron/package.json` when you have one.

## Version bump checklist

Keep these in step: `pyproject.toml`, `src/parachute/__init__.py`, `npm/package.json`
(including the pinned pip spec in `npm/scripts/postinstall.js`), `electron/package.json`.
