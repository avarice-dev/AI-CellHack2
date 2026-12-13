#!/bin/sh
# Buck2's Python interpreter: uv's bare Python at the version .python-version pins.  Never the project
# .venv, so a target sees only the third-party packages it declares.  toolchains/BUCK sets
# UV_PYTHON_VERSION_FILE to .python-version, which also puts the pin into every Python action's cache key.
exec "$(uv python find --system "$(cat "$UV_PYTHON_VERSION_FILE")")" "$@"
