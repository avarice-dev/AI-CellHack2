"""python_test for this repository: every Python test can collect coverage, into its own data folder.

    load("//tools/coverage:defs.bzl", "python_test")

The test runner's --collect-coverage (buck2 test ... -- --test-arg=--collect-coverage) erases every data file
beside its own when it starts (pyproject.toml sets parallel = true), so tests sharing one folder delete each
other's data.  COVERAGE_FILE gives each target its own folder under buck-out/coverage/data, and
tools/coverage/report.py combines them into one report.
"""

COVERAGE = "//third-party/python:coverage"

def python_test(name, deps = [], env = {}, **kwargs):
    data = "buck-out/coverage/data/{}/{}/.coverage".format(native.package_name(), name)
    native.python_test(
        name = name,
        deps = deps + [COVERAGE],
        env = dict(env, COVERAGE_FILE = data),
        **kwargs
    )
