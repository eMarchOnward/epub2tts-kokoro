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


def read_entries(path: str) -> list[tuple[str, str]]:
    """A dictionary's (word, value) pairs in file order, with the word's spelling as written.

    A word listed twice appears once, with its last value, which is the one that's used.
    """
    entries = {}
    for raw in Path(path).read_text(encoding="utf-8-sig").splitlines():
        m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", raw).strip())
        if m:
            word = m.group(1).strip()
            entries[word.lower()] = (word, m.group(2).strip())
    return list(entries.values())


def _entry_index(lines: list[str], word: str) -> int | None:
    """Where word's entry is; the last one if it's listed twice, since that's the one used."""
    for i in range(len(lines) - 1, -1, -1):
        m = _DICT_LINE.match(re.sub(r"(^|\s)#.*$", "", lines[i]).strip())
        if m and m.group(1).strip().lower() == word.strip().lower():
            return i
    return None


def entry_line(path: str, word: str) -> str | None:
    """The line holding word's entry in a dictionary file, if it has one."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    i = _entry_index(lines, word)
    return None if i is None else lines[i]


def set_entry(path: str, line: str, old_word: str | None = None):
    """Add a 'word = …' line to a dictionary file, replacing the word's old entry if it has one.

    old_word: the entry to replace, when the word itself is being changed. A comment on the
    old line is kept, unless the new line has its own.
    """
    line = line.strip()
    m = _DICT_LINE.match(line)
    if not m:
        raise ValueError("expected 'word = /phonemes/' or 'word = respelling'")
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig") if p.exists() else ""
    nl = "\r\n" if "\r\n" in data else "\n"
    lines = data.splitlines()
    i = _entry_index(lines, old_word or m.group(1))
    if i is None:
        lines.append(line)
    else:
        comment = re.search(r"\s#.*$", lines[i])
        lines[i] = line + (comment.group(0) if comment and not re.search(r"(^|\s)#", line) else "")
    p.write_text(nl.join(lines) + nl, encoding="utf-8", newline="")


def remove_entry(path: str, word: str):
    """Delete word's lines from a dictionary file, all of them if it's listed more than once."""
    p = Path(path)
    data = p.read_bytes().decode("utf-8-sig")
    nl = "\r\n" if "\r\n" in data else "\n"
    lines = data.splitlines()
    while (i := _entry_index(lines, word)) is not None:
        del lines[i]
    p.write_text(nl.join(lines) + nl if lines else "", encoding="utf-8", newline="")


NEW_DICTIONARY = """\
# Pronunciation dictionary: one entry per line, '#' starts a comment.
#   word = /phonemes/      exact sounds, e.g.  Smolin = /smˈoʊlɪn/
#   word = respelling      sounds-like spelling, e.g.  Nguyen = win
# Matching is whole-word and ignores case. Build entries in the Dictionaries tab.
"""


# Keyboard lookalikes the model doesn't know -> the IPA symbols they're meant to be
_PHONEME_LOOKALIKES = str.maketrans({"g": "ɡ", "'": "ˈ", "’": "ˈ"})

# Dictionaries put a stress mark at the start of the syllable (/ˈɡoʊldbɑːx/), but Kokoro learned
# it from espeak, which puts it just before the vowel (ɡˈoʊldbɑːx). Before a consonant the model
# says it as an extra "uh" sound ("a-Goldbach"), so move each mark up to its vowel.
_VOWELS = "aeiouyæɐɑɒɔəɚɛɜɝɪɨʊʌøœɤɯɵɘɞʏᵻAIOQWY"
_EARLY_STRESS = re.compile(f"([ˈˌ])([^{_VOWELS}ˈˌ\\s]+)(?=[{_VOWELS}])")


# Syllable dots (ˈɡoʊld.bɑːx) would be read as full stops, and the model has no tie bars (t͡ʃ)
_DROP = str.maketrans("", "", ".͜͡")


def _fix_phonemes(ps: str, english: bool = True) -> str:
    """Standard IPA, as dictionaries and Gemini write it, in the form Kokoro learned."""
    ps = ps.translate(_PHONEME_LOOKALIKES).translate(_DROP)
    if english:  # English IPA often writes the English r as r, which is the model's rolled r
        ps = ps.replace("r", "ɹ")
    return _EARLY_STRESS.sub(r"\2\1", ps)


# Misaki, the phonemizer Kokoro was trained with, writes each diphthong as one capital letter
_MISAKI = [("eɪ", "A"), ("aɪ", "I"), ("aʊ", "W"), ("ɔɪ", "Y"), ("dʒ", "ʤ"), ("tʃ", "ʧ")]
# American: the "o" in go is O, r-coloured vowels are vowel + ɹ, and there are no long vowels
_MISAKI_US = [("əʊ", "O"), ("oʊ", "O"), ("ɝ", "ɜɹ"), ("ɚ", "əɹ"), ("ː", "")]
# British: the "o" in go is Q, and there are no r-coloured vowels
_MISAKI_GB = [("əʊ", "Q"), ("oʊ", "Q"), ("ɝ", "ɜː"), ("ɚ", "ə")]


def to_misaki(ps: str, british: bool = False) -> str:
    """espeak-style phonemes (ɡˈoʊldbɑːx) in Misaki's notation (ɡˈOldbɑx)."""
    for a, b in _MISAKI + (_MISAKI_GB if british else _MISAKI_US):
        ps = ps.replace(a, b)
    return ps


class Pronouncer:
    """Applies a pronunciation dictionary: respellings as text, phoneme entries as segments."""

    def __init__(self, entries: dict[str, str], language: str = "en-us"):
        english = language.startswith("en")
        self.phonemes = {k: _fix_phonemes(v[1:-1].strip(), english) for k, v in entries.items()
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


def merge_dictionaries(paths: list[str]) -> tuple[dict[str, str], int]:
    """Entries from several dictionaries, highest priority first: a word's entry in an earlier
    dictionary wins. Also returns how many words were in more than one."""
    merged, shadowed = {}, 0
    for path in paths:
        for word, value in load_dictionary(path).items():
            if word in merged:
                shadowed += 1
            else:
                merged[word] = value
    return merged, shadowed


def pronouncer_for(settings) -> "Pronouncer | None":
    if not settings.dictionaries:
        return None
    entries, shadowed = merge_dictionaries(settings.dictionaries)
    names = ", ".join(Path(p).name for p in settings.dictionaries)
    print(f"Loaded {len(entries)} dictionary entries from {names}"
          + (f" ({shadowed} words are in more than one: the first dictionary's entry is used)"
             if shadowed else ""))
    return Pronouncer(entries, settings.language)
