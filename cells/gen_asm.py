"""Write the assembly a cell generator produces, for Buck2's generate step (cells/BUCK):

    gen_asm.py <generator module> <output> [--armtbl]

The same text the generator's own __main__ writes next to itself; --armtbl is gen_misfortune2's option."""

import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main(argv):
    module, out = argv[1], argv[2]
    args = [True] if '--armtbl' in argv[3:] else []
    src = importlib.import_module(module).generate(*args)
    with open(out, 'w', newline='\n') as f:
        f.write(src)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
