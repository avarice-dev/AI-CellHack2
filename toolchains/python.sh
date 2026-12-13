#!/bin/sh
# Buck2's Python interpreter: uv's bare Python at the version pyproject.toml pins.  Never the project
# .venv, so a target sees only the third-party packages it declares.  toolchains/BUCK sets
# UV_PYTHON_PYPROJECT to pyproject.toml, which also puts the pin into every Python action's cache key.
exec "$(uv python find --system --project "$(dirname "$UV_PYTHON_PYPROJECT")")" "$@"
