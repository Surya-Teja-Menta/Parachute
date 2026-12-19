"""Text normalisation shared by the risk classifier and the policy.

Labels, window titles and evidence quotes all come from places an attacker can
influence (a web page, a model). Everything is folded the same way before it is
compared so that zero-width characters, combining marks, full-width forms and
the most common Cyrillic/Greek look-alikes cannot hide a risky word.
"""

from __future__ import annotations

import unicodedata

# Look-alikes that survive NFKC. Not exhaustive: it covers the characters that
# are routinely used to spell Latin words with a different script.
_CONFUSABLES = str.maketrans(
    {
        "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "х": "x", "у": "y",
        "і": "i", "ј": "j", "ѕ": "s", "ԁ": "d", "һ": "h", "к": "k", "м": "m",
        "н": "h", "т": "t", "в": "b", "ɡ": "g", "ο": "o", "α": "a", "ε": "e",
        "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
        "ı": "i", "ɑ": "a", "ӏ": "l", "ǀ": "l",
    }
)


def fold(s: str) -> str:
    """NFKC + casefold, drop format/combining characters, map look-alikes."""
    s = unicodedata.normalize("NFKC", s or "")
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cf", "Mn", "Cc") or c in "\n\t")
    return s.casefold().translate(_CONFUSABLES)
