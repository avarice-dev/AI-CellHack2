"""Combine the coverage data of every test that ran with --collect-coverage into one report.

    rm -rf buck-out/coverage                                  # optional: start from no data
    buck2 test //tools/... //sim/... --exclude needs-data -- --test-arg=--collect-coverage
    uv run python tools/coverage/report.py

Each python_test writes its data to its own folder, buck-out/coverage/data/<package>/<target>/ (see defs.bzl);
a target's next coverage run replaces its folder's data, and the other folders are kept.  This script combines
every folder (the originals stay), prints one table per package of this repository's code (sim/, cells/,
tools/replay/, tools/search/: their top-level modules, so not the tests), and writes the HTML report to
buck-out/coverage/combined/html.  A module no test ran counts as 0%.  The stdlib, the wheels and Buck2's own
files are left out.
"""

import glob
import os
import sys

import coverage

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, 'buck-out', 'coverage', 'data')
OUT = os.path.join(ROOT, 'buck-out', 'coverage', 'combined')
PACKAGES = ['sim', 'cells', 'tools/replay', 'tools/search']


def modules(package):
    """The package's top-level .py files, as absolute paths."""
    return sorted(glob.glob(os.path.join(ROOT, package, '*.py')))


def main():
    files = sorted(glob.glob(os.path.join(DATA, '**', '.coverage.*'), recursive=True))
    if not files:
        print('no coverage data in %s: run buck2 test ... -- --test-arg=--collect-coverage first'
              % os.path.relpath(DATA, ROOT))
        return 1
    targets = sorted({os.path.relpath(os.path.dirname(f), DATA) for f in files})
    print('%d data file(s) from %d target(s):' % (len(files), len(targets)))
    for t in targets:
        print('  //%s:%s' % os.path.split(t))

    os.makedirs(OUT, exist_ok=True)
    cov = coverage.Coverage(data_file=os.path.join(OUT, '.coverage'), config_file=False)
    cov.erase()
    cov.combine(files, keep=True)
    cov.save()
    measured = set(cov.get_data().measured_files())

    print('\n%-14s %5s %5s %10s %7s %6s' % ('package', 'files', 'run', 'statements', 'missed', 'cover'))
    rows, all_files = [], []
    for package in PACKAGES:
        paths = modules(package)
        all_files += paths
        statements = missed = 0
        for path in paths:
            _, stmts, _, missing, _ = cov.analysis2(path)
            statements += len(stmts)
            missed += len(missing)
        rows.append((package, len(paths), len(measured.intersection(paths)), statements, missed))
    total = ('total', *(sum(r[i] for r in rows) for i in range(1, 5)))
    for name, n, run, statements, missed in rows + [total]:
        cover = 100.0 * (statements - missed) / statements if statements else 100.0
        print('%-14s %5d %5d %10d %7d %5.1f%%' % (name, n, run, statements, missed, cover))

    html = os.path.join(OUT, 'html')
    cov.html_report(morfs=all_files, directory=html)
    print('\nHTML: %s/index.html' % os.path.relpath(html, ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
