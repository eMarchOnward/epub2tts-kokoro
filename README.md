> epub2tts-kokoro is a free and open source python app to easily create a full-featured audiobook from an epub or text file using realistic text-to-speech using [Kokoro](https://github.com/hexgrad/kokoro).

## 🚀 Features

- [x] Creates standard format M4B audiobook file
- [x] Automatic chapter break detection
- [x] Embeds cover art if specified
- [x] Resumes where it left off if interrupted
- [x] NOTE: epub file must be DRM-free


## 📖 Usage
<details>
<summary> Usage instructions</summary>

*NOTE:* If you want to specify where NLTK tokenizer will be stored (about 50mb), use an environment variable: `export NLTK_DATA="your/path/to/nltk_data"`

## 🐋 Docker (Recommended)

The included `start.sh` script automatically detects your hardware (Nvidia, AMD, MacOS, or CPU) and builds/runs the appropriate container.

```bash
# Make the script executable (only needed once)
chmod +x start.sh

# Run epub2tts-kokoro
./start.sh <arguments>
```

**Examples:**

```bash
# Parse epub
./start.sh mybook.epub

# Read text to audiobook with specific speaker
./start.sh mybook.txt --cover mybook.png --speaker af_heart
```

The script manages volume mounts for the current directory and HuggingFace cache automatically. It supports both `docker` and `podman`.

## OPTIONAL - activate the virutal environment if using
1. `source .venv/bin/activate`

## FIRST - extract epub contents to text and cover image to png:
1. `epub2tts-kokoro mybook.epub`
2. **edit mybook.txt**, replacing `# Part 1` etc with desired chapter names, and removing front matter like table of contents and anything else you do not want read. **Note:** First two lines can be Title: and Author: to use that in audiobook metadata.

## Read text to audiobook:

* `epub2tts-kokoro mybook.txt --cover mybook.png`
* Optional: specify a speaker with `--speaker <speaker>`. [Check here for available voices](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md), default speaker is `af_heart` if `--speaker` is not specified. You can also generate speaker samples by running the script `python gen_samples.py`


## All options
Run `epub2tts-kokoro --help` for the full list with defaults. The source can be an `.epub`, a `.txt`/`.md` file, a folder of `.txt`/`.md` files (one book, files read in name order), or a web page (a URL or a saved `.html` file), whose article is saved as a `.md` in `--outdir` and then read.

* `--extract` / `--extract-name NAME` - extract an EPUB into a `Title - Author` folder with one `.txt` per chapter, instead of a single `.txt`
* `--engine onnx|torch|edge` - TTS engine (default: onnx, which uses [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) and ONNX Runtime; torch uses kokoro + PyTorch; edge uses Microsoft Edge's online voices through [edge-tts](https://github.com/rany2/edge-tts) and needs internet)
* `--edge-voice VOICE`, `--pitch HZ` - Edge voice (e.g. `en-GB-RyanNeural`; `--engine edge --list-voices` lists them) and pitch shift
* `--speaker VOICE`, `--blend VOICE`, `--blend-amount PCT` - voice, optionally mixed with a second voice
* `--lang CODE` - language (default: from the first letter of the speaker), `--speed N` - reading speed
* `--sentence-pause SEC`, `--clause-pause SEC`, `--no-trim` - ONNX engine only
* `--paragraph-pause SEC`, `--chapter-pause SEC`, `--notitles`
* `--output-mode m4b|chapters|single` - M4B with chapters, one `.m4a` per chapter, or a single `.m4a`
* `--outdir DIR`, `--bitrate 128k`, `--cover IMAGE`
* `--sample TEXT` (`-` reads stdin) with `--format wav|mp3|m4a` - speak a short text to a file named after the settings, e.g. `us_adam_spd95_sp25s_cp10s.wav`, in `./samples` by default
* `--onnx-model FILE`, `--onnx-voices FILE`, `--provider NAME`, `--list-voices`

* `--dictionary FILE` - pronunciation dictionary (below); repeat it to use several, most important first (a word's entry in an earlier one wins), `--phonemes TEXT` - print the phonemes the engine would speak and exit

### Pronunciation dictionary
For scientific or foreign terms, give `--dictionary FILE` (or **Dictionaries** in the GUI, where you can tick several and put them in order) a text file with one entry per line:
```
Archaeopteryx = /ˌɑɹkiˈɑptəɹɪks/   # exact phonemes
Nguyen = win                       # sounds-like respelling
```
Matching is whole-word and case-insensitive. Write phonemes as standard IPA: stress marks are moved to just before their vowel (Kokoro reads `/ˈɡoʊldbɑːx/` as "a-Goldbach"), an English `r` becomes `ɹ`, and syllable dots and tie bars are dropped. Phoneme entries are injected into Misaki as `[word](/phonemes/)` (in Misaki's notation) for English voices, and spliced into the espeak-ng phonemes otherwise; respellings work with both. Use `--phonemes "text"` (or **Show Phonemes** in the Sandbox) to see what the engine says now, then copy and fix it. See `dictionary.example.txt`.

### Text clean-up
Extracting an EPUB writes text that is already rewritten for reading aloud, so you can check and edit it in the `.txt` files; the same clean-up runs again when a `.txt`/`.md` is converted (it's English-only, and running it twice changes nothing):
* Footnote markers (`constants.*`, `†`, superscript digits), numbered citations (`[284]`) and leading bullets (`· This idea…`) are removed
* Symbols are spelled out: `π` → pi, `70°C` → 70 degrees Celsius, `10²` → 10 squared, `10⁶` → 10 to the power of 6, `7 μm` → 7 micrometres, `±`, `≈`, `×`, `½`, …
* Cladogram formulae: `{{humans + {chimpanzees + bonobos}} + gorillas}` → humans, plus chimpanzees and bonobos, plus gorillas
* Abbreviations: Mr./Dr./St. (before a name), e.g., i.e., etc., et al., vs., and c./p./pp./No./Fig. before a number
* Ranges: `12-15` → 12 to 15; Roman numerals after Chapter/Part/Book/Act etc. and in titles: `Chapter XIV` → Chapter 14
* ALL-CAPS titles are title-cased; a short ALL-CAPS first line is used as the chapter title when the EPUB has no proper heading, and a title-only page is merged into the next chapter
* Leftover HTML/Markdown, soft hyphens, `http://`/`www.` prefixes and stray spaces are removed

With the onnx engine (espeak-ng doesn't normalise numbers, and Misaki reads `10:30` as "ten: thirty"), years, decimals, money and times are also spoken properly at conversion time: `1859` → eighteen fifty-nine, `the 1990s`, `3.14` → three point one four, `$5.99` → five dollars and ninety-nine cents, `10:30`.

### Using the ONNX engine
1. Download `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the [kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0) into `models/` (a smaller `kokoro-v1.0.int8.onnx` is also available)
2. `epub2tts-kokoro mybook.txt` (ONNX is the default engine; add `--engine torch` for PyTorch)

Use `--provider` to pick an ONNX Runtime execution provider (e.g. `DmlExecutionProvider` with `onnxruntime-directml` installed).

English text is turned into phonemes with [Misaki](https://github.com/hexgrad/misaki), the phonemizer Kokoro was trained with (it handles homographs like read/read and writes sounds in the model's own notation); other languages use espeak-ng. `--phonemizer espeak` uses espeak-ng for English too, as older versions did.

## Deactivate virtual environment
`deactivate`
</details>

## 🖥️ GUI (Windows)

1. `uv sync --extra gui`
2. Put `kokoro-v1.0.onnx` and `voices-v1.0.bin` in `models/` ([download](https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0))
3. Run `.\epub2tts_gui.ps1` (or `uv run epub2tts_gui.py`)

- Set the Inputs and Outputs dirs in **Settings**.
- **Engine** picks Kokoro (local, ONNX or PyTorch) or Microsoft Edge's online voices (pick a language, then a voice). **▶** next to the voice plays a short preview.
- Drop EPUBs, web links, `.html` pages, `.txt`/`.md` files or book folders anywhere on the window. Light/Dark/System theme is next to **Help**.
- Drop an EPUB on the window (or use **Extract EPUB…**) to extract it into `Inputs/<Title - Author>/` as one `.txt` per chapter, plus `cover.png` and `book.json`. Delete or edit chapter files before converting.
- Drop links from your browser on the window (or use **Add Web Article…**, Ctrl+L) to save a page's main text, without menus, ads or comments, as `Inputs/Web/<site>/<date> <title>.md`. Review and edit it first, then **Save** or **Save & Convert**. For pages that block downloads, save them from the browser and drop the `.html` file.
- Click **Help** (or press F1) for a full guide, including how to write a pronunciation dictionary.
- Use the **Sandbox** tab to try settings on a short text: **▶ Play** speaks it without saving, **Convert Sample** saves it to `Outputs/samples` named after the settings.
- Put pronunciation dictionaries (`.txt`) in the **Dictionaries Dir** and click **Dictionaries** to tick the ones to use and put them in order, most important first (a word's entry in an earlier one wins). The **Dictionaries** tab lists them (double-click to open in your text editor; **Edit** walks through a dictionary's entries to listen to and change them), creates new ones, and builds entries: type a word and how it sounds (`fanner uh ZOH ik`), hear it before and after, turn it into phonemes, and add it to a dictionary. **New from Word List…** / **Add Words…** walk through a list of words: play each one, respell and **Accept** the ones that sound wrong, **Skip** the rest; only accepted words are added.
- Select `.txt`/`.md` files or book folders in the **Inputs** tab and click **Convert Selected**. `#` headings become chapters; Markdown syntax is stripped.
- **Preset** saves the engine, model, voice, speed and pause settings under a name, to bring them back with one pick.
- **Output** can be an M4B audiobook with chapters, one `.m4a` per chapter, or a single `.m4a`.
- Subfolders of Inputs are mirrored in Outputs, so chapter files from a book folder converted one at a time all end up in `Outputs/<book folder>/`, tagged with the book's title, author, cover and track number.
- **Convert Selected** adds to the **Queue** tab and starts it. Each job keeps the settings it was added with (queue the same book with two voices); jobs can be reordered, retried and removed, and waiting jobs survive a restart.
- **Stop** finishes the current paragraph; **Start** in the Queue tab resumes from the last finished chapter.

## 🐞 Reporting bugs
<details>
<summary>How to report bugs/issues</summary>

Thank you in advance for reporting any bugs/issues you encounter! If you are having issues, first please [search existing issues](https://github.com/aedocw/epub2tts-kokoro/issues) to see if anyone else has run into something similar previously.

If you've found something new, please open an issue and be sure to include:
1. The full command you executed
2. The platform (Linux, Windows, OSX, Docker)
3. Your Python version if not using Docker

</details>

## 🗒️ Release notes
<details>
<summary>Release notes </summary>

* 20250224: Changed to read individual setences rather than entire paragraph, for reading speed consistency
* 20250221: Added `--notitles` option
* 20250216: Initial release

</details>

## 📦 Install

Required Python version is 3.11.

*NOTE:* If you want to specify where NLTK tokenizer will be stored (about 50mb), use an environment variable: `export NLTK_DATA="your/path/to/nltk_data"`

<details>
<summary>MAC INSTALLATION</summary>

This installation requires Python < 3.12 and [Homebrew](https://brew.sh/) (I use homebrew to install espeak, [pyenv](https://stackoverflow.com/questions/36968425/how-can-i-install-multiple-versions-of-python-on-latest-os-x-and-use-them-in-par) and ffmpeg).

```
#install dependencies
brew install espeak pyenv ffmpeg
#install epub2tts-kokoro
git clone https://github.com/aedocw/epub2tts-kokoro
cd epub2tts-kokoro
pyenv install 3.11
pyenv local 3.11
#OPTIONAL - install this in a virtual environment
python -m venv .venv && source .venv/bin/activate
pip install .
```
</details>

<details>
<summary>LINUX INSTALLATION</summary>

These instructions are for Ubuntu 24.04.1 LTS and 22.04  (20.04 showed some depedency issues), but should work (with appropriate package installer mods) for just about any distro. Ensure you have `ffmpeg` installed before use.

```
#install dependencies
sudo apt install espeak-ng ffmpeg python3-venv
#clone the repo
git clone https://github.com/aedocw/epub2tts-kokoro
cd epub2tts-kokoro
#OPTIONAL - install this in a virtual environment
python3 -m venv .venv && source .venv/bin/activate
pip install .
```

</details>

<details>
<summary>WINDOWS INSTALLATION</summary>

Running epub2tts in WSL2 with Ubuntu 22 is the easiest approach, but these steps should work for running directly in windows.

(TBD)

</details>


## Updating

<details>
<summary>UPDATING YOUR INSTALLATION</summary>

1. cd to repo directory
2. `git pull`
3. Activate virtual environment you installed epub2tts in if you installed in a virtual environment using "source .venv/bin/activate"
4. `pip install . --upgrade`
</details>


## Author

👤 **Christopher Aedo**

- Website: [aedo.dev](https://aedo.dev)
- GitHub: [@aedocw](https://github.com/aedocw)
- LinkedIn: [@aedo](https://linkedin.com/in/aedo)

👥 **Contributors**

[![Contributors](https://contrib.rocks/image?repo=aedocw/epub2tts-kokoro)](https://github.com/aedocw/epub2tts-kokoro/graphs/contributors)

## 🤝 Contributing

Contributions, issues and feature requests are welcome!\
Feel free to check the [issues page](https://github.com/aedocw/epub2tts-kokoro/issues) or [discussions page](https://github.com/aedocw/epub2tts-kokoro/discussions).

## Show your support

Give a ⭐️ if this project helped you!
