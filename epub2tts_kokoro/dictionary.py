"""Pronunciation dictionary: 'word = /phonemes/' and 'word = respelling' entries."""

import re
from pathlib import Path

_DICT_LINE = re.compile(r"^(.+?)\s*=\s*(.+)$")


def load_dictionary(path: str) -> dict[str, str]:
    """Read 'word = /phonemes/' and 'word = respelling' lines ('#' starts a comment)."""
    entries = {}
    for n, raw in enumerate(Path(path).read_text(encoding="utf-8-sig").splitlines(), start=1):
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line or line.startswith("#"):
            continue
        m = _DICT_LINE.match(line)
        if not m:
            raise ValueError(f"{path} line {n}: expected 'word = /phonemes/' or 'word = respelling'")
        entries[m.group(1).strip().lower()] = m.group(2).strip()
    return entries


def entry_line(path: str, word: str) -> str | None:
    """The line holding word's entry in a dictionary file, if it has one."""
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", raw).strip())
        if m and m.group(1).strip().lower() == word.strip().lower():
            return raw
    return None


def set_entry(path: str, line: str):
    """Add a 'word = …' line to a dictionary file, replacing the word's old entry if it has one."""
    m = _DICT_LINE.match(line.strip())
    if not m:
        raise ValueError("expected 'word = /phonemes/' or 'word = respelling'")
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig") if p.exists() else ""
    nl = "\r\n" if "\r\n" in data else "\n"
    lines = data.splitlines()
    old = entry_line(path, m.group(1)) if data else None
    if old is not None:
        lines[lines.index(old)] = line.strip()
    else:
        lines.append(line.strip())
    p.write_text(nl.join(lines) + nl, encoding="utf-8", newline="")


NEW_DICTIONARY = """\
# Pronunciation dictionary: one entry per line, '#' starts a comment.
#   word = /phonemes/      exact sounds, e.g.  Smolin = /smˈoʊlɪn/
#   word = respelling      sounds-like spelling, e.g.  Nguyen = win
# Matching is whole-word and ignores case. Build entries in the Dictionaries tab.
"""


# Keyboard lookalikes the model doesn't know -> the IPA symbols they're meant to be
_PHONEME_LOOKALIKES = str.maketrans({"g": "ɡ", "'": "ˈ", "’": "ˈ"})


class Pronouncer:
    """Applies a pronunciation dictionary: respellings as text, phoneme entries as segments."""

    def __init__(self, entries: dict[str, str]):
        self.phonemes = {k: v[1:-1].strip().translate(_PHONEME_LOOKALIKES) for k, v in entries.items()
                         if len(v) > 2 and v[0] == v[-1] == "/"}
        self.respellings = {k: v for k, v in entries.items() if k not in self.phonemes}
        self._respell_re = self._pattern(self.respellings)
        self._phoneme_re = self._pattern(self.phonemes)

    @staticmethod
    def _pattern(words):
        if not words:
            return None
        alternatives = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        return re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.IGNORECASE)

    def respell(self, text: str) -> str:
        if self._respell_re is None:
            return text
        return self._respell_re.sub(lambda m: self.respellings[m.group(0).lower()], text)

    def split(self, text: str) -> list[tuple[str, str | None]]:
        """Respell, then split into (text, None) and (phonemes, word) segments."""
        text = self.respell(text)
        if self._phoneme_re is None:
            return [(text, None)]
        segments, pos = [], 0
        for m in self._phoneme_re.finditer(text):
            segments += [(text[pos:m.start()], None), (self.phonemes[m.group(0).lower()], m.group(0))]
            pos = m.end()
        segments.append((text[pos:], None))
        return [(t, word) for t, word in segments if t]

    def check_symbols(self, vocab):
        for word, ps in self.phonemes.items():
            unknown = sorted({c for c in ps if c not in vocab and not c.isspace()})
            if unknown:
                print(f"  dictionary: '{word}' uses symbols the model doesn't know, they'll be "
                      f"dropped: {' '.join(unknown)}")


def pronouncer_for(settings) -> "Pronouncer | None":
    if not settings.dictionary:
        return None
    entries = load_dictionary(settings.dictionary)
    print(f"Loaded {len(entries)} dictionary entries from {Path(settings.dictionary).name}")
    return Pronouncer(entries)
