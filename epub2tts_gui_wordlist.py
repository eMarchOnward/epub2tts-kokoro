"""Build a pronunciation dictionary by walking through a word list, one word at a time."""

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget,
)

from epub2tts_kokoro.dictionary import NEW_DICTIONARY, load_dictionary, set_entry


def parse_word_list(text: str) -> list[str]:
    """Words and phrases from a list: one per line, or separated by commas, semicolons or tabs.

    '#' starts a comment, and for 'word = …' lines (another dictionary) only the word is taken.
    Duplicates are dropped, ignoring case; the order is kept.
    """
    words, seen = [], set()
    for line in text.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line).partition("=")[0]
        for w in re.split(r"[,;\t]", line):
            w = w.strip().strip("\"'“”‘’()[]").strip()
            if any(c.isalnum() for c in w) and w.casefold() not in seen:
                seen.add(w.casefold())
                words.append(w)
    return words


class WordListDialog(QDialog):
    """Set up a word list, then go through it: listen, respell, Accept or Skip.

    Accepted entries are written to the dictionary straight away, so closing part-way loses
    nothing. A new dictionary is only created when the first word is accepted.
    """

    def __init__(self, win, folder: Path, target: Path | None = None):
        super().__init__(win)
        self.win = win  # the main window: speaks entries and turns respellings into phonemes
        self.folder = folder
        self.target = target  # None: a new dictionary, named on the first page
        self.words: list[str] = []
        self.index = 0
        self.accepted: dict[int, str] = {}  # word index -> the line written
        self.sounds: dict[int, str] = {}    # word index -> what was typed in Sounds like
        self.skipped: set[int] = set()
        self.setWindowTitle(f"Add Words to {target.name}" if target else "New Dictionary from a Word List")
        self.resize(640, 480)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._make_setup_page())
        self.pages.addWidget(self._make_walk_page())
        layout = QVBoxLayout(self)
        layout.addWidget(self.pages)
        # Enter in Sounds like plays the word; it mustn't also press Accept or Skip
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
            b.setDefault(False)

    # ── Page 1: the word list ─────────────────────────────────────────────────

    def _make_setup_page(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        intro = QLabel("Paste or load a list of words to check: one per line, or separated by commas. "
                       "You'll hear each one in turn. Respell the ones that sound wrong and Accept them; "
                       "Skip the rest. Only the words you accept go in the dictionary.")
        intro.setWordWrap(True)
        vbox.addWidget(intro)
        self.name_field = QLineEdit()
        self.name_field.setPlaceholderText("e.g. dawkins")
        if self.target is None:
            row = QHBoxLayout()
            row.addWidget(QLabel("Dictionary name:"))
            row.addWidget(self.name_field)
            vbox.addLayout(row)
        self.list_edit = QPlainTextEdit()
        self.list_edit.setPlaceholderText("Smolin\nTiktaalik\nPhanerozoic, Archaeopteryx, coelacanth")
        self.list_edit.textChanged.connect(self._update_count)
        vbox.addWidget(self.list_edit, stretch=1)
        row = QHBoxLayout()
        load_btn = QPushButton("Load File…")
        load_btn.setToolTip("Read the words from a text file (a dictionary file works too: its words are used)")
        load_btn.clicked.connect(self._load_file)
        row.addWidget(load_btn)
        self.count_label = QLabel()
        self.count_label.setStyleSheet("color: gray;")
        row.addWidget(self.count_label)
        row.addStretch()
        vbox.addLayout(row)
        self.skip_existing = QCheckBox(f"Skip words already in {self.target.name}" if self.target else "")
        self.skip_existing.setChecked(True)
        self.skip_existing.setVisible(self.target is not None)
        self.skip_existing.toggled.connect(self._update_count)
        vbox.addWidget(self.skip_existing)
        self.autoplay = QCheckBox("Play each word as it comes up")
        self.autoplay.setChecked(True)
        vbox.addWidget(self.autoplay)
        row = QHBoxLayout()
        row.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        self.start_btn = QPushButton("Start")
        self.start_btn.clicked.connect(self._start)
        row.addWidget(cancel)
        row.addWidget(self.start_btn)
        vbox.addLayout(row)
        self._update_count()
        return w

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Word List", str(self.folder),
                                              "Text files (*.txt *.md *.csv);;All files (*)")
        if path:
            try:
                self.list_edit.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError) as e:
                QMessageBox.warning(self, "Couldn't Read", f"{Path(path).name}: {e}")

    def _existing(self) -> set[str]:
        if self.target is None or not self.target.exists() or not self.skip_existing.isChecked():
            return set()
        try:
            return set(load_dictionary(str(self.target)))
        except (OSError, UnicodeDecodeError, ValueError):
            return set()

    def _words_to_check(self) -> tuple[list[str], int]:
        """(words, how many were left out because the dictionary already has them)."""
        words = parse_word_list(self.list_edit.toPlainText())
        existing = self._existing()
        keep = [w for w in words if w.lower() not in existing]
        return keep, len(words) - len(keep)

    def _update_count(self, *_):
        words, known = self._words_to_check()
        text = f"{len(words)} word{'s' if len(words) != 1 else ''}"
        if known:
            text += f" ({known} already in the dictionary, skipped)"
        self.count_label.setText(text)
        self.start_btn.setEnabled(bool(words))

    def _start(self):
        if self.target is None:
            from epub2tts_kokoro.model import safe_filename
            name = self.name_field.text().strip().removesuffix(".txt")
            if not name:
                QMessageBox.information(self, "No Name", "Give the new dictionary a name.")
                return
            path = self.folder / f"{safe_filename(name, 80)}.txt"
            if path.exists():
                QMessageBox.warning(self, "Already Exists", f"{path.name} already exists: use Add Words "
                                    "to add to it, or choose another name.")
                return
            self.target = path
            self.new_file = True
        else:
            self.new_file = False
        self.words, _ = self._words_to_check()
        self.setWindowTitle(f"{'New dictionary' if self.new_file else 'Add Words to'} {self.target.name}")
        self.pages.setCurrentIndex(1)
        self._show_word(0)

    # ── Page 2: one word at a time ────────────────────────────────────────────

    def _make_walk_page(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("color: gray;")
        vbox.addWidget(self.progress_label)
        self.word_label = QLabel()
        font = QFont("Segoe UI", 20)
        font.setBold(True)
        self.word_label.setFont(font)
        self.word_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self.word_label)

        form = QFormLayout()
        self.sounds_field = QLineEdit()
        self.sounds_field.setPlaceholderText("leave empty if it sounds right; else e.g. fanner uh ZOH ik")
        self.sounds_field.setToolTip("Spell it how it should sound, with the stressed part in CAPITALS. "
                                     "Press Enter to hear it.")
        self.sounds_field.textEdited.connect(self._on_sounds_edited)
        self.sounds_field.returnPressed.connect(lambda: self._play(with_change=True))
        self.entry_field = QLineEdit()
        self.entry_field.setFont(QFont("Segoe UI", 10))
        self.entry_field.setPlaceholderText("the dictionary line, filled in from Sounds like")
        self.entry_field.setToolTip("What goes in the dictionary. You can edit it, e.g. to move a stress "
                                    "mark ˈ in phonemes.")
        self.entry_field.textChanged.connect(self._update_buttons)
        phonemes_btn = QPushButton("Get Phonemes")
        phonemes_btn.setToolTip("Turn the respelling (or the word) into exact phonemes to fine-tune")
        phonemes_btn.clicked.connect(self._get_phonemes)
        entry_row = QHBoxLayout()
        entry_row.addWidget(self.entry_field)
        entry_row.addWidget(phonemes_btn)
        self.sentence_field = QLineEdit()
        self.sentence_field.setPlaceholderText("(optional) a sentence using the word, to hear it in context")
        form.addRow("Sounds like:", self.sounds_field)
        form.addRow("Entry:", entry_row)
        form.addRow("Test with:", self.sentence_field)
        vbox.addLayout(form)

        row = QHBoxLayout()
        play_btn = QPushButton("▶ &Play")
        play_btn.setToolTip("Hear the word as it's said now (Alt+P)")
        play_btn.clicked.connect(lambda: self._play(with_change=False))
        self.play_change_btn = QPushButton("▶ With &Change")
        self.play_change_btn.setToolTip("Hear it with your respelling (Alt+C, or Enter in Sounds like)")
        self.play_change_btn.clicked.connect(lambda: self._play(with_change=True))
        row.addWidget(play_btn)
        row.addWidget(self.play_change_btn)
        row.addStretch()
        vbox.addLayout(row)
        vbox.addStretch()

        self.status_label = QLabel()
        self.status_label.setStyleSheet("color: gray;")
        self.status_label.setWordWrap(True)
        vbox.addWidget(self.status_label)
        row = QHBoxLayout()
        self.back_btn = QPushButton("◀ &Back")
        self.back_btn.clicked.connect(lambda: self._show_word(self.index - 1))
        done_btn = QPushButton("&Done")
        done_btn.setToolTip("Stop here. Words you've accepted are already saved.")
        done_btn.clicked.connect(self._finish)
        self.skip_btn = QPushButton("&Skip")
        self.skip_btn.setToolTip("It sounds fine: leave it out of the dictionary (Alt+S)")
        self.skip_btn.clicked.connect(self._skip)
        self.accept_btn = QPushButton("✓ &Accept")
        self.accept_btn.setToolTip("Add this entry to the dictionary and go on to the next word (Alt+A)")
        self.accept_btn.clicked.connect(self._accept_word)
        row.addWidget(self.back_btn)
        row.addWidget(done_btn)
        row.addStretch()
        row.addWidget(self.skip_btn)
        row.addWidget(self.accept_btn)
        vbox.addLayout(row)
        return w

    @property
    def word(self) -> str:
        return self.words[self.index]

    def _show_word(self, index: int):
        if index < 0:
            return
        if index >= len(self.words):
            self._finish()
            return
        self.index = index
        self.word_label.setText(self.word)
        self.progress_label.setText(f"Word {index + 1} of {len(self.words)}")
        self.sounds_field.setText(self.sounds.get(index, ""))
        self.entry_field.setText(self.accepted.get(index, ""))
        if not self.entry_field.text():
            self._on_sounds_edited()
        self.sentence_field.clear()
        self.sounds_field.setFocus()
        self._update_buttons()
        if self.autoplay.isChecked() and index not in self.accepted:
            self._play(with_change=False)

    def _on_sounds_edited(self, *_):
        sounds = self.sounds_field.text().strip()
        self.sounds[self.index] = sounds
        # Lowercased: CAPITALS only mark stress for Get Phonemes, and "ZOH" might be read as letters
        self.entry_field.setText(f"{self.word} = {sounds.lower()}" if sounds else "")

    def _entry(self) -> str:
        word, _, value = self.entry_field.text().partition("=")
        return f"{word.strip()} = {value.strip()}" if word.strip() and value.strip() else ""

    def _update_buttons(self, *_):
        has_entry = bool(self._entry())
        self.accept_btn.setEnabled(has_entry)
        self.play_change_btn.setEnabled(has_entry)
        self.back_btn.setEnabled(self.index > 0)
        state = ("accepted" if self.index in self.accepted else
                 "skipped" if self.index in self.skipped else "")
        self.status_label.setText(
            f"{len(self.accepted)} accepted, {len(self.skipped)} skipped · saving to {self.target.name}"
            + (f" · this word was {state}" if state else ""))

    def _test_text(self) -> str:
        return self.sentence_field.text().strip() or self.word

    def _play(self, with_change: bool):
        entry = self._entry() if with_change else None
        if with_change and not entry:
            return
        if not self.win.speak_entry(self._test_text(), entry):
            self.status_label.setText("Busy – try again in a moment.")

    def _get_phonemes(self):
        word, source = self.word, self.sounds_field.text().strip() or self.word
        index = self.index

        def done(ps):
            if self.index == index:
                self.entry_field.setText(f"{word} = /{ps}/")
        self.win.respelling_to_phonemes(source, done)

    def _accept_word(self):
        entry = self._entry()
        if not entry:
            return
        try:
            if not self.target.exists():
                self.target.write_text(NEW_DICTIONARY, encoding="utf-8")
            set_entry(str(self.target), entry)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            QMessageBox.warning(self, "Couldn't Save", f"{self.target.name}: {e}")
            return
        self.accepted[self.index] = entry
        self.skipped.discard(self.index)
        self.win._note(f"Added to {self.target.name}: {entry}")
        self._show_word(self.index + 1)

    def _skip(self):
        if self.index not in self.accepted:
            self.skipped.add(self.index)
        self._show_word(self.index + 1)

    def _finish(self):
        n = len(self.accepted)
        if self.target is not None and self.pages.currentIndex() == 1:
            if n:
                self.win._note(f"Word list done: {n} word{'s' if n != 1 else ''} added to {self.target.name}")
            elif self.new_file:
                self.win._note(f"Word list done: nothing accepted, so {self.target.name} wasn't created")
        self.accept()
