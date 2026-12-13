"""The armed bite's pattern rows, shared by Misfortune's line, Doctrine and Dysphoria.

On arming at energy e0 a cell writes one 16-byte pattern row to its slots e0 - ARM_LOW .. e0 + 11 (memory bytes
13 + e); a non-zero slot(e) is the EAT action to play blind at energy e.  Row (direction d, k) holds EAT + d on the
even offsets up to 2k: the k further bites a target still needs (k_of) after this one.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib_asm as A  # noqa: E402

ARM_LOW = 4             # the row starts at slot e0 - 4


def k_of(te, k_max):
    """Bites still needed after this one for an unfed target of energy te (the asm masks te with 63), at most k_max."""
    return max(0, min(k_max, ((te & 63) + 1) // 2 - 1))


def pattern_row(d, k):
    """16 bytes for slots e0 - 4 .. e0 + 11: EAT + d on the even offsets up to 2k (k = 0: nothing)."""
    return bytes((A.ACT_EAT + d) if k > 0 and (j - ARM_LOW) % 2 == 0 and j - ARM_LOW <= 2 * k else 0
                 for j in range(16))
