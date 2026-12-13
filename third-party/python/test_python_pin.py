"""The Python pin is written twice: .python-version (what Buck2's toolchain and uv run use) and
pyproject.toml's requires-python (what uv lock resolves for).  Check that they name the same version, and
that the toolchain's interpreter is that version.  Both files are //:python_pins resources, at the root of
the test's link tree."""

import os
import sys
import tomllib
import unittest

TREE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the test's link tree


def pinned_version():
    with open(os.path.join(TREE, '.python-version')) as f:
        return f.read().strip()


class PythonPinTest(unittest.TestCase):
    def test_pyproject_requires_the_same_version(self):
        with open(os.path.join(TREE, 'pyproject.toml'), 'rb') as f:
            requires = tomllib.load(f)['project']['requires-python']
        self.assertEqual(requires, '==' + pinned_version())

    def test_interpreter_is_the_pinned_version(self):
        self.assertEqual('%d.%d.%d' % sys.version_info[:3], pinned_version())


if __name__ == '__main__':
    unittest.main()
