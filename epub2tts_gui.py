#!/usr/bin/env python3
"""PySide6 GUI for epub2tts-kokoro (kokoro-onnx engine)."""

import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path

import soundfile as sf
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFileSystemModel, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar,
    QPushButton, QSpinBox, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeView, QVBoxLayout,
    QWidget,
)
from PySide6.QtCore import QByteArray, QDir, QFile, QFileSystemWatcher, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut

from epub2tts_kokoro.dictionary import NEW_DICTIONARY, entry_line, read_entries, set_entry
from epub2tts_kokoro.engines import ENGINES, edge_voices, make_speaker, voice_names
from epub2tts_kokoro.jobs import DONE, FAILED, QUEUED, RUNNING, Job, JobQueue
from epub2tts_kokoro.epub2tts_kokoro import ensure_punkt
from epub2tts_kokoro.model import SAMPLE_RATE, WORK_ROOT, Stopped, safe_filename
from epub2tts_kokoro.render import OUTPUT_MODES, render_sample, sample_paragraphs, speak_sample
from epub2tts_kokoro.settings import TtsSettings, sample_stem
from epub2tts_kokoro.sources import (
    HTML_SUFFIXES, TEXT_SUFFIXES, Article, article_path, epub_info, extract_epub, fetch_article, save_article,
)
from epub2tts_kokoro.sources.web import WEB_FOLDER
from epub2tts_gui_help import HelpDialog
from epub2tts_gui_dictpicker import DictionaryPickerDialog
from epub2tts_gui_wordlist import WordListDialog
from epub2tts_gui_theme import THEMES, apply_theme, is_dark, status_colors

APP_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = APP_DIR / "epub2tts_gui_settings.json"
QUEUE_PATH = APP_DIR / "epub2tts_gui_queue.json"
PREVIEW_DIR = WORK_ROOT / "previews"
PREVIEW_TEXT = "Hello! This is how I sound reading your books and articles."
PREVIEW_CHARS = 220

LANGUAGE_NAMES = {
    "a": ("en-us", "American English"),
    "b": ("en-gb", "British English"),
    "e": ("es", "Spanish"),
    "f": ("fr-fr", "French"),
    "h": ("hi", "Hindi"),
    "i": ("it", "Italian"),
    "j": ("ja", "Japanese"),
    "p": ("pt-br", "Brazilian Portuguese"),
    "z": ("cmn", "Mandarin Chinese"),
}

DEFAULT_SETTINGS: dict = {
    "inputs_dir": "",
    "outputs_dir": "",
    "model_path": str(APP_DIR / "models" / "kokoro-v1.0.onnx"),
    "voices_path": str(APP_DIR / "models" / "voices-v1.0.bin"),
    "engine": "onnx",
    "voice": "af_heart",
    "edge_locale": "en-US",
    "edge_voice": "en-US-EmmaMultilingualNeural",
    "edge_pitch": 0,
    "blend_voice": "",
    "blend_amount": 50,
    "lang": "",
    "speed": 1.0,
    "sentence_pause": 0.25,
    "clause_pause": 0.10,
    "paragraph_pause": 0.6,
    "chapter_pause": 2.0,
    "trim": True,
    "read_titles": True,
    "provider": "",
    "phonemizer": "misaki",
    "dictionaries": [],  # highest priority first
    "dictionary_dir": "",
    "presets": {},
    "preset": "",
    "output_mode": "m4b",
    "bitrate": "128k",
    "sandbox_text": "How shall we know the past, and how date it?",
    "sandbox_dir": "",
    "sandbox_format": "wav",
    "sandbox_play": True,
    "theme": "system",
    "window_geometry": "",
    "splitter_sizes": [420, 780],
}

# What a preset holds: the engine, model, voice, speed and pause settings
PRESET_KEYS = ("engine", "model_path", "voices_path", "provider", "phonemizer", "voice", "blend_voice", "blend_amount",
               "lang", "edge_locale", "edge_voice", "edge_pitch", "speed", "sentence_pause",
               "clause_pause", "paragraph_pause", "chapter_pause", "trim", "read_titles")

if sys.platform == "win32":
    import ctypes
    # Tells Windows to treat this script as a distinct application
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("ehead.epub2tts_kokoro")


# ── Stdout capture ────────────────────────────────────────────────────────────

class _ThreadStdout:
    """sys.stdout/stderr stand-in that sends each worker thread's print() output to its own
    Qt signal, so several workers can run at once; other threads write to the real stdout."""
    encoding = "utf-8"

    def __init__(self, fallback):
        self._fallback = fallback
        self._signals: dict[int, Signal] = {}

    def register(self, signal: Signal):
        self._signals[threading.get_ident()] = signal

    def unregister(self):
        self._signals.pop(threading.get_ident(), None)

    def write(self, text: str):
        signal = self._signals.get(threading.get_ident())
        if signal is not None:
            if text:
                signal.emit(text)
        elif self._fallback is not None:  # None under pythonw
            self._fallback.write(text)

    def flush(self):
        if self._fallback is not None:
            self._fallback.flush()

    def isatty(self) -> bool:
        return False


_STDOUT = _ThreadStdout(sys.__stdout__)


# ── Worker thread ─────────────────────────────────────────────────────────────

class Worker(QThread):
    output   = Signal(str)
    finished = Signal()
    error    = Signal(str)

    def __init__(self, func, *args, **kwargs):
        super().__init__()
        self._func   = func
        self._args   = args
        self._kwargs = kwargs
        self.value   = None  # what func returned

    def run(self):
        _STDOUT.register(self.output)
        try:
            self.value = self._func(*self._args, **self._kwargs)
            self.finished.emit()
        except Exception:
            import traceback
            self.error.emit(traceback.format_exc())
        finally:
            _STDOUT.unregister()


# ── EPUB extract dialog ───────────────────────────────────────────────────────

class ExtractDialog(QDialog):
    def __init__(self, epub_path: Path, inputs_dir: Path, default_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Extract EPUB")
        self.setMinimumWidth(520)
        self._inputs_dir = inputs_dir
        vbox = QVBoxLayout(self)

        vbox.addWidget(QLabel(f"<b>{epub_path.name}</b>"))
        vbox.addWidget(QLabel("Extract chapters into this sub-directory of the Inputs Dir:"))
        self._name_field = QLineEdit(default_name)
        self._name_field.textChanged.connect(self._update_target)
        vbox.addWidget(self._name_field)
        self._target_label = QLabel()
        self._target_label.setStyleSheet("color: gray; font-size: 10px;")
        self._target_label.setWordWrap(True)
        vbox.addWidget(self._target_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Extract")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        vbox.addWidget(buttons)
        self._ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._update_target()

    def target(self) -> Path:
        return self._inputs_dir / safe_filename(self._name_field.text())

    def _update_target(self):
        target = self.target()
        note = "  (exists – files with the same names will be overwritten)" if target.exists() else ""
        self._target_label.setText(f"→ {target}{note}")
        self._ok_btn.setEnabled(bool(self._name_field.text().strip()))


# ── Web article dialog ────────────────────────────────────────────────────────

# Rough words per minute of speech at 1.0×, for the listening-time estimate
WORDS_PER_MINUTE = 160


class ArticleDialog(QDialog):
    """Check and edit an extracted web article before it's saved to the Inputs dir."""

    def __init__(self, article: Article, inputs_dir: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Web Article")
        self.resize(880, 720)
        self._article = article
        self._inputs_dir = inputs_dir
        self.convert_after = False
        vbox = QVBoxLayout(self)

        url = html.escape(article.url)
        source = QLabel(f'<a href="{url}">{url}</a>' if article.url.startswith("http") else url)
        source.setOpenExternalLinks(True)
        source.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        vbox.addWidget(source)

        form = QFormLayout()
        self._title_field = QLineEdit(article.title)
        self._author_field = QLineEdit(article.author)
        self._site_field = QLineEdit(article.site)
        self._site_field.setToolTip(f"Folder under {WEB_FOLDER}\\ in the Inputs Dir")
        for field in (self._title_field, self._site_field):
            field.textChanged.connect(self._update)
        form.addRow("Title:", self._title_field)
        form.addRow("Author:", self._author_field)
        form.addRow("Site:", self._site_field)
        vbox.addLayout(form)

        self._text = QPlainTextEdit(article.text)
        self._text.setFont(QFont("Segoe UI", 10))
        self._text.textChanged.connect(self._update)
        vbox.addWidget(self._text, stretch=1)
        hint = QLabel("Blank lines separate paragraphs. Delete anything that shouldn't be read "
                      "(captions, sign-up boxes, reference lists).")
        hint.setStyleSheet("color: gray; font-size: 10px;")
        vbox.addWidget(hint)

        self._target_label = QLabel()
        self._target_label.setStyleSheet("color: gray; font-size: 10px;")
        self._target_label.setWordWrap(True)
        vbox.addWidget(self._target_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        self._save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        self._convert_btn = buttons.addButton("Save && Convert", QDialogButtonBox.ButtonRole.AcceptRole)
        self._convert_btn.clicked.connect(lambda: setattr(self, "convert_after", True))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        vbox.addWidget(buttons)
        self._update()

    def article(self) -> Article:
        return replace(self._article, title=self._title_field.text().strip(),
                       author=self._author_field.text().strip(),
                       site=self._site_field.text().strip() or self._article.site,
                       text=self._text.toPlainText())

    def target(self) -> Path:
        return article_path(self.article(), self._inputs_dir)

    def _update(self):
        words = len(self._text.toPlainText().split())
        target = self.target()
        note = "  (exists – it will be replaced)" if target.exists() else ""
        self._target_label.setText(f"{words:,} words, about {max(1, round(words / WORDS_PER_MINUTE))} min "
                                   f"at 1.0×   → {target}{note}")
        ok = bool(self._title_field.text().strip() and words)
        self._save_btn.setEnabled(ok)
        self._convert_btn.setEnabled(ok)


# ── File tree (a directory shown with QFileSystemModel) ──────────────────────

class DirTree(QWidget):
    def __init__(self, name_filters: list[str], empty_hint: str, parent=None):
        super().__init__(parent)
        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(0, 0, 0, 0)

        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot)
        self.model.setNameFilters(name_filters)
        self.model.setNameFilterDisables(False)

        self.view = QTreeView()
        self.view.setModel(self.model)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSortingEnabled(True)
        self.view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.view.setColumnHidden(2, True)  # "Type"
        self.view.setColumnWidth(0, 260)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.setStyleSheet("QTreeView::item { padding: 2px 0; }")
        vbox.addWidget(self.view)

        self._hint = QLabel(empty_hint)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setStyleSheet("color: gray;")
        vbox.addWidget(self._hint)

    def set_root(self, path: str):
        valid = bool(path) and os.path.isdir(path)
        self.view.setVisible(valid)
        self._hint.setVisible(not valid)
        if valid:
            self.view.setRootIndex(self.model.setRootPath(path))

    def selected_paths(self) -> list[Path]:
        return [Path(self.model.filePath(i)) for i in self.view.selectionModel().selectedRows(0)]

    def path_at(self, pos) -> Path | None:
        idx = self.view.indexAt(pos)
        return Path(self.model.filePath(idx)) if idx.isValid() else None


# ── Main window ───────────────────────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("epub2tts-kokoro")
        self.resize(1200, 850)
        self._settings: dict = _load_settings()
        self._loading = True
        self._worker: Worker | None = None
        self._stop_event: threading.Event | None = None
        self._help: HelpDialog | None = None
        self._edge_voices: list[dict] = []
        self._on_done = None
        self._article_queue: list[str] = []
        self._articles_to_convert: list[Path] = []
        self._fetcher: Worker | None = None
        self._fetcher_source = ""
        self._queue = JobQueue(QUEUE_PATH)
        self._queue_running = False
        self._queue_wanted = False
        self._queue_ids: list[str] = []
        self._preview_btns: list[QPushButton] = []
        self._player = None
        self._sandbox_task = False  # the running worker is a Sandbox sample (its Stop shows)

        self.setAcceptDrops(True)
        self._build_ui()
        self._apply_settings_to_ui()
        self._restore_window_geometry()
        self._set_busy(False)
        if waiting := self._queue.pending():
            self._note(f"{waiting} job(s) waiting in the Queue – click Start there to convert "
                                 "them.\n")

    # ── Settings ──────────────────────────────────────────────────────────────

    def _collect_settings(self):
        self._settings.update({
            "inputs_dir":      self._inputs_dir_field.text().strip(),
            "outputs_dir":     self._outputs_dir_field.text().strip(),
            "model_path":      self._model_field.text().strip(),
            "voices_path":     self._voices_field.text().strip(),
            "engine":          self._engine_combo.currentData(),
            "voice":           self._voice_combo.currentData() or "",
            "edge_locale":     self._edge_locale_combo.currentData() or self._settings["edge_locale"],
            "edge_voice":      self._edge_voice_combo.currentData() or self._settings["edge_voice"],
            "edge_pitch":      self._pitch_spin.value(),
            "blend_voice":     self._blend_combo.currentData() or "",
            "blend_amount":    self._blend_spin.value(),
            "lang":            self._lang_combo.currentData() or "",
            "speed":           self._speed_spin.value(),
            "sentence_pause":  self._sentence_spin.value(),
            "clause_pause":    self._clause_spin.value(),
            "paragraph_pause": self._paragraph_spin.value(),
            "chapter_pause":   self._chapter_spin.value(),
            "trim":            self._trim_check.isChecked(),
            "read_titles":     self._titles_check.isChecked(),
            "provider":        self._provider_combo.currentData() or "",
            "phonemizer":      self._phonemizer_combo.currentData(),
            "dictionaries":    list(self._dictionaries),
            "dictionary_dir":  self._dict_dir_field.text().strip(),
            "output_mode":     self._mode_combo.currentData(),
            "bitrate":         self._bitrate_combo.currentText(),
            "sandbox_text":    self._sandbox_text.toPlainText(),
            "sandbox_dir":     self._sandbox_dir_field.text().strip(),
            "sandbox_format":  self._sandbox_format_combo.currentText(),
            "sandbox_play":    self._sandbox_play_check.isChecked(),
            "splitter_sizes":  self._splitter.sizes(),
            "theme":           self._theme_combo.currentData(),
        })

    def _save_settings(self, *_):
        if self._loading:
            return
        self._collect_settings()
        _write_settings(self._settings)
        self._update_sample_name()
        self._update_preset_state()

    def _apply_settings_to_ui(self):
        s = self._settings
        self._inputs_dir_field.setText(_native(s["inputs_dir"]))
        self._outputs_dir_field.setText(_native(s["outputs_dir"]))
        self._model_field.setText(_native(s["model_path"]))
        self._voices_field.setText(_native(s["voices_path"]))
        self._populate_voices()
        _select_data(self._voice_combo, s["voice"])
        _select_data(self._blend_combo, s["blend_voice"])
        self._blend_spin.setValue(s["blend_amount"])
        _select_data(self._engine_combo, s["engine"])
        self._pitch_spin.setValue(s["edge_pitch"])
        self._update_engine_ui()
        _select_data(self._lang_combo, s["lang"])
        self._speed_spin.setValue(s["speed"])
        self._sentence_spin.setValue(s["sentence_pause"])
        self._clause_spin.setValue(s["clause_pause"])
        self._paragraph_spin.setValue(s["paragraph_pause"])
        self._chapter_spin.setValue(s["chapter_pause"])
        self._trim_check.setChecked(s["trim"])
        self._titles_check.setChecked(s["read_titles"])
        _select_data(self._provider_combo, s["provider"])
        _select_data(self._phonemizer_combo, s["phonemizer"])
        if not s["dictionary_dir"] and s["dictionaries"]:
            # Settings from before the Dictionaries Dir: use the current dictionary's folder
            s["dictionary_dir"] = str(Path(s["dictionaries"][0]).parent)
        self._dict_dir_field.setText(_native(s["dictionary_dir"]))
        self._dictionaries = list(s["dictionaries"])
        self._populate_dictionaries()
        _select_data(self._mode_combo, s["output_mode"])
        self._bitrate_combo.setCurrentText(s["bitrate"])
        self._sandbox_text.setPlainText(s["sandbox_text"])
        self._sandbox_dir_field.setText(_native(s["sandbox_dir"]))
        self._sandbox_format_combo.setCurrentText(s["sandbox_format"])
        self._sandbox_play_check.setChecked(s["sandbox_play"])
        self._splitter.setSizes(s["splitter_sizes"])
        _select_data(self._theme_combo, s["theme"])
        self._inputs_tree.set_root(s["inputs_dir"])
        self._outputs_tree.set_root(s["outputs_dir"])
        self._update_blend_ui()
        self._populate_presets()
        self._loading = False
        self._update_sample_name()
        self._update_preset_state()

    def _restore_window_geometry(self):
        geom_b64 = self._settings.get("window_geometry", "")
        if geom_b64:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geom_b64.encode("ascii")))
            except Exception:
                pass

    def _tts_settings(self) -> TtsSettings:
        s = self._settings
        return TtsSettings(
            model_path=s["model_path"], voices_path=s["voices_path"], engine=s["engine"], voice=s["voice"],
            edge_voice=s["edge_voice"], edge_pitch=s["edge_pitch"],
            blend_voice=s["blend_voice"], blend_amount=s["blend_amount"] / 100, lang=s["lang"],
            speed=s["speed"], sentence_pause=s["sentence_pause"], clause_pause=s["clause_pause"],
            trim=s["trim"], paragraph_pause=s["paragraph_pause"],
            chapter_pause=s["chapter_pause"], read_titles=s["read_titles"],
            provider=s["provider"], phonemizer=s["phonemizer"], dictionaries=list(s["dictionaries"]),
        )

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(6, 6, 6, 4)
        layout.setSpacing(4)

        layout.addWidget(self._make_settings_panel())
        layout.addWidget(self._make_conversion_panel())

        self._splitter = QSplitter(Qt.Orientation.Horizontal)
        self._splitter.addWidget(self._make_left_panel())
        self._splitter.addWidget(self._make_right_panel())
        self._splitter.setStretchFactor(1, 1)
        self._splitter.splitterMoved.connect(self._save_settings)
        layout.addWidget(self._splitter, stretch=1)

    def _path_row(self, label: str, field: QLineEdit, browse_fn) -> QHBoxLayout:
        row = QHBoxLayout()
        lbl = QLabel(label)
        lbl.setFixedWidth(110)
        btn = QPushButton("Browse…")
        btn.setFixedWidth(70)
        btn.clicked.connect(browse_fn)
        row.addWidget(lbl)
        row.addWidget(field)
        row.addWidget(btn)
        return row

    def _make_settings_panel(self) -> QGroupBox:
        box = QGroupBox("Settings")
        vbox = QVBoxLayout(box)
        vbox.setSpacing(4)

        self._inputs_dir_field = QLineEdit()
        self._inputs_dir_field.setPlaceholderText("(folder of .txt/.md files, book sub-folders and EPUBs)")
        self._inputs_dir_field.editingFinished.connect(self._on_dirs_changed)
        self._outputs_dir_field = QLineEdit()
        self._outputs_dir_field.setPlaceholderText("(where .m4b/.m4a files are written)")
        self._outputs_dir_field.editingFinished.connect(self._on_dirs_changed)
        self._model_field = QLineEdit()
        self._model_field.editingFinished.connect(self._save_settings)
        self._voices_field = QLineEdit()
        self._voices_field.editingFinished.connect(self._on_voices_file_changed)

        vbox.addLayout(self._path_row("Inputs Dir:", self._inputs_dir_field,
                                      lambda: self._browse_dir(self._inputs_dir_field)))
        vbox.addLayout(self._path_row("Outputs Dir:", self._outputs_dir_field,
                                      lambda: self._browse_dir(self._outputs_dir_field)))
        vbox.addLayout(self._path_row("ONNX Model:", self._model_field,
                                      lambda: self._browse_file(self._model_field, "ONNX model (*.onnx)")))
        vbox.addLayout(self._path_row("Voices File:", self._voices_field,
                                      lambda: self._browse_file(self._voices_field, "Voices (*.bin *.npz)")))

        # Pronunciation dictionaries: every .txt in the Dictionaries Dir
        self._dict_dir_field = QLineEdit()
        self._dict_dir_field.setPlaceholderText("(folder of dictionary .txt files: 'word = /phonemes/' or "
                                                "'word = respelling' per line)")
        self._dict_dir_field.editingFinished.connect(self._on_dict_dir_changed)
        vbox.addLayout(self._path_row("Dictionaries Dir:", self._dict_dir_field, self._browse_dict_dir))

        # Several dictionaries can be used, highest priority first; this opens a window to choose
        self._dictionaries: list[str] = []
        self._dict_combo = DialogComboBox(self._choose_dictionaries)
        row = QHBoxLayout()
        row.addWidget(_fixed_label("Dictionaries:", 110))
        row.addWidget(self._dict_combo, stretch=1)
        vbox.addLayout(row)
        return box

    def _dict_files(self) -> list[str]:
        """The .txt files in the Dictionaries Dir."""
        folder = self._dict_dir_field.text().strip()
        if not folder or not os.path.isdir(folder):
            return []
        return [str(p) for p in sorted((p for p in Path(folder).iterdir()
                                        if p.is_file() and p.suffix.lower() == ".txt"),
                                       key=lambda p: p.name.lower())]

    def _populate_dictionaries(self):
        """Refresh the Dictionaries summary and the Dictionaries tab's list."""
        names = [Path(p).stem + ("" if os.path.isfile(p) else " (not found)") for p in self._dictionaries]
        self._dict_combo.clear()
        self._dict_combo.addItem(", ".join(names) if names else "(none)")
        self._dict_combo.setToolTip(
            "Click to choose the pronunciation dictionaries and their order.\n"
            + ("In order of priority (a word's entry in an earlier one wins):\n"
               + "\n".join(f"{i}. {_native(p)}" for i, p in enumerate(self._dictionaries, 1))
               if self._dictionaries else "None in use."))
        self._populate_dict_list()

    def _choose_dictionaries(self):
        dialog = DictionaryPickerDialog(self, self._dict_files(), self._dictionaries)
        if dialog.exec():
            self._set_dictionaries(dialog.chosen())

    def _set_dictionaries(self, paths: list[str]):
        self._dictionaries = list(paths)
        self._populate_dictionaries()
        self._save_settings()

    def _browse_dict_dir(self):
        start = self._dict_dir_field.text().strip() or str(APP_DIR)
        chosen = QFileDialog.getExistingDirectory(self, "Select Dictionaries Folder", start)
        if chosen:
            self._dict_dir_field.setText(_native(chosen))
            self._on_dict_dir_changed()

    def _on_dict_dir_changed(self):
        self._populate_dictionaries()
        self._save_settings()

    def _spin(self, lo, hi, step, decimals, suffix="", tip="") -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        spin.setDecimals(decimals)
        spin.setSuffix(suffix)
        spin.setFixedWidth(80)
        spin.setToolTip(tip)
        spin.valueChanged.connect(self._save_settings)
        return spin

    def _make_conversion_panel(self) -> QGroupBox:
        box = QGroupBox("Conversion")
        vbox = QVBoxLayout(box)
        vbox.setSpacing(4)

        # Row 0: engine, and the ONNX Runtime provider when it applies
        self._engine_combo = QComboBox()
        for key, label in ENGINES.items():
            self._engine_combo.addItem(label, key)
        self._engine_combo.setToolTip("Kokoro runs on this computer; Edge voices need an internet connection")
        self._engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        self._provider_combo = QComboBox()
        self._provider_combo.addItem("Default", "")
        try:
            import onnxruntime
            for p in onnxruntime.get_available_providers():
                if p != "AzureExecutionProvider":  # remote inference, not useful here
                    self._provider_combo.addItem(p.replace("ExecutionProvider", ""), p)
        except ImportError:
            pass
        self._provider_combo.setToolTip("ONNX Runtime execution provider (CPU, CUDA, DirectML, …)")
        self._provider_combo.currentIndexChanged.connect(self._save_settings)
        self._provider_box = _hbox(QLabel("Provider:"), self._provider_combo)
        self._phonemizer_combo = QComboBox()
        self._phonemizer_combo.addItem("Misaki", "misaki")
        self._phonemizer_combo.addItem("espeak", "espeak")
        self._phonemizer_combo.setToolTip(
            "How English text is turned into sounds before Kokoro reads it.\n"
            "Misaki is what Kokoro was trained with: better at words like read/read and at numbers.\n"
            "espeak is what this engine used before. Other languages always use espeak.")
        self._phonemizer_combo.currentIndexChanged.connect(self._save_settings)
        self._phonemizer_box = _hbox(QLabel("Phonemizer:"), self._phonemizer_combo)
        # Presets: named sets of the engine, model, voice, speed and pause settings
        self._preset_combo = QComboBox()
        self._preset_combo.setMinimumWidth(180)
        self._preset_combo.setToolTip("Load a saved set of engine, model, voice, speed and pause settings")
        self._preset_combo.activated.connect(self._on_preset_chosen)
        self._preset_state = QLabel()
        self._preset_state.setStyleSheet("color: gray;")
        save_preset_btn = QPushButton("Save…")
        save_preset_btn.setToolTip("Save the current engine, model, voice, speed and pause settings as a preset")
        save_preset_btn.clicked.connect(self._save_preset)
        delete_preset_btn = QPushButton("Delete")
        delete_preset_btn.setToolTip("Delete the chosen preset")
        delete_preset_btn.clicked.connect(self._delete_preset)
        row = QHBoxLayout()
        row.addWidget(_fixed_label("Engine:", 110))
        row.addWidget(self._engine_combo)
        row.addSpacing(16)
        row.addWidget(self._provider_box)
        row.addSpacing(16)
        row.addWidget(self._phonemizer_box)
        row.addStretch()
        row.addWidget(QLabel("Preset:"))
        row.addWidget(self._preset_combo)
        row.addWidget(self._preset_state)
        row.addWidget(save_preset_btn)
        row.addWidget(delete_preset_btn)
        vbox.addLayout(row)

        # Row 1 (Edge): language, voice, pitch
        self._edge_locale_combo = QComboBox()
        self._edge_locale_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._edge_locale_combo.setMinimumContentsLength(30)
        self._edge_locale_combo.setToolTip("Language and region of the Edge voices to list")
        self._edge_locale_combo.currentIndexChanged.connect(self._on_edge_locale_changed)
        self._edge_voice_combo = QComboBox()
        self._edge_voice_combo.setMinimumWidth(260)
        self._edge_voice_combo.currentIndexChanged.connect(self._save_settings)
        self._pitch_spin = QSpinBox()
        self._pitch_spin.setRange(-50, 50)
        self._pitch_spin.setSuffix(" Hz")
        self._pitch_spin.setFixedWidth(80)
        self._pitch_spin.setToolTip("Raise or lower the voice")
        self._pitch_spin.valueChanged.connect(self._save_settings)
        self._edge_voice_box = _hbox(self._edge_locale_combo, self._edge_voice_combo, self._preview_button(),
                                     16, QLabel("Pitch:"), self._pitch_spin)

        # Row 1 (Kokoro): voice, blend, language
        self._voice_combo = QComboBox()
        self._voice_combo.setMinimumWidth(230)
        self._voice_combo.currentIndexChanged.connect(self._save_settings)
        self._blend_combo = QComboBox()
        self._blend_combo.setMinimumWidth(230)
        self._blend_combo.setToolTip("Mix a second voice into the first")
        self._blend_combo.currentIndexChanged.connect(self._update_blend_ui)
        self._blend_combo.currentIndexChanged.connect(self._save_settings)
        self._blend_spin = QSpinBox()
        self._blend_spin.setRange(0, 100)
        self._blend_spin.setSuffix(" %")
        self._blend_spin.setFixedWidth(70)
        self._blend_spin.setToolTip("How much of the blend voice to mix in")
        self._blend_spin.valueChanged.connect(self._save_settings)
        self._lang_combo = QComboBox()
        self._lang_combo.addItem("Auto (from voice)", "")
        for code, name in LANGUAGE_NAMES.values():
            self._lang_combo.addItem(f"{name} ({code})", code)
        self._lang_combo.setToolTip("Language used to turn text into phonemes")
        self._lang_combo.currentIndexChanged.connect(self._save_settings)

        self._kokoro_voice_box = _hbox(self._voice_combo, self._preview_button(), 16, QLabel("Blend with:"),
                                       self._blend_combo,
                                       self._blend_spin, 16, QLabel("Language:"), self._lang_combo)
        row = QHBoxLayout()
        row.addWidget(_fixed_label("Voice:", 110))
        row.addWidget(self._kokoro_voice_box)
        row.addWidget(self._edge_voice_box)
        row.addStretch()
        vbox.addLayout(row)

        # Row 2: speed and pauses
        self._speed_spin = self._spin(0.5, 2.0, 0.05, 2, "×", "Reading speed (kokoro-onnx accepts 0.5–2.0)")
        self._sentence_spin = self._spin(0, 5, 0.05, 2, " s", "Extra pause after . ! ?")
        self._clause_spin = self._spin(0, 5, 0.05, 2, " s", "Extra pause after , ; :")
        self._paragraph_spin = self._spin(0, 10, 0.1, 1, " s", "Pause after each paragraph")
        self._chapter_spin = self._spin(0, 30, 0.5, 1, " s", "Pause at the end of each chapter")
        # kokoro-onnx's own pauses within a paragraph
        self._onnx_pauses_box = _hbox(QLabel("Sentence pause:"), self._sentence_spin, 16,
                                      QLabel("Clause pause:"), self._clause_spin, 16)
        row = QHBoxLayout()
        row.addWidget(_fixed_label("Speed:", 110))
        row.addWidget(self._speed_spin)
        row.addSpacing(16)
        row.addWidget(self._onnx_pauses_box)
        for label, spin in [("Paragraph pause:", self._paragraph_spin), ("Chapter pause:", self._chapter_spin)]:
            row.addWidget(QLabel(label))
            row.addWidget(spin)
            row.addSpacing(16)
        row.addStretch()
        vbox.addLayout(row)

        # Row 3: output and toggles
        self._mode_combo = QComboBox()
        for key, label in OUTPUT_MODES.items():
            self._mode_combo.addItem(label, key)
        self._mode_combo.currentIndexChanged.connect(self._save_settings)
        self._bitrate_combo = QComboBox()
        self._bitrate_combo.addItems(["64k", "96k", "128k", "192k"])
        self._bitrate_combo.setToolTip("AAC bitrate")
        self._bitrate_combo.currentIndexChanged.connect(self._save_settings)
        self._titles_check = QCheckBox("Read chapter titles")
        self._titles_check.stateChanged.connect(self._save_settings)
        self._trim_check = QCheckBox("Trim silence")
        self._trim_check.setToolTip("Trim the model's own silence where long text is split into batches")
        self._trim_check.stateChanged.connect(self._save_settings)

        row = QHBoxLayout()
        row.addWidget(_fixed_label("Output:", 110))
        row.addWidget(self._mode_combo)
        row.addSpacing(16)
        row.addWidget(QLabel("Bitrate:"))
        row.addWidget(self._bitrate_combo)
        row.addSpacing(16)
        row.addWidget(self._titles_check)
        row.addWidget(self._trim_check)
        row.addStretch()

        self._convert_btn = QPushButton("Convert Selected")
        self._convert_btn.setToolTip("Add the files/folders selected in the Inputs tab to the Queue, "
                                     "with the current settings, and start it")
        self._convert_btn.clicked.connect(self._start_convert)
        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setToolTip("Stop after the current paragraph; re-run to resume")
        self._stop_btn.clicked.connect(self._stop)
        self._convert_btn.setObjectName("primary")
        help_btn = QPushButton("Help")
        help_btn.setToolTip("How to use the program (F1)")
        help_btn.clicked.connect(self._show_help)
        QShortcut(QKeySequence.StandardKey.HelpContents, self, self._show_help)
        self._theme_combo = QComboBox()
        for key, label in THEMES.items():
            self._theme_combo.addItem(label, key)
        self._theme_combo.setToolTip("Light or dark window colours (System follows Windows)")
        self._theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        QApplication.styleHints().colorSchemeChanged.connect(self._on_system_theme_changed)
        row.addWidget(self._convert_btn)
        row.addWidget(self._stop_btn)
        row.addSpacing(8)
        row.addWidget(self._theme_combo)
        row.addWidget(help_btn)
        vbox.addLayout(row)
        return box

    # ── Presets ───────────────────────────────────────────────────────────────

    def _populate_presets(self):
        presets = self._settings["presets"]
        self._preset_combo.clear()
        self._preset_combo.addItem("(none)" if presets else "(no presets yet)", "")
        for name in sorted(presets, key=str.lower):
            self._preset_combo.addItem(name, name)
        _select_data(self._preset_combo, self._settings["preset"] if self._settings["preset"] in presets else "")

    def _update_preset_state(self):
        """Mark the chosen preset as modified when the settings no longer match it."""
        name = self._settings["preset"]
        preset = self._settings["presets"].get(name)
        modified = preset is not None and any(self._settings.get(k) != v for k, v in preset.items())
        self._preset_state.setText("(modified)" if modified else "")
        self._preset_state.setToolTip("Settings changed since the preset was loaded. Save… with the same "
                                      "name to update it." if modified else "")

    def _on_preset_chosen(self, *_):
        name = self._preset_combo.currentData() or ""
        self._settings["preset"] = name
        preset = self._settings["presets"].get(name)
        if preset is not None:
            self._collect_settings()
            self._settings.update(preset)
            self._loading = True  # applying sets every field: don't save half-way through
            self._apply_settings_to_ui()
            self._note(f"Preset: {name}")
        _write_settings(self._settings)
        self._update_preset_state()

    def _save_preset(self):
        self._save_settings()
        name, ok = QInputDialog.getText(self, "Save Preset", "Preset name:", text=self._settings["preset"])
        name = name.strip()
        if not ok or not name:
            return
        presets = self._settings["presets"]
        if name in presets and name != self._settings["preset"] and QMessageBox.question(
                self, "Replace Preset", f"Replace the preset '{name}'?") != QMessageBox.StandardButton.Yes:
            return
        presets[name] = {k: self._settings[k] for k in PRESET_KEYS}
        self._settings["preset"] = name
        _write_settings(self._settings)
        self._populate_presets()
        self._update_preset_state()
        self._note(f"Saved preset: {name}")

    def _delete_preset(self):
        name = self._preset_combo.currentData() or ""
        if not name:
            return
        if QMessageBox.question(self, "Delete Preset", f"Delete the preset '{name}'?")                 != QMessageBox.StandardButton.Yes:
            return
        self._settings["presets"].pop(name, None)
        self._settings["preset"] = ""
        _write_settings(self._settings)
        self._populate_presets()
        self._update_preset_state()

    # ── Voice preview ─────────────────────────────────────────────────────────

    def _preview_button(self) -> QPushButton:
        btn = QPushButton("▶")
        btn.setFixedWidth(32)
        btn.setToolTip("Hear this voice with the current settings (speaks the first paragraph of the "
                       "Sandbox text)")
        btn.clicked.connect(self._preview_voice)
        self._preview_btns.append(btn)
        return btn

    def _preview_voice(self):
        if self._worker is not None:
            return
        self._save_settings()
        if not self._check_model_files():
            return
        settings = self._tts_settings()
        text = (sample_paragraphs(self._sandbox_text.toPlainText())[:1] or [PREVIEW_TEXT])[0]
        if len(text) > PREVIEW_CHARS:
            # A sentence or two is enough to judge a voice
            cut = text[:PREVIEW_CHARS]
            end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
            text = cut[:end + 1] if end > 40 else cut.rsplit(" ", 1)[0] + "."
        key = hashlib.sha1(f"{settings.audio_key()}\n{text}".encode("utf-8")).hexdigest()[:16]
        path = PREVIEW_DIR / f"{key}.wav"
        if path.exists():  # heard it before with these settings
            self._play(path)
            return

        def run():
            ensure_punkt()
            audio = make_speaker(settings).speak(text)
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
            return path
        self._run_worker(run, on_done=self._play)

    def _play(self, path: Path):
        """Play a sound inside the program (previews), replacing whatever is playing."""
        if self._player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(QAudioOutput(self._player))
            self._player.playbackStateChanged.connect(self._on_playback_changed)
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def _on_theme_changed(self, *_):
        if self._loading:
            return
        self._settings["theme"] = self._theme_combo.currentData()
        self._apply_theme()
        self._save_settings()

    def _on_system_theme_changed(self, *_):
        if self._settings["theme"] == "system":
            self._apply_theme()

    def _apply_theme(self):
        apply_theme(self._settings["theme"])
        if self._help is not None:
            self._help.apply_palette()
        self._queue_ids = []  # repaint the status colours
        self._refresh_queue()

    def _show_help(self):
        # Not modal, so it can stay open next to the main window
        if self._help is None:
            self._help = HelpDialog(self)
        self._help.show()
        self._help.raise_()
        self._help.activateWindow()

    # ── Left panel ────────────────────────────────────────────────────────────

    def _make_left_panel(self) -> QTabWidget:
        self._left_tabs = QTabWidget()
        self._left_tabs.addTab(self._make_inputs_tab(), "Inputs")
        self._left_tabs.addTab(self._make_outputs_tab(), "Outputs")
        self._left_tabs.addTab(self._make_dictionaries_tab(), "Dictionaries")
        self._queue_tab_index = self._left_tabs.addTab(self._make_queue_tab(), "Queue")
        self._left_tabs.addTab(self._make_sandbox_tab(), "Sandbox")
        return self._left_tabs

    def _make_queue_tab(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        vbox.setContentsMargins(0, 4, 0, 0)
        vbox.setSpacing(4)

        self._queue_start_btn = QPushButton("Start")
        self._queue_start_btn.setToolTip("Convert the waiting jobs, top to bottom")
        self._queue_start_btn.clicked.connect(lambda: self._start_queue())
        buttons = [self._queue_start_btn]
        self._queue_buttons = {}
        for key, label, tip in [("up", "▲", "Move up"), ("down", "▼", "Move down"),
                                ("retry", "Retry", "Convert again from the start (finished chapters are reused)"),
                                ("remove", "Remove", "Take off the queue (Del)"),
                                ("clear", "Clear Finished", "Remove finished and failed jobs")]:
            btn = QPushButton(label)
            btn.setToolTip(tip)
            if key in ("up", "down"):
                btn.setFixedWidth(32)
            btn.clicked.connect(lambda _=False, k=key: self._queue_action(k))
            self._queue_buttons[key] = btn
            buttons.append(btn)
        top = QHBoxLayout()
        top.addWidget(buttons[0])
        top.addStretch()
        for btn in buttons[1:]:
            top.addWidget(btn)
        vbox.addLayout(top)

        table = self._queue_table = QTableWidget(0, 4)
        table.setHorizontalHeaderLabels(["Name", "Voice", "Status", "Progress"])
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().setDefaultSectionSize(24)
        header = table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 150), (2, 110), (3, 90)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            table.setColumnWidth(col, width)
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_queue_context_menu)
        table.doubleClicked.connect(lambda idx: self._open_job_output(self._job_at_row(idx.row())))
        table.itemSelectionChanged.connect(self._update_queue_buttons)
        QShortcut(QKeySequence.StandardKey.Delete, table, lambda: self._queue_action("remove"))
        vbox.addWidget(table)

        hint = QLabel("Convert Selected adds here  ·  each job keeps the settings it was added with  ·  "
                      "double-click a finished job to play it")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color: gray; font-size: 10px;")
        hint.setWordWrap(True)
        vbox.addWidget(hint)

        self._queue_timer = QTimer(self)
        self._queue_timer.timeout.connect(self._refresh_queue)
        self._queue_timer.start(500)
        return w

    def _job_at_row(self, row: int) -> Job | None:
        item = self._queue_table.item(row, 0)
        return self._queue.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _selected_jobs(self) -> list[Job]:
        rows = sorted({i.row() for i in self._queue_table.selectionModel().selectedRows()})
        return [j for j in (self._job_at_row(r) for r in rows) if j is not None]

    def _refresh_queue(self):
        if not hasattr(self, "_queue_table"):
            return
        jobs = self._queue.snapshot()
        table = self._queue_table
        ids = [j.id for j in jobs]
        if ids != self._queue_ids:
            selected = {j.id for j in self._selected_jobs()}
            table.setRowCount(len(jobs))
            for row, job in enumerate(jobs):
                for col in range(3):
                    table.setItem(row, col, QTableWidgetItem())
                bar = QProgressBar()
                bar.setRange(0, 1000)
                table.setCellWidget(row, 3, bar)
            self._queue_ids = ids
            table.clearSelection()
            for row, job in enumerate(jobs):
                if job.id in selected:
                    table.selectRow(row)
        for row, job in enumerate(jobs):
            name, voice, status = table.item(row, 0), table.item(row, 1), table.item(row, 2)
            name.setText(job.name)
            name.setData(Qt.ItemDataRole.UserRole, job.id)
            name.setToolTip(f"{_native(job.source)}\n→ {_native(job.out_dir)}"
                            + "".join(f"\n{_native(o)}" for o in job.outputs))
            s = job.tts_settings()
            voice.setText(_edge_voice_label({"ShortName": s.edge_voice}) + " (edge)" if s.engine == "edge"
                          else f"{s.voice} ({s.engine})")
            voice.setToolTip(f"{s.voice_label}: {ENGINES.get(s.engine, s.engine)}, speed {s.speed}, "
                             f"{OUTPUT_MODES.get(job.mode, job.mode)}, {job.bitrate}")
            text = {QUEUED: "Waiting", RUNNING: "Running", DONE: "Done", FAILED: "Failed"}[job.status]
            if job.status == RUNNING and job.message == "Encoding…":
                text = "Encoding…"
            elif job.status == QUEUED and job.message:
                text = "Stopped"
            status.setText(text)
            status.setToolTip(job.message)
            color = status_colors(is_dark(self._settings["theme"])).get(job.status)
            status.setForeground(QColor(color) if color else self.palette().text().color())
            bar = table.cellWidget(row, 3)
            bar.setValue(round(job.progress * 1000))
            bar.setFormat(f"{job.progress:.0%}")
        waiting = sum(j.status in (QUEUED, RUNNING) for j in jobs)
        self._left_tabs.setTabText(self._queue_tab_index, f"Queue ({waiting})" if waiting else "Queue")
        self._queue_start_btn.setEnabled(not self._queue_running and any(j.status == QUEUED for j in jobs))
        self._update_queue_buttons()

    def _update_queue_buttons(self):
        jobs = self._selected_jobs()
        idle = [j for j in jobs if j.status != RUNNING]
        self._queue_buttons["up"].setEnabled(len(jobs) == 1)
        self._queue_buttons["down"].setEnabled(len(jobs) == 1)
        self._queue_buttons["retry"].setEnabled(any(j.status in (DONE, FAILED) for j in idle))
        self._queue_buttons["remove"].setEnabled(bool(idle))
        self._queue_buttons["clear"].setEnabled(any(j.status in (DONE, FAILED) for j in self._queue.snapshot()))

    def _queue_action(self, action: str):
        jobs = self._selected_jobs()
        if action == "clear":
            self._queue.clear_finished()
        elif action in ("up", "down") and len(jobs) == 1:
            self._queue.move(jobs[0].id, -1 if action == "up" else 1)
        elif action == "retry":
            for job in jobs:
                if job.status in (DONE, FAILED):
                    self._queue.retry(job.id)
            self._start_queue()
        elif action == "remove":
            for job in jobs:
                self._queue.remove(job.id)
        self._refresh_queue()

    def _open_job_output(self, job: Job | None):
        if job is not None and job.outputs:
            out = Path(job.outputs[0])
            self._open_file(out) if len(job.outputs) == 1 else self._reveal(out)

    def _on_queue_context_menu(self, pos):
        job = self._job_at_row(self._queue_table.indexAt(pos).row())
        if job is None:
            return
        menu = QMenu(self)
        if job.outputs:
            menu.addAction("Play" if len(job.outputs) == 1 else "Show Files", lambda: self._open_job_output(job))
            menu.addAction("Reveal Output in Explorer", lambda: self._reveal(Path(job.outputs[0])))
        menu.addAction("Reveal Source in Explorer", lambda: self._reveal(Path(job.source)))
        menu.addSeparator()
        if job.status in (DONE, FAILED):
            menu.addAction("Retry", lambda: self._queue_action("retry"))
        if job.status != RUNNING:
            menu.addAction("Remove", lambda: self._queue_action("remove"))
        menu.exec(self._queue_table.viewport().mapToGlobal(pos))

    def _make_sandbox_tab(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        vbox.setContentsMargins(0, 4, 0, 0)
        vbox.setSpacing(4)

        self._sandbox_dir_field = QLineEdit()
        self._sandbox_dir_field.editingFinished.connect(self._save_settings)
        browse = QPushButton("Browse…")
        browse.setFixedWidth(70)
        browse.clicked.connect(lambda: self._browse_dir(self._sandbox_dir_field))
        row = QHBoxLayout()
        row.addWidget(QLabel("Save to:"))
        row.addWidget(self._sandbox_dir_field)
        row.addWidget(browse)
        vbox.addLayout(row)

        self._sandbox_format_combo = QComboBox()
        self._sandbox_format_combo.addItems(["wav", "mp3", "m4a"])
        self._sandbox_format_combo.currentIndexChanged.connect(self._save_settings)
        self._sandbox_play_check = QCheckBox("Play when done")
        self._sandbox_play_check.stateChanged.connect(self._save_settings)
        self._phonemes_btn = QPushButton("Show Phonemes")
        self._phonemes_btn.setToolTip("Print the phonemes the engine would speak (copy them into a dictionary)")
        self._phonemes_btn.clicked.connect(self._start_show_phonemes)
        self._sandbox_listen_btn = QPushButton("▶ Play")
        self._sandbox_listen_btn.setToolTip("Speak the text with the current settings without saving a file")
        self._sandbox_listen_btn.clicked.connect(self._start_listen)
        self._sandbox_btn = QPushButton("Convert Sample")
        self._sandbox_btn.setToolTip("Save the text as an audio file in the Save to folder")
        self._sandbox_btn.clicked.connect(self._start_sample)
        row = QHBoxLayout()
        row.addWidget(QLabel("Format:"))
        row.addWidget(self._sandbox_format_combo)
        row.addSpacing(8)
        row.addWidget(self._sandbox_play_check)
        row.addStretch()
        row.addWidget(self._phonemes_btn)
        row.addWidget(self._sandbox_listen_btn)
        row.addWidget(self._sandbox_btn)
        self._sandbox_stop_btn = QPushButton("■ Stop")
        self._sandbox_stop_btn.setToolTip("Stop making the sample (after the current paragraph) and stop playing")
        self._sandbox_stop_btn.clicked.connect(self._stop_sandbox)
        self._sandbox_stop_btn.hide()
        row.addWidget(self._sandbox_stop_btn)
        vbox.addLayout(row)

        self._sample_name_label = QLabel()
        self._sample_name_label.setStyleSheet("color: gray; font-size: 10px;")
        self._sample_name_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        vbox.addWidget(self._sample_name_label)

        self._sandbox_text = QPlainTextEdit()
        self._sandbox_text.setPlaceholderText("Type or paste text to try the current Conversion settings on.\n"
                                              "Blank lines separate paragraphs.")
        self._sandbox_text.setFont(QFont("Segoe UI", 10))
        self._sandbox_text.textChanged.connect(self._update_sample_name)
        vbox.addWidget(self._sandbox_text, stretch=1)
        return w

    def _make_inputs_tab(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        vbox.setContentsMargins(0, 4, 0, 0)
        vbox.setSpacing(4)

        top = QHBoxLayout()
        extract_btn = QPushButton("Extract EPUB…")
        extract_btn.clicked.connect(self._browse_epub)
        self._extract_btn = extract_btn
        self._web_btn = QPushButton("Add Web Article…")
        self._web_btn.setToolTip("Save the main text of a web page to the Inputs Dir (Ctrl+L)")
        self._web_btn.clicked.connect(lambda: self._add_web_articles())
        QShortcut(QKeySequence("Ctrl+L"), self, lambda: self._add_web_articles())
        open_btn = QPushButton("Open Dir")
        open_btn.clicked.connect(lambda: self._open_dir(self._inputs_dir_field.text()))
        top.addWidget(extract_btn)
        top.addWidget(self._web_btn)
        top.addStretch()
        top.addWidget(open_btn)
        vbox.addLayout(top)

        self._inputs_tree = DirTree(["*.txt", "*.md", "*.epub"], "Set the Inputs Dir in Settings")
        self._inputs_tree.view.customContextMenuRequested.connect(self._on_inputs_context_menu)
        self._inputs_tree.view.doubleClicked.connect(self._on_inputs_double_clicked)
        vbox.addWidget(self._inputs_tree)

        hint = QLabel("Select files or book folders, then Convert Selected  ·  drop EPUBs, web links or "
                      "text files anywhere")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color: gray; font-size: 10px;")
        vbox.addWidget(hint)
        return w

    def _make_outputs_tab(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        vbox.setContentsMargins(0, 4, 0, 0)
        vbox.setSpacing(4)

        top = QHBoxLayout()
        open_btn = QPushButton("Open Dir")
        open_btn.clicked.connect(lambda: self._open_dir(self._outputs_dir_field.text()))
        top.addStretch()
        top.addWidget(open_btn)
        vbox.addLayout(top)

        self._outputs_tree = DirTree(["*.m4b", "*.m4a", "*.wav", "*.mp3"], "Set the Outputs Dir in Settings")
        self._outputs_tree.view.customContextMenuRequested.connect(self._on_outputs_context_menu)
        self._outputs_tree.view.doubleClicked.connect(
            lambda idx: self._open_file(Path(self._outputs_tree.model.filePath(idx))))
        vbox.addWidget(self._outputs_tree)

        hint = QLabel("Double-click to play")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color: gray; font-size: 10px;")
        vbox.addWidget(hint)
        return w

    # ── Dictionaries tab ──────────────────────────────────────────────────────

    def _make_dictionaries_tab(self) -> QWidget:
        w = QWidget()
        vbox = QVBoxLayout(w)
        vbox.setContentsMargins(0, 4, 0, 0)
        vbox.setSpacing(4)

        top = QHBoxLayout()
        new_btn = QPushButton("New…")
        new_btn.setToolTip("Create an empty dictionary in the Dictionaries Dir")
        new_btn.clicked.connect(self._new_dictionary)
        wordlist_btn = QPushButton("New from Word List…")
        wordlist_btn.setToolTip("Make a dictionary by going through a list of words: listen to each, "
                                "respell the ones that sound wrong")
        wordlist_btn.clicked.connect(lambda: self._word_list(new=True))
        add_words_btn = QPushButton("Add Words…")
        add_words_btn.setToolTip("Go through a list of words and add the ones you respell to the selected "
                                 "dictionary")
        add_words_btn.clicked.connect(lambda: self._word_list(new=False))
        edit_btn = QPushButton("Edit")
        edit_btn.setToolTip("Go through the selected dictionary's entries one at a time: listen, change them, "
                            "Accept or Skip")
        edit_btn.clicked.connect(lambda: self._walk_dictionary(self._selected_dictionary()))
        open_btn = QPushButton("Open Dir")
        open_btn.clicked.connect(lambda: self._open_dir(self._dict_dir_field.text()))
        for b in (new_btn, wordlist_btn, add_words_btn, edit_btn):
            top.addWidget(b)
        top.addStretch()
        top.addWidget(open_btn)
        vbox.addLayout(top)

        self._dict_list = QListWidget()
        self._dict_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._dict_list.customContextMenuRequested.connect(self._on_dict_list_context_menu)
        self._dict_list.itemDoubleClicked.connect(
            lambda item: self._open_dictionary(item.data(Qt.ItemDataRole.UserRole)))
        self._dict_list.currentItemChanged.connect(self._update_entry_status)
        vbox.addWidget(self._dict_list, stretch=1)
        hint = QLabel("Double-click to open in your text editor · ✓ = used for conversions")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet("color: gray; font-size: 10px;")
        vbox.addWidget(hint)

        box = QGroupBox("Build an entry")
        form = QFormLayout(box)
        form.setContentsMargins(6, 4, 6, 6)
        form.setSpacing(4)
        self._entry_word = QLineEdit()
        self._entry_word.setPlaceholderText("the word as written, e.g. Smolin")
        self._entry_sounds = QLineEdit()
        self._entry_sounds.setPlaceholderText("spell it how it sounds, e.g. smoh lin")
        self._entry_sounds.setToolTip("A sounds-like spelling; put the stressed part in CAPITALS, e.g. "
                                      "'fanner uh ZOH ik'. Leave it empty and click Get Phonemes to start "
                                      "from how the word is said now.")
        for f in (self._entry_word, self._entry_sounds):
            f.textEdited.connect(self._on_entry_parts_edited)
        self._entry_line = QLineEdit()
        self._entry_line.setPlaceholderText("word = respelling   or   word = /phonemes/")
        self._entry_line.setToolTip("The line that goes in the dictionary. You can edit it, e.g. to move a "
                                    "stress mark ˈ in the phonemes.")
        self._entry_line.setFont(QFont("Segoe UI", 10))
        self._entry_phonemes_btn = QPushButton("Get Phonemes")
        self._entry_phonemes_btn.setToolTip("Turn the sounds-like spelling (or the word itself) into exact "
                                            "phonemes, which you can then fine-tune")
        self._entry_phonemes_btn.clicked.connect(self._entry_get_phonemes)
        self._entry_sentence = QLineEdit()
        self._entry_sentence.setPlaceholderText("(optional) a sentence using the word, to hear it in context")
        form.addRow("Word:", self._entry_word)
        form.addRow("Sounds like:", self._entry_sounds)
        form.addRow("Entry:", _hbox(self._entry_line, self._entry_phonemes_btn))
        form.addRow("Test with:", self._entry_sentence)

        self._entry_before_btn = QPushButton("▶ Before")
        self._entry_before_btn.setToolTip("How it's said now, without any dictionary")
        self._entry_before_btn.clicked.connect(lambda: self._entry_play(with_entry=False))
        self._entry_after_btn = QPushButton("▶ After")
        self._entry_after_btn.setToolTip("How it's said with this entry")
        self._entry_after_btn.clicked.connect(lambda: self._entry_play(with_entry=True))
        copy_btn = QPushButton("Copy")
        copy_btn.setToolTip("Copy the entry, to paste into a dictionary yourself")
        copy_btn.clicked.connect(self._entry_copy)
        self._entry_add_btn = QPushButton("Add to Dictionary")
        self._entry_add_btn.setToolTip("Add the entry to the selected dictionary (replacing the word's old "
                                       "entry, if it has one)")
        self._entry_add_btn.clicked.connect(self._entry_add)
        form.addRow(_hbox(self._entry_before_btn, self._entry_after_btn, None, copy_btn, self._entry_add_btn))
        self._entry_status = QLabel()
        self._entry_status.setStyleSheet("color: gray; font-size: 10px;")
        self._entry_status.setWordWrap(True)
        form.addRow(self._entry_status)
        vbox.addWidget(box)

        self._dict_watcher = QFileSystemWatcher(self)
        self._dict_watcher.directoryChanged.connect(lambda *_: self._populate_dictionaries())
        return w

    def _populate_dict_list(self):
        """List the Dictionaries Dir's files, keeping the selection; ✓ and a number mark the ones
        in use, in their order of priority."""
        selected = self._selected_dictionary()
        active = self._dictionaries[0] if self._dictionaries else ""
        self._dict_list.blockSignals(True)
        self._dict_list.clear()
        files = self._dict_files()
        files += [p for p in self._dictionaries if not any(Path(p) == Path(f) for f in files)]
        for path in files:
            rank = next((i for i, p in enumerate(self._dictionaries, 1) if Path(p) == Path(path)), 0)
            in_use = rank > 0
            item = QListWidgetItem((f"✓{rank}  " if in_use else "        ") + Path(path).name)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(_native(path))
            if in_use:
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self._dict_list.addItem(item)
            if path == (selected or active):
                self._dict_list.setCurrentItem(item)
        self._dict_list.blockSignals(False)
        folder = self._dict_dir_field.text().strip()
        watched = self._dict_watcher.directories()
        if watched != ([folder] if folder and os.path.isdir(folder) else []):
            if watched:
                self._dict_watcher.removePaths(watched)
            if folder and os.path.isdir(folder):
                self._dict_watcher.addPath(folder)
        self._update_entry_status()

    def _selected_dictionary(self) -> str:
        item = self._dict_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else ""

    def _on_dict_list_context_menu(self, pos):
        item = self._dict_list.itemAt(pos)
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        menu = QMenu(self)
        menu.addAction("Edit…", lambda: self._walk_dictionary(path))
        menu.addAction("Open", lambda: self._open_dictionary(path))
        if any(Path(p) == Path(path) for p in self._dictionaries):
            menu.addAction("Stop Using", lambda: self._set_dictionaries(
                [p for p in self._dictionaries if Path(p) != Path(path)]))
        else:
            menu.addAction("Use for Conversions", lambda: self._use_dictionary(path))
        menu.addAction("Choose Dictionaries…", self._choose_dictionaries)
        menu.addAction("Reveal in Explorer", lambda: self._reveal(Path(path)))
        menu.addSeparator()
        menu.addAction("Delete…", lambda: self._delete_dictionary(path))
        menu.exec(self._dict_list.viewport().mapToGlobal(pos))

    def _delete_dictionary(self, path: str):
        if not self._delete_paths([Path(path)]):
            return
        # If it was in use, stop using it
        self._set_dictionaries([p for p in self._dictionaries if Path(p) != Path(path)])

    def _open_dictionary(self, path: str):
        if not path:
            QMessageBox.information(self, "No Dictionary", "Select a dictionary in the list first.")
        elif not os.path.isfile(path):
            QMessageBox.warning(self, "Dictionary Missing", f"{path} not found.")
        else:
            os.startfile(path)

    def _use_dictionary(self, path: str):
        """Use path too, after (so with less priority than) the ones already in use."""
        if path and not any(Path(p) == Path(path) for p in self._dictionaries):
            self._set_dictionaries(self._dictionaries + [path])

    def _walk_dictionary(self, path: str):
        """Go through a dictionary's own entries in the word list window."""
        if not path:
            QMessageBox.information(self, "No Dictionary", "Select a dictionary in the list first.")
            return
        try:
            has_entries = bool(read_entries(path))
        except (OSError, UnicodeDecodeError) as e:
            QMessageBox.warning(self, "Couldn't Read", f"{Path(path).name}: {e}")
            return
        if not has_entries:
            QMessageBox.information(self, "No Entries", f"{Path(path).name} has no entries yet. "
                                    "Use Add Words… to add some.")
            return
        WordListDialog(self, Path(path).parent, Path(path), edit=True).exec()
        self._update_entry_status()

    def _word_list(self, new: bool):
        folder = self._dict_dir_field.text().strip()
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(self, "No Dictionaries Dir",
                                    "Choose a folder for your dictionaries first (Dictionaries Dir in Settings).")
            self._browse_dict_dir()
            folder = self._dict_dir_field.text().strip()
            if not folder or not os.path.isdir(folder):
                return
        target = None
        if not new:
            target = self._selected_dictionary()
            if not target:
                QMessageBox.information(self, "No Dictionary", "Select the dictionary to add words to.")
                return
            target = Path(target)
        dialog = WordListDialog(self, Path(folder), target)
        dialog.exec()
        if dialog.target is None or not dialog.target.exists():
            return
        self._populate_dictionaries()
        if not self._dictionaries:  # nothing in use yet: use the new one
            self._use_dictionary(str(dialog.target))
        for i in range(self._dict_list.count()):
            if Path(self._dict_list.item(i).data(Qt.ItemDataRole.UserRole)) == dialog.target:
                self._dict_list.setCurrentRow(i)

    def _new_dictionary(self):
        folder = self._dict_dir_field.text().strip()
        if not folder or not os.path.isdir(folder):
            QMessageBox.information(self, "No Dictionaries Dir",
                                    "Choose a folder for your dictionaries first (Dictionaries Dir in Settings).")
            self._browse_dict_dir()
            folder = self._dict_dir_field.text().strip()
            if not folder or not os.path.isdir(folder):
                return
        name, ok = QInputDialog.getText(self, "New Dictionary", "Name (e.g. the book or subject):")
        name = safe_filename(name.strip().removesuffix(".txt"), 80) if ok and name.strip() else ""
        if not name:
            return
        path = Path(folder) / f"{name}.txt"
        if path.exists():
            QMessageBox.warning(self, "Already Exists", f"{path.name} already exists.")
            return
        path.write_text(NEW_DICTIONARY, encoding="utf-8")
        self._populate_dictionaries()
        if not self._dictionaries:  # nothing in use yet: use the new one
            self._use_dictionary(str(path))
        for i in range(self._dict_list.count()):
            if Path(self._dict_list.item(i).data(Qt.ItemDataRole.UserRole)) == path:
                self._dict_list.setCurrentRow(i)
        self._note(f"Created {_native(str(path))}")

    def _on_entry_parts_edited(self, *_):
        word, sounds = self._entry_word.text().strip(), self._entry_sounds.text().strip()
        # Lowercased: CAPITALS only mark stress for Get Phonemes, and "ZOH" might be read as letters
        self._entry_line.setText(f"{word} = {sounds.lower()}" if word and sounds else "")
        self._update_entry_status()

    def _entry_target(self) -> str:
        """The dictionary Add to Dictionary writes to: the selected one, else the first in use."""
        return self._selected_dictionary() or (self._dictionaries[0] if self._dictionaries else "")

    def _update_entry_status(self, *_):
        word, target = self._entry_word.text().strip(), self._entry_target()
        if not target:
            text = "Select a dictionary in the list (or click New…) to add entries to it."
        else:
            text = f"Adds to {Path(target).name}."
            try:
                old = entry_line(target, word) if word and os.path.isfile(target) else None
            except (OSError, UnicodeDecodeError):
                old = None
            if old is not None:
                text += f" It already has: {old.strip()}"
        self._entry_status.setText(text)

    def _entry_test_text(self) -> str:
        return self._entry_sentence.text().strip() or self._entry_word.text().strip()

    def _parsed_entry(self) -> str | None:
        """The Entry line, if it's a valid dictionary line, else None (after saying why)."""
        line = self._entry_line.text().strip()
        word, _, value = line.partition("=")
        if not word.strip() or not value.strip():
            QMessageBox.information(self, "No Entry", "Type a word and how it sounds (or click Get Phonemes) "
                                    "to make an entry like 'Smolin = smoh lin'.")
            return None
        return line

    def _entry_get_phonemes(self):
        word = self._entry_word.text().strip()
        if not word:
            QMessageBox.information(self, "No Word", "Type the word first.")
            return
        source = self._entry_sounds.text().strip() or word
        self.respelling_to_phonemes(source, lambda ps: self._entry_line.setText(f"{word} = /{ps}/"))

    def _entry_play(self, with_entry: bool):
        text = self._entry_test_text()
        if not text:
            QMessageBox.information(self, "No Word", "Type the word (or a test sentence) first.")
            return
        word = self._entry_word.text().strip()
        if word and not re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE):
            self._note(f"(The test sentence doesn't contain '{word}', so the entry won't change it.)")
        line = None
        if with_entry:
            line = self._parsed_entry()
            if line is None:
                return
        self.speak_entry(text, line)

    # Shared with the word list walkthrough

    def respelling_to_phonemes(self, source: str, on_done) -> bool:
        """Turn a respelling (or a word) into one word's phonemes; on_done(phonemes) gets them.

        False if it couldn't start (busy, an Edge voice, missing model files).
        """
        if self._worker is not None:
            return False
        if self._engine() == "edge":
            QMessageBox.information(self, "No Phonemes", "Edge voices don't use phonemes: keep the "
                                    "sounds-like spelling as the entry instead.")
            return False
        self._save_settings()
        if not self._check_model_files():
            return False
        settings = replace(self._tts_settings(), dictionaries=[])

        def run():
            ensure_punkt()
            ps = _respelling_phonemes(make_speaker(settings), source)
            print(f"{source} → /{ps}/")
            return ps
        self._run_worker(run, on_done=lambda ps: ps and on_done(ps))
        return True

    def speak_entry(self, text: str, line: str | None = None) -> bool:
        """Speak text with no dictionary but the one entry line (if given), and play it.

        False if it couldn't start (busy, missing model files).
        """
        if self._worker is not None:
            return False
        settings = replace(self._tts_settings(), dictionaries=[])
        if line:
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            test_dict = PREVIEW_DIR / "entry_test.txt"
            test_dict.write_text(line + "\n", encoding="utf-8")
            settings = replace(settings, dictionaries=[str(test_dict)])
        self._save_settings()
        if not self._check_model_files():
            return False
        key = hashlib.sha1(f"{settings.audio_key()}\n{text}".encode("utf-8")).hexdigest()[:16]
        path = PREVIEW_DIR / f"entry_{key}.wav"
        label = "With entry" if line else "As is"
        show_phonemes = self._engine() != "edge"

        def run():
            ensure_punkt()
            speaker = make_speaker(settings)
            if show_phonemes:
                print(f"{label}: {speaker.phonemes(text)}")
            if not path.exists():  # heard before with these settings
                audio = speaker.speak(text)
                sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
            return path
        self._run_worker(run, on_done=self._play)
        return True

    def _entry_copy(self):
        line = self._parsed_entry()
        if line is not None:
            QApplication.clipboard().setText(line)
            self._note(f"Copied: {line}")

    def _entry_add(self):
        line = self._parsed_entry()
        if line is None:
            return
        target = self._entry_target()
        if not target:
            QMessageBox.information(self, "No Dictionary", "Select a dictionary in the list (or click New…) "
                                    "to add the entry to.")
            return
        word = line.partition("=")[0].strip()
        try:
            old = entry_line(target, word) if os.path.isfile(target) else None
            if old is not None and old.strip() == line:
                self._note(f"{Path(target).name} already has: {line}")
                return
            if old is not None and QMessageBox.question(
                    self, "Replace Entry", f"{Path(target).name} already has:\n\n{old.strip()}\n\n"
                                           f"Replace it with:\n\n{line}") != QMessageBox.StandardButton.Yes:
                return
            set_entry(target, line)
        except (OSError, UnicodeDecodeError, ValueError) as e:
            QMessageBox.warning(self, "Couldn't Add", f"{Path(target).name}: {e}")
            return
        self._note(f"{'Replaced' if old is not None else 'Added'} in {Path(target).name}: {line}")
        self._update_entry_status()

    # ── Right panel ───────────────────────────────────────────────────────────

    def _make_right_panel(self) -> QWidget:
        container = QWidget()
        vbox = QVBoxLayout(container)
        vbox.setContentsMargins(0, 0, 0, 0)
        vbox.setSpacing(2)

        top = QHBoxLayout()
        top.addWidget(QLabel("Console"))
        top.addStretch()
        clear_btn = QPushButton("Clear")
        clear_btn.setFixedWidth(55)
        top.addWidget(clear_btn)
        vbox.addLayout(top)

        self._console_view = QPlainTextEdit()
        self._console_view.setReadOnly(True)
        self._console_view.setMaximumBlockCount(20000)
        self._console_view.setFont(QFont("Consolas", 11))
        self._console_view.setStyleSheet("QPlainTextEdit { background: #1e1e1e; color: #d4d4d4; }")
        clear_btn.clicked.connect(self._console_view.clear)
        vbox.addWidget(self._console_view)
        return container

    # ── Voices ────────────────────────────────────────────────────────────────

    def _populate_voices(self):
        try:
            names = voice_names(self._voices_field.text().strip())
        except Exception:
            names = [self._settings.get("voice") or "af_heart"]
        for combo, allow_none in ((self._voice_combo, False), (self._blend_combo, True)):
            current = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            if allow_none:
                combo.addItem("(none)", "")
            for v in names:
                combo.addItem(_voice_label(v), v)
            if current is not None:
                _select_data(combo, current)
            combo.blockSignals(False)

    def _on_voices_file_changed(self):
        self._populate_voices()
        self._save_settings()

    def _update_blend_ui(self, *_):
        self._blend_spin.setEnabled(bool(self._blend_combo.currentData()))

    def _engine(self) -> str:
        return self._engine_combo.currentData()

    def _on_engine_changed(self, *_):
        self._update_engine_ui()
        self._save_settings()

    def _update_engine_ui(self):
        engine = self._engine()
        edge = engine == "edge"
        self._kokoro_voice_box.setVisible(not edge)
        self._edge_voice_box.setVisible(edge)
        self._provider_box.setVisible(engine == "onnx")
        self._phonemizer_box.setVisible(engine == "onnx")
        self._onnx_pauses_box.setVisible(engine == "onnx")
        self._trim_check.setVisible(engine == "onnx")
        self._speed_spin.setToolTip("Reading speed" if edge else "Reading speed (kokoro-onnx accepts 0.5–2.0)")
        if edge and self._edge_locale_combo.count() == 0:
            self._populate_edge_voices()

    def _populate_edge_voices(self):
        """Fill the Edge language list (fetched once a week, cached otherwise)."""
        try:
            voices = edge_voices()
        except Exception as e:
            self._note(f"Couldn't fetch the Edge voice list (offline?): {e}\n")
            voices = []
        self._edge_voices = voices
        locales = {v["Locale"]: v.get("LocaleName") or v["Locale"] for v in voices}
        saved_locale, saved_voice = self._settings["edge_locale"], self._settings["edge_voice"]
        locales.setdefault(saved_locale, saved_locale)
        if not voices:
            self._edge_voices = [{"ShortName": saved_voice, "Locale": saved_locale, "Gender": ""}]
        combo = self._edge_locale_combo
        combo.blockSignals(True)
        combo.clear()
        for code, name in sorted(locales.items(), key=lambda kv: kv[1]):
            combo.addItem(f"{name} ({code})", code)
        _select_data(combo, saved_locale)
        combo.blockSignals(False)
        self._fill_edge_voice_combo(saved_voice)

    def _fill_edge_voice_combo(self, select: str = ""):
        locale = self._edge_locale_combo.currentData()
        combo = self._edge_voice_combo
        combo.blockSignals(True)
        combo.clear()
        for v in self._edge_voices:
            if v["Locale"] == locale:
                combo.addItem(_edge_voice_label(v), v["ShortName"])
        _select_data(combo, select)
        combo.blockSignals(False)

    def _on_edge_locale_changed(self, *_):
        self._fill_edge_voice_combo()
        self._save_settings()

    # ── Directory helpers ─────────────────────────────────────────────────────

    def _browse_dir(self, field: QLineEdit):
        start = field.text().strip() or os.getcwd()
        chosen = QFileDialog.getExistingDirectory(self, "Select Folder", start)
        if chosen:
            field.setText(_native(chosen))
            self._on_dirs_changed()

    def _browse_file(self, field: QLineEdit, filter_str: str, default: str = ""):
        start = field.text().strip() or default or str(APP_DIR)
        chosen, _ = QFileDialog.getOpenFileName(self, "Select File", start, filter_str)
        if chosen:
            field.setText(_native(chosen))
            if field is self._voices_field:
                self._populate_voices()
            self._save_settings()

    def _on_dirs_changed(self):
        self._save_settings()
        self._inputs_tree.set_root(self._settings["inputs_dir"])
        self._outputs_tree.set_root(self._settings["outputs_dir"])

    def _open_dir(self, d: str):
        if d and os.path.isdir(d):
            os.startfile(d)

    def _open_file(self, path: Path):
        if path.is_file():
            os.startfile(str(path))

    def _reveal(self, path: Path):
        subprocess.Popen(f'explorer /select,"{path}"')

    # ── Inputs tab actions ────────────────────────────────────────────────────

    def _on_inputs_double_clicked(self, idx):
        path = Path(self._inputs_tree.model.filePath(idx))
        if path.suffix.lower() == ".epub":
            self._extract_epubs([path])
        elif path.is_file():
            self._open_file(path)

    def _on_inputs_context_menu(self, pos):
        path = self._inputs_tree.path_at(pos)
        if path is None:
            return
        busy = self._worker is not None
        menu = QMenu(self)
        if path.suffix.lower() == ".epub":
            menu.addAction("Extract…", lambda: self._extract_epubs([path])).setEnabled(not busy)
        else:
            menu.addAction("Convert Selected (add to Queue)", self._start_convert)
        if path.is_file():
            menu.addAction("Open", lambda: self._open_file(path))
        menu.addAction("Reveal in Explorer", lambda: self._reveal(path))
        menu.addSeparator()
        targets = self._tree_targets(self._inputs_tree, path)
        menu.addAction(_delete_label(targets), lambda: self._delete_paths(targets))
        menu.exec(self._inputs_tree.view.viewport().mapToGlobal(pos))

    def _on_outputs_context_menu(self, pos):
        path = self._outputs_tree.path_at(pos)
        if path is None:
            return
        menu = QMenu(self)
        if path.is_file():
            menu.addAction("Play", lambda: self._open_file(path))
        menu.addAction("Reveal in Explorer", lambda: self._reveal(path))
        menu.addSeparator()
        targets = self._tree_targets(self._outputs_tree, path)
        menu.addAction(_delete_label(targets), lambda: self._delete_paths(targets))
        menu.exec(self._outputs_tree.view.viewport().mapToGlobal(pos))

    @staticmethod
    def _tree_targets(tree: "DirTree", clicked: Path) -> list[Path]:
        """What a right-click acts on: the selection if the clicked item is part of it, else that item."""
        selected = tree.selected_paths()
        return selected if clicked in selected else [clicked]

    def _delete_paths(self, paths: list[Path]) -> bool:
        """Move files and folders to the Recycle Bin, after asking. True if anything was deleted."""
        paths = [p for p in paths if p.exists()]
        # A file inside a folder that's also selected goes with the folder
        paths = [p for p in paths if not any(q in p.parents for q in paths)]
        if not paths:
            return False
        names = []
        for p in paths[:10]:
            if p.is_dir():
                n = sum(1 for f in p.rglob("*") if f.is_file())
                names.append(f"📁 {p.name}  ({n} file{'s' if n != 1 else ''})")
            else:
                names.append(p.name)
        if len(paths) > 10:
            names.append(f"…and {len(paths) - 10} more")
        what = "this folder" if paths[0].is_dir() and len(paths) == 1 else \
            "this file" if len(paths) == 1 else f"these {len(paths)} items"
        if QMessageBox.question(self, "Delete", f"Move {what} to the Recycle Bin?\n\n" + "\n".join(names)) \
                != QMessageBox.StandardButton.Yes:
            return False
        failed = [p for p in paths if not QFile.moveToTrash(str(p))]
        if failed:
            QMessageBox.warning(self, "Couldn't Delete", "Couldn't move to the Recycle Bin (in use, or no "
                                "permission?):\n\n" + "\n".join(_native(str(p)) for p in failed))
        done = len(paths) - len(failed)
        if done:
            self._note(f"Moved {done} item{'s' if done != 1 else ''} to the Recycle Bin")
        return done > 0

    # ── EPUB extraction ───────────────────────────────────────────────────────

    def _browse_epub(self):
        start = self._inputs_dir_field.text().strip() or os.getcwd()
        files, _ = QFileDialog.getOpenFileNames(self, "Select EPUB(s)", start, "EPUB (*.epub)")
        if files:
            self._extract_epubs([Path(f) for f in files])

    def _extract_epubs(self, epubs: list[Path]):
        if self._worker is not None:
            return
        inputs_dir = self._inputs_dir_field.text().strip()
        if not inputs_dir or not os.path.isdir(inputs_dir):
            QMessageBox.warning(self, "No Inputs Dir", "Set the Inputs Dir in Settings first.")
            return
        jobs = []
        for epub_path in epubs:
            try:
                title, author = epub_info(epub_path)
            except Exception as e:
                QMessageBox.warning(self, "Can't Read EPUB", f"{epub_path.name}:\n{e}")
                continue
            default = safe_filename(f"{title} - {author}" if author else title)
            dlg = ExtractDialog(epub_path, Path(inputs_dir), default, self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                jobs.append((epub_path, dlg.target()))
        if not jobs:
            return

        def run():
            for epub_path, target in jobs:
                print(f"Extracting {epub_path.name} → {target}")
                extract_epub(epub_path, target)
        self._run_worker(run)

    # ── Web articles ──────────────────────────────────────────────────────────

    def _add_web_articles(self, sources: list[str] | None = None):
        """Fetch each page in turn, letting the user review and save its article.

        Fetching has its own worker, so it works while the queue is converting.
        """
        if self._fetcher is not None:
            return
        inputs_dir = self._inputs_dir_field.text().strip()
        if not inputs_dir or not os.path.isdir(inputs_dir):
            QMessageBox.warning(self, "No Inputs Dir", "Set the Inputs Dir in Settings first.")
            return
        if not sources:
            clip = QApplication.clipboard().text().strip()
            source, ok = QInputDialog.getText(self, "Add Web Article", "Web page address:",
                                              text=clip if re.match(r"^https?://\S+$", clip) else "")
            if not ok or not source.strip():
                return
            sources = [source.strip()]
        self._article_queue = list(sources)
        self._articles_to_convert = []
        self._next_article()

    def _next_article(self):
        if not self._article_queue:
            if self._articles_to_convert:
                paths, self._articles_to_convert = self._articles_to_convert, []
                self._start_convert(paths=paths)
            return
        source = self._article_queue.pop(0)

        def run():
            try:
                return fetch_article(source)
            except Exception as e:
                print(f"[ERROR] {source}: {e}")
                return e
        self._web_btn.setEnabled(False)
        self._fetcher = Worker(run)
        self._fetcher.output.connect(self._append_console)
        self._fetcher.finished.connect(self._on_fetched)
        self._fetcher.error.connect(self._on_fetched)
        self._fetcher_source = source
        self._fetcher.start()

    @Slot()
    def _on_fetched(self, *_):
        result = self._fetcher.value
        self._fetcher.wait()
        self._fetcher = None
        self._web_btn.setEnabled(True)
        self._review_article(self._fetcher_source, result)

    def _review_article(self, source: str, result):
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Couldn't Get the Article", f"{source}\n\n{result}")
        elif result is not None:
            dlg = ArticleDialog(result, Path(self._settings["inputs_dir"]), self)
            if dlg.exec() == QDialog.DialogCode.Accepted:
                try:
                    path = save_article(dlg.article(), dlg.target())
                except OSError as e:
                    QMessageBox.warning(self, "Couldn't Save", str(e))
                else:
                    self._note(f"Saved {path}")
                    if dlg.convert_after:
                        self._articles_to_convert.append(path)
        self._next_article()

    # ── Conversion ────────────────────────────────────────────────────────────

    def _check_model_files(self) -> bool:
        files = [self._model_field.text().strip(), self._voices_field.text().strip()]
        missing = [p for p in self._dictionaries if not os.path.isfile(p)]
        if missing:
            QMessageBox.warning(self, "Dictionary Missing", "Not found:\n" + "\n".join(missing)
                                + "\n\nClick Dictionaries in Settings to choose again.")
            return False
        if self._engine() != "onnx":
            return True
        missing = [p for p in files if not os.path.isfile(p)]
        if missing:
            QMessageBox.warning(self, "Model Files Missing",
                                "Not found:\n" + "\n".join(missing) + "\n\nDownload them from "
                                "https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0")
        return not missing

    def _start_convert(self, *_, paths: list[Path] | None = None):
        """Queue paths, or what's selected in the Inputs tab, with the current settings."""
        self._save_settings()
        outputs_dir = self._settings["outputs_dir"]
        if not outputs_dir or not os.path.isdir(outputs_dir):
            QMessageBox.warning(self, "No Outputs Dir", "Set the Outputs Dir in Settings first.")
            return
        paths = [p for p in (paths or self._inputs_tree.selected_paths())
                 if p.is_dir() or p.suffix.lower() in TEXT_SUFFIXES]
        if not paths:
            QMessageBox.information(self, "Nothing Selected",
                                    "Select .txt/.md files or book folders in the Inputs tab.\n"
                                    "(EPUBs need to be extracted first.)")
            return
        if not self._check_model_files():
            return

        settings = asdict(self._tts_settings())
        added = 0
        for path in paths:
            out_dir, into_folder = self._output_dir_for(path, Path(outputs_dir))
            job = Job(str(path), str(out_dir), settings, self._settings["output_mode"],
                      self._settings["bitrate"], into_folder)
            if self._queue.add(job):
                added += 1
            else:
                self._note(f"{path.name} is already in the queue with these settings")
        if added:
            self._note(f"Added {added} to the queue")
        self._refresh_queue()
        self._start_queue()

    def _output_dir_for(self, path: Path, outputs_dir: Path) -> tuple[Path, bool]:
        """Mirror the source's subfolder of the Inputs dir under the Outputs dir.

        Returns (out_dir, into_folder); into_folder is True for a single file inside a
        book folder, so chapters converted one at a time all land in the same folder.
        """
        inputs_dir = self._settings["inputs_dir"]
        if not inputs_dir:
            return outputs_dir, False
        try:
            rel = path.parent.resolve().relative_to(Path(inputs_dir).resolve())
        except (ValueError, OSError):
            return outputs_dir, False
        return outputs_dir / rel, path.is_file() and rel != Path(".")

    def _sample_dir(self) -> Path | None:
        d = self._sandbox_dir_field.text().strip()
        if d:
            return Path(d)
        outputs = self._outputs_dir_field.text().strip()
        return Path(outputs) / "samples" if outputs else None

    def _update_sample_name(self, *_):
        if self._loading:
            return
        outputs = self._outputs_dir_field.text().strip()
        self._sandbox_dir_field.setPlaceholderText(
            _native(str(Path(outputs) / "samples")) if outputs else "(set the Outputs Dir in Settings)")
        self._collect_settings()
        paragraphs = len(sample_paragraphs(self._sandbox_text.toPlainText()))
        name = f"{sample_stem(self._tts_settings(), paragraphs)}.{self._sandbox_format_combo.currentText()}"
        folder = self._sample_dir()
        # Only the name: a long path label would force the left panel wide
        self._sample_name_label.setText(f"→ {name}")
        self._sample_name_label.setToolTip(_native(str(folder / name)) if folder else "")

    def _start_show_phonemes(self):
        if self._worker is not None:
            return
        self._save_settings()
        text = self._sandbox_text.toPlainText()
        if not sample_paragraphs(text):
            QMessageBox.information(self, "No Text", "Type some text first.")
            return
        if self._engine() == "edge":
            QMessageBox.information(self, "No Phonemes", "Edge voices don't expose phonemes. Use "
                                    "'word = respelling' dictionary entries with them instead.")
            return
        if not self._check_model_files():
            return
        settings = self._tts_settings()

        def run():
            ensure_punkt()
            speaker = make_speaker(settings)
            for para in sample_paragraphs(text):
                print(speaker.phonemes(para))
        self._run_worker(run)

    def _start_listen(self):
        """Speak the Sandbox text in the program without saving it."""
        if self._worker is not None:
            return
        self._save_settings()
        text = self._sandbox_text.toPlainText()
        if not sample_paragraphs(text):
            QMessageBox.information(self, "No Text", "Type some text to play first.")
            return
        if not self._check_model_files():
            return
        settings = self._tts_settings()
        key = hashlib.sha1(f"{settings.audio_key()}\n{text}".encode("utf-8")).hexdigest()[:16]
        path = PREVIEW_DIR / f"sandbox_{key}.wav"
        if path.exists():  # played before with these settings
            self._play(path)
            return

        stop_event = threading.Event()

        def run():
            ensure_punkt()
            try:
                audio = speak_sample(settings, text, stop_event)
            except Stopped:
                print("Stopped.")
                return None
            PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
            sf.write(str(path), audio, SAMPLE_RATE, subtype="PCM_16")
            print(f"Playing {len(audio) / SAMPLE_RATE:.1f}s of audio")
            return path
        self._run_sandbox_worker(run, stop_event)

    def _is_playing(self) -> bool:
        from PySide6.QtMultimedia import QMediaPlayer
        return (self._player is not None
                and self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def _on_playback_changed(self, *_):
        self._update_sandbox_stop()

    def _run_sandbox_worker(self, run, stop_event):
        """Run a Sandbox task the Sandbox's Stop can cancel; plays the file it returns, if any."""
        self._stop_event = stop_event
        self._sandbox_task = True
        self._run_worker(run, on_done=lambda path: path and self._play(path))
        self._update_sandbox_stop()

    def _update_sandbox_stop(self):
        """Show the Sandbox's Stop while a sample is being made or anything is playing."""
        busy = self._sandbox_task and self._worker is not None
        self._sandbox_stop_btn.setVisible(busy or self._is_playing())
        self._sandbox_stop_btn.setEnabled(not (busy and self._stop_event is not None
                                               and self._stop_event.is_set()))

    def _stop_sandbox(self):
        if self._sandbox_task and self._stop_event is not None and not self._stop_event.is_set():
            self._stop_event.set()
            self._note("Stopping after the current paragraph…")
        if self._player is not None:
            self._player.stop()
        self._update_sandbox_stop()

    def _start_sample(self):
        if self._worker is not None:
            return
        self._save_settings()
        text = self._sandbox_text.toPlainText()
        out_dir = self._sample_dir()
        if out_dir is None:
            QMessageBox.warning(self, "No Outputs Dir", "Set the Outputs Dir in Settings (or a Save to folder).")
            return
        if not sample_paragraphs(text):
            QMessageBox.information(self, "No Text", "Type some text to convert first.")
            return
        if not self._check_model_files():
            return
        settings = self._tts_settings()
        fmt, bitrate = self._settings["sandbox_format"], self._settings["bitrate"]
        play = self._settings["sandbox_play"]
        stop_event = threading.Event()

        def run():
            ensure_punkt()
            t = time.time()
            try:
                out = render_sample(settings, text, out_dir, fmt, bitrate, stop_event)
            except Stopped:
                print("Stopped – no sample saved.")
                return None
            print(f"Done in {time.time() - t:.1f}s")
            return out if play else None  # played in the program, so Stop can stop it
        self._run_sandbox_worker(run, stop_event)

    def _stop(self):
        if self._stop_event is not None:
            self._stop_event.set()
            self._queue_wanted = False
            self._note("Stopping after the current paragraph…")

    # ── Queue ─────────────────────────────────────────────────────────────────

    def _start_queue(self):
        """Run the queue now, or as soon as the current task (a sample, an extraction) ends."""
        if self._queue_running or not self._queue.pending():
            return
        if self._worker is not None:
            self._queue_wanted = True
            return
        stop_event = self._stop_event = threading.Event()
        self._queue_running = True

        def done(count):
            self._queue_running = False
            self._refresh_queue()
            # Jobs added just as the last one finished: carry on with them
            if not stop_event.is_set() and self._queue.pending():
                self._start_queue()
            elif count and not stop_event.is_set():
                self._note("Queue finished.")
        self._run_worker(lambda: self._queue.run(stop_event), on_done=done)
        self._refresh_queue()

    # ── Worker management ─────────────────────────────────────────────────────

    def _run_worker(self, func, on_done=None):
        """Run func in the background; on_done(its return value) runs afterwards, unless it fails."""
        self._set_busy(True)
        self._console_view.appendPlainText("")   # blank line before each run
        self._on_done = on_done
        self._worker = Worker(func)
        self._worker.output.connect(self._append_console)
        self._worker.finished.connect(self._on_finished)
        self._worker.error.connect(self._on_error)
        self._worker.start()

    def _note(self, text: str):
        """A message from the GUI itself, on its own line even mid-way through a worker's line."""
        if self._console_view.document().lastBlock().text():
            text = "\n" + text
        self._append_console(text if text.endswith("\n") else text + "\n")

    @Slot(str)
    def _append_console(self, text: str):
        cursor = self._console_view.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self._console_view.setTextCursor(cursor)
        self._console_view.insertPlainText(text)
        self._console_view.ensureCursorVisible()

    @Slot()
    def _on_finished(self):
        value = self._worker.value if self._worker is not None else None
        on_done, self._on_done = self._on_done, None
        self._worker = None
        self._stop_event = None
        self._set_busy(False)
        if on_done is not None:
            on_done(value)
        if self._worker is None and self._queue_wanted:
            self._queue_wanted = False
            self._start_queue()

    @Slot(str)
    def _on_error(self, traceback_text: str):
        self._console_view.appendPlainText(f"\n[ERROR]\n{traceback_text}")
        self._on_done = None
        self._queue_running = False
        self._on_finished()
        self._refresh_queue()

    def _set_busy(self, busy: bool):
        # Convert Selected stays enabled: it only adds to the queue
        for w in (self._sandbox_btn, self._sandbox_listen_btn, self._phonemes_btn, self._extract_btn,
                  self._entry_phonemes_btn, self._entry_before_btn, self._entry_after_btn, *self._preview_btns):
            w.setEnabled(not busy)
        self._stop_btn.setEnabled(busy and self._stop_event is not None)
        if not busy:
            self._sandbox_task = False
        self._update_sandbox_stop()
        self._refresh_queue()

    # ── Window-level drag-and-drop (EPUBs, web links, saved .html pages) ──────

    @staticmethod
    def _dropped(mime) -> tuple[list[Path], list[str], list[Path]]:
        """(EPUBs, web pages, text files and folders) in a drag.

        Web pages are links from a browser, saved .html files, or URLs dropped as text.
        """
        epubs, pages, texts = [], [], []
        for u in mime.urls() if mime.hasUrls() else []:
            local = u.toLocalFile()
            if local.lower().endswith(".epub"):
                epubs.append(Path(local))
            elif local.lower().endswith(HTML_SUFFIXES):
                pages.append(local)
            elif local.lower().endswith(TEXT_SUFFIXES) or (local and os.path.isdir(local)):
                texts.append(Path(local))
            elif u.scheme() in ("http", "https"):
                pages.append(u.toString())
        if not (epubs or pages or texts) and mime.hasText():
            pages = re.findall(r"https?://\S+", mime.text())
        return epubs, pages, texts

    def dragEnterEvent(self, event):
        if any(self._dropped(event.mimeData())):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        self.dragEnterEvent(event)

    def dropEvent(self, event):
        epubs, pages, texts = self._dropped(event.mimeData())
        if epubs or pages or texts:
            event.acceptProposedAction()
        if epubs:
            self._extract_epubs(epubs)
        elif pages:
            self._add_web_articles(list(dict.fromkeys(pages)))
        elif texts:
            self._start_convert(paths=texts)

    # ── Window lifecycle ──────────────────────────────────────────────────────

    def closeEvent(self, event):
        if self._worker is not None:
            if QMessageBox.question(self, "Conversion Running",
                                    "A conversion is running. Stop it and quit?") \
                    != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            if self._stop_event is not None:
                self._stop_event.set()
            self._worker.wait(30000)
        if self._fetcher is not None:
            self._fetcher.wait(15000)
        self._queue.save()
        self._settings["window_geometry"] = self.saveGeometry().toBase64().data().decode("ascii")
        self._save_settings()
        event.accept()


# ── Helpers ───────────────────────────────────────────────────────────────────

class DialogComboBox(QComboBox):
    """Looks like a combo box, but opening it calls open_dialog() instead of showing a list."""

    def __init__(self, open_dialog, parent=None):
        super().__init__(parent)
        self._open_dialog = open_dialog

    def showPopup(self):
        self._open_dialog()


def _delete_label(paths: list[Path]) -> str:
    return "Delete…" if len(paths) == 1 else f"Delete {len(paths)} Items…"


def _fixed_label(text: str, width: int) -> QLabel:
    lbl = QLabel(text)
    lbl.setFixedWidth(width)
    return lbl


def _hbox(*items) -> QWidget:
    """Widgets (and int spacings) in a row, as one widget that can be shown or hidden."""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    for item in items:
        if item is None:
            row.addStretch()
        elif isinstance(item, int):
            row.addSpacing(item)
        else:
            row.addWidget(item)
    return w


_IPA_VOWELS = set("aeiouyɑɐɒæɛɜɪʊʌəɚɝɔøœɘɵɤɯᵻAIOQWY")  # capitals: Misaki diphthongs


def _respelling_phonemes(speaker, respelling: str) -> str:
    """Phonemes for a respelling like 'fanner uh ZOH ik', joined into one word.

    espeak stresses every word of a respelling, so only one stress is kept: on the part in
    CAPITALS if there is one, else on the first part.
    """
    words = respelling.split()
    stressed = next((i for i, wd in enumerate(words) if len(wd) > 1 and wd.isupper()), None)
    ps = speaker.phonemes(" ".join(words).lower()).strip().strip(".,;:!?").strip()
    parts = ps.split()
    if len(parts) < 2:
        return ps
    def unstressed(p):  # an unstressed "uh" is a schwa
        return p.replace("ˈ", "").replace("ˌ", "").replace("ʌ", "ə")

    if stressed is None or len(parts) != len(words):
        # Keep the first part as espeak stressed it, unstress the rest
        return parts[0] + "".join(unstressed(p) for p in parts[1:])
    out = []
    for i, p in enumerate(parts):
        p = p.replace("ˈ", "").replace("ˌ", "") if i == stressed else unstressed(p)
        if i == stressed:
            v = next((j for j, c in enumerate(p) if c in _IPA_VOWELS), 0)
            p = p[:v] + "ˈ" + p[v:]
        out.append(p)
    return "".join(out)


def _edge_voice_label(v: dict) -> str:
    """'en-US-AriaNeural' -> 'Aria  (Female)'."""
    name = v["ShortName"].split("-", 2)[-1].removesuffix("Neural")
    return f"{name}  ({v['Gender']})" if v.get("Gender") else name


def _native(path: str) -> str:
    return QDir.toNativeSeparators(path) if path else path


def _select_data(combo: QComboBox, data):
    idx = combo.findData(data)
    if idx >= 0:
        combo.setCurrentIndex(idx)


def _voice_label(voice: str) -> str:
    lang = LANGUAGE_NAMES.get(voice[:1], (None, "?"))[1]
    gender = {"f": "female", "m": "male"}.get(voice[1:2], "")
    return f"{voice}  ({lang}, {gender})" if gender else f"{voice}  ({lang})"


def _load_settings() -> dict:
    if SETTINGS_PATH.exists():
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if "dictionaries" not in data:  # saved when there could only be one
                data["dictionaries"] = [data["dictionary"]] if data.get("dictionary") else []
            data.pop("dictionary", None)
            return {**DEFAULT_SETTINGS, **data}
        except Exception:
            pass
    return dict(DEFAULT_SETTINGS)


def _write_settings(settings: dict):
    try:
        SETTINGS_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    except Exception:
        pass


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    sys.stdout = sys.stderr = _STDOUT
    app = QApplication(sys.argv)
    apply_theme(_load_settings()["theme"])
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
