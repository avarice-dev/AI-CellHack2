"""Type-check ratchet: mypy over every python_library's sources, failing only if the error count rises above
the committed baseline.txt.  When the count falls, lower baseline.txt to the new number in the same commit.

Lenient: mypy's defaults (unannotated function bodies are not checked), missing third-party stubs ignored,
imported modules followed but not reported.  The groups are checked one at a time because they reuse bare
module names; cells and tools/search import sim modules (cells_ref, engine), so sim is on their search path.
The files are the target's declared inputs: the link tree's sources, resolved to the repository.

    buck2 test //tools/typecheck:typecheck
"""

import os
import unittest

from mypy import api

HERE = os.path.dirname(os.path.realpath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TREE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the test's link tree

GROUPS = {                      # group folder -> folders on its search path
    'sim': [],
    'cells': ['sim'],
    'tools/replay': [],
    'tools/search': ['sim'],
}
OPTIONS = ['--python-version', '3.12', '--ignore-missing-imports', '--follow-imports=silent',
           '--cache-dir=' + os.devnull, '--no-error-summary']


def group_files():
    """{group: sorted repository paths} of the Python sources in the link tree."""
    files = {g: set() for g in GROUPS}
    for dirpath, _, names in os.walk(TREE):
        for n in names:
            if n.endswith('.py'):
                real = os.path.realpath(os.path.join(dirpath, n))
                g = os.path.relpath(os.path.dirname(real), REPO)
                if g in files:
                    files[g].add(real)
    return {g: sorted(f) for g, f in files.items()}


class TypeCheckRatchet(unittest.TestCase):
    def test_errors_not_above_baseline(self):
        with open(os.path.join(HERE, 'baseline.txt')) as f:
            baseline = int(f.read())
        errors = []
        for group, files in group_files().items():
            self.assertTrue(files, 'no %s sources in the link tree' % group)
            os.environ['MYPYPATH'] = os.pathsep.join(os.path.join(REPO, p) for p in GROUPS[group])
            out, err, _ = api.run(OPTIONS + files)
            self.assertFalse(err.strip(), err)
            found = [line for line in out.splitlines() if ': error:' in line]
            print('%-13s %3d errors in %d files' % (group, len(found), len(files)))
            errors += found
        print('total %d errors, baseline %d' % (len(errors), baseline))
        if len(errors) < baseline:
            print('fewer errors than the baseline: lower tools/typecheck/baseline.txt to %d' % len(errors))
        self.assertLessEqual(len(errors), baseline,
                             'mypy errors rose from %d to %d:\n%s' % (baseline, len(errors), '\n'.join(errors)))


if __name__ == '__main__':
    unittest.main()
