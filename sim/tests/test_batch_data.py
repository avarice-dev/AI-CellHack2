"""Tests of batch.py that read the local data/ pulls (pull2..pull5, git-ignored): they fail without them.  Kept
apart from test_batch.py so Buck2's needs-data label (buck2 test //sim/... --exclude needs-data) leaves out only
these."""

import unittest

from .test_batch import RunSetMixin


class ValidateSetTest(RunSetMixin, unittest.TestCase):
    def test_validate_set_on_two_matches(self):
        text, data = self.run_set(['--set', 'validate', '--ticks', '30', '--matches', '98844,99388',
                                   '--workers', '2'])
        self.assertIn('same winner', text)
        self.assertLessEqual(len(text.splitlines()), 60)
        self.assertEqual(len(data['matches']), 2)


if __name__ == '__main__':
    unittest.main()
