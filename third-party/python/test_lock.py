"""third-party/python/BUCK is kept in step with uv.lock by hand (see its header).  Check that it is: every
package uv run installs (the project's dependencies and dev group, and theirs) has an http_file whose URL is
one of that package's wheels in uv.lock, with uv.lock's sha256, and a prebuilt_python_library whose deps are
the package's uv.lock dependencies; and BUCK holds no wheel uv.lock does not list.

BUCK is plain Python syntax, so it is run with stand-ins for load() and its rules, which record their arguments.  uv.lock
(a //:uv_lock resource) is at the root of the test's link tree, BUCK beside this file."""

import os
import tomllib
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TREE = os.path.dirname(os.path.dirname(HERE))   # the test's link tree


def norm(name):
    """uv.lock's package name as BUCK spells it (typing-extensions -> typing_extensions)."""
    return name.replace('-', '_')


def read_lock():
    """({name: uv.lock package}, the names uv run installs), names normalised."""
    with open(os.path.join(TREE, 'uv.lock'), 'rb') as f:
        packages = {norm(p['name']): p for p in tomllib.load(f)['package']}
    (project,) = [p for p in packages.values() if 'virtual' in p.get('source', {})]
    todo = [d['name'] for d in project.get('dependencies', [])]
    todo += [d['name'] for group in project.get('dev-dependencies', {}).values() for d in group]
    installed = set()
    while todo:
        name = norm(todo.pop())
        if name not in installed:
            installed.add(name)
            todo += [d['name'] for d in packages[name].get('dependencies', [])]
    return packages, installed


def read_buck():
    """({package: http_file kwargs}, {package: prebuilt_python_library kwargs}) from BUCK."""
    rules = {'http_file': {}, 'prebuilt_python_library': {}, 'python_test': {}}

    def rule(kind):
        def record(**kwargs):
            rules[kind][kwargs['name']] = kwargs
        return record

    with open(os.path.join(HERE, 'BUCK')) as f:
        source = f.read()
    stand_ins = {kind: rule(kind) for kind in rules}
    stand_ins['load'] = lambda *args: None          # load("//tools/coverage:defs.bzl", "python_test")
    exec(compile(source, 'third-party/python/BUCK', 'exec'), stand_ins)
    wheels = {name.removesuffix('.whl'): kw for name, kw in rules['http_file'].items()}
    return wheels, rules['prebuilt_python_library']


class LockTest(unittest.TestCase):
    def setUp(self):
        self.packages, self.installed = read_lock()
        self.wheels, self.libraries = read_buck()

    def test_every_installed_package_has_a_target(self):
        self.assertEqual(sorted(self.installed - self.wheels.keys()), [], 'in uv.lock, no http_file in BUCK')
        self.assertEqual(sorted(self.installed - self.libraries.keys()), [],
                         'in uv.lock, no prebuilt_python_library in BUCK')

    def test_no_wheel_outside_the_lock(self):
        self.assertEqual(sorted(self.wheels.keys() - self.installed), [], 'in BUCK, not installed by uv.lock')

    def test_wheel_url_and_sha256_match_the_lock(self):
        for name in sorted(self.wheels.keys() & self.installed):
            with self.subTest(package=name):
                rule = self.wheels[name]
                (url,) = rule['urls']
                locked = {w['url']: w['hash'] for w in self.packages[name].get('wheels', [])}
                self.assertIn(url, locked, 'URL is not one of uv.lock\'s wheels for %s %s'
                              % (name, self.packages[name]['version']))
                self.assertEqual('sha256:' + rule['sha256'], locked[url])
                self.assertEqual(rule['out'], url.rsplit('/', 1)[1])

    def test_library_deps_match_the_lock(self):
        for name in sorted(self.libraries.keys() & self.installed):
            with self.subTest(package=name):
                rule = self.libraries[name]
                self.assertEqual(rule['binary_src'], ':%s.whl' % name)
                deps = sorted(norm(d['name']) for d in self.packages[name].get('dependencies', []))
                self.assertEqual(sorted(d.removeprefix(':') for d in rule.get('deps', [])), deps)


if __name__ == '__main__':
    unittest.main()
