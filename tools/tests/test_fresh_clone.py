"""Fresh-clone behaviour of the data tools: a clone has no replays (they are not in the repository), so each replay
tool must stop with a one-line "run a pull first" message, never a traceback or an empty output file.  Also the
--pull / --cell / --matches arguments of the tab scripts, and LF line endings in the files the tools write.

More tests of tools/replay/ are in test_replay_tools.py.
Integration: most tests run the real scripts in this process (test_replay_tools.run_script, so coverage sees them)
on a temporary data folder.  FreshCopy keeps the end-to-end check: it copies tools/replay/ into a temporary tree with
the repository layout (the scripts find the data folder from their own location) and runs two scripts as a
subprocess with `python -I`.  Only the data is made up.
Run from the repo root:  python -m unittest discover -s tools/tests
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_replay_tools import run_script  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Tree(unittest.TestCase):
    """A temporary root for data/<pull>/; run_tool runs tools/replay/<script>.py on it in this process."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='chfc-')
        self.addCleanup(shutil.rmtree, self.root, True)

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def run_tool(self, rel, *args):
        return run_script(os.path.splitext(os.path.basename(rel))[0], args, self.root)

    def assertPullFirst(self, res, *want):
        self.assertNotEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertNotIn('Traceback', res.stderr)
        self.assertIn('run a pull first', res.stderr)
        for w in want:
            self.assertIn(w, res.stderr)
        self.assertEqual(len(res.stderr.strip().splitlines()), 1, res.stderr)


class NoReplays(Tree):
    def test_valtab_missing_replays(self):
        res = self.run_tool('tools/replay/valtab.py', '--pull', 'pull9')
        self.assertPullFirst(res, 'no replays in data/pull9/replays')
        self.assertFalse(os.path.exists(self.path('data', 'pull9', 'validation-table.md')))

    def test_mine_named_replay_missing(self):
        os.makedirs(self.path('data', 'pull9', 'replays'))
        res = self.run_tool('tools/replay/mine.py', '--pull', 'pull9', '123')
        self.assertPullFirst(res, 'data/pull9/replays/123.chr2.gz')

    def test_actions_replay_missing(self):
        res = self.run_tool('tools/replay/actions.py', '--pull', 'pull9', '123')
        self.assertPullFirst(res, 'data/pull9/replays/123.chr2.gz')

    def test_birth_order_replay_missing(self):
        res = self.run_tool('tools/replay/birth_order.py', '--pull', 'pull9', '0', '123')
        self.assertPullFirst(res, 'data/pull9/replays/123.chr2.gz')

    def test_tab_arguments(self):
        p = self.path('lists', 'mine.json')
        os.makedirs(os.path.dirname(p))
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(fake_matches('Foo'), f)
        res = self.run_tool('tools/replay/tab.py', '--pull', 'pull9', '--cell', 'Foo', '--matches', p)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('Games 4 (ids 200-203); won 2', res.stdout)
        self.assertNotIn(b'\r\n', open(self.path('data', 'pull9', 'names.json'), 'rb').read())


def fake_matches(cell='Foo', n=4):
    """A match list in the site's schema (see architecture/data-pulls.md, "Doing your own pull")."""
    ms = []
    for i in range(n):
        names = [cell, 'Alpha', 'Beta', 'Gamma']
        places = ['1', '2', '3', '4'] if i % 2 == 0 else ['2', '1', '3', '4']
        cols = [dict(name=nm, player='p', place=pl, pop=str(4095 if pl == '1' else 0), peak='100', energy='0',
                     faults='0', insns='20 (30)', rating='%d → %d' % (1000 + i, 1001 + i))
                for nm, pl in zip(names, places)]
        ms.append(dict(id=200 + i, cells=names, winner=names[places.index('1')], colonies=cols))
    return dict(utc='2026-01-01T00:00:00Z', source='test', note='test', matches=ms)


class TabArgs(Tree):
    def write_matches(self, rel, data):
        p = self.path(*rel.split('/'))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        return p

    def check_args(self, script, *extra):
        mf = self.write_matches('lists/mine.json', fake_matches('Foo'))
        res = self.run_tool(script, '--pull', 'pull9', '--cell', 'Foo', '--matches', mf, *extra)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('Games 4 (ids 200-203); won 2', res.stdout)
        self.assertIn('| Opponent | Foo wins / games |', res.stdout)
        raw = open(self.path('data', 'pull9', 'names.json'), 'rb').read()
        self.assertNotIn(b'\r\n', raw)                       # LF on every platform
        self.assertEqual(json.loads(raw)['200'], ['Foo', 'Alpha', 'Beta', 'Gamma'])
        return res

    def test_tab_arguments(self):
        self.check_args('tools/replay/tab.py')

    def test_tab_rival_argument(self):
        res = self.check_args('tools/replay/tab.py', '--rival', 'Alpha')
        self.assertIn('Foo vs Alpha in the same game: 4 games', res.stdout)

    def check_mixed(self, script, *extra):
        """A pull of several cells (pull 5): games without --cell are left out of the tables but kept in
        names.json, so mine.py and valtab.py can name every replay of the pull."""
        data = fake_matches('Foo')
        other = fake_matches('Delta', 1)['matches'][0]
        other['id'] = 300
        data['matches'].append(other)
        mf = self.write_matches('lists/mixed.json', data)
        res = self.run_tool(script, '--pull', 'pull9', '--cell', 'Foo', '--matches', mf, *extra)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('Games 4 (ids 200-203); won 2', res.stdout)
        names = json.load(open(self.path('data', 'pull9', 'names.json'), encoding='utf-8'))
        self.assertEqual(sorted(names), ['200', '201', '202', '203', '300'])
        self.assertEqual(names['300'], ['Delta', 'Alpha', 'Beta', 'Gamma'])

    def test_tab_mixed_list(self):
        self.check_mixed('tools/replay/tab.py')

    def test_tab_mixed_list_with_rival(self):
        self.check_mixed('tools/replay/tab.py', '--rival', 'Alpha')

    def test_losses_without_mining_output(self):
        self.assertPullFirst(self.run_tool('tools/replay/losses.py', '--pull', 'pull9', '--cell', 'Foo'), 'data/pull9/mining')

    def test_games_without_mining_output(self):
        self.assertPullFirst(self.run_tool('tools/replay/games.py', '--pull', 'pull9', '--cell', 'Foo'), 'data/pull9/mining')


class LineEndings(Tree):
    def test_mine_report_writes_lf(self):
        os.makedirs(self.path('data', 'pull9', 'mining', 'races'))
        res = self.run_tool('tools/replay/mine_report.py', '--pull', 'pull9')
        self.assertEqual(res.returncode, 0, res.stderr)
        for f in ('refill.json', 'rest.json'):
            self.assertNotIn(b'\r\n', open(self.path('data', 'pull9', 'mining', f), 'rb').read(), f)



class FreshCopy(Tree):
    """End to end: copies of the scripts in a fresh tree, run as `python -I` subprocesses from that tree."""

    def setUp(self):
        super().setUp()
        shutil.copytree(os.path.join(REPO, 'tools', 'replay'), self.path('tools', 'replay'),
                        ignore=shutil.ignore_patterns('__pycache__'))

    def run_tool(self, rel, *args):
        env = dict(os.environ)
        env.pop('CH_PULL', None)
        env['PYTHONIOENCODING'] = 'utf-8'
        return subprocess.run([sys.executable, '-I', self.path(rel)] + list(args), cwd=self.root, env=env,
                              capture_output=True, text=True, encoding='utf-8', timeout=120)

    def test_valtab_missing_replays(self):
        res = self.run_tool('tools/replay/valtab.py', '--pull', 'pull9')
        self.assertPullFirst(res, 'no replays in data/pull9/replays')

    def test_tab_writes_names_json_in_the_copy(self):
        p = self.path('lists', 'mine.json')
        os.makedirs(os.path.dirname(p))
        with open(p, 'w', encoding='utf-8') as f:
            json.dump(fake_matches('Foo'), f)
        res = self.run_tool('tools/replay/tab.py', '--pull', 'pull9', '--cell', 'Foo', '--matches', p)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn('Games 4 (ids 200-203); won 2', res.stdout)
        self.assertNotIn(b'\r\n', open(self.path('data', 'pull9', 'names.json'), 'rb').read())


if __name__ == '__main__':
    unittest.main()
