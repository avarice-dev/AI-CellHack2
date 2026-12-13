"""Smoke test of the third-party wheels: the toolchain is uv's pinned Python, PyYAML parses, and the Unicorn
emulator runs x86-64 code.  Both packages must come from //third-party/python, not from uv's .venv."""

import sys
import unittest

import unicorn
import yaml
from unicorn import x86_const


class WheelsTest(unittest.TestCase):
    def test_interpreter_is_the_pinned_python(self):
        self.assertEqual(sys.version_info[:3], (3, 12, 16))

    def test_packages_come_from_buck2_not_the_venv(self):
        for mod in (yaml, unicorn):
            self.assertNotIn('.venv', mod.__file__)

    def test_yaml_parses(self):
        self.assertEqual(yaml.safe_load('cells: [sprint, dogma]'), {'cells': ['sprint', 'dogma']})

    def test_unicorn_runs_x86_64(self):
        self.assertEqual(unicorn.__version__, '2.1.4')
        code = bytes.fromhex('b801000000' 'ffc0')           # mov eax, 1 ; inc eax
        base = 0x100000
        uc = unicorn.Uc(unicorn.UC_ARCH_X86, unicorn.UC_MODE_64)
        uc.mem_map(base, 0x1000)
        uc.mem_write(base, code)
        uc.emu_start(base, base + len(code))
        self.assertEqual(uc.reg_read(x86_const.UC_X86_REG_RAX), 2)


if __name__ == '__main__':
    unittest.main()
