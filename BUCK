# A list of available rules and their signatures can be found here: https://buck2.build/docs/prelude/globals/

# The Python pin (.python-version), as the toolchain's input: toolchains//:uv_python reads it (see
# toolchains/python.sh), so it is in every Python action's cache key.  Only this one line is, not all of
# pyproject.toml, whose other edits (dependencies, [tool.coverage], ...) would otherwise rerun every test.
export_file(
    name = "python_version",
    src = ".python-version",
    visibility = ["PUBLIC"],
)

# The two pins at the repository root of a test's link tree, for the test that they agree
# (//third-party/python:test_python_pin).
python_library(
    name = "python_pins",
    resources = [".python-version", "pyproject.toml"],
    visibility = ["//third-party/python/..."],
)

# uv.lock at the root of a test's link tree, for the test that third-party/python/BUCK matches it
# (//third-party/python:test_lock).
python_library(
    name = "uv_lock",
    resources = ["uv.lock"],
    visibility = ["//third-party/python/..."],
)
