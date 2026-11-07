import os
import sys
# Automatically enable MPS fallback on Apple Silicon macOS
if sys.platform == 'darwin':
    os.environ['PYTORCH_ENABLE_MPS_FALLBACK'] = '1'
import argparse
import re
import warnings

from bs4 import BeautifulSoup
import ebooklib
from ebooklib import epub
from lxml import etree
import nltk
from PIL import Image
import zipfile


namespaces = {
   "calibre":"http://calibre.kovidgoyal.net/2009/metadata",
   "dc":"http://purl.org/dc/elements/1.1/",
   "dcterms":"http://purl.org/dc/terms/",
   "opf":"http://www.idpf.org/2007/opf",
   "u":"urn:oasis:names:tc:opendocument:xmlns:container",
   "xsi":"http://www.w3.org/2001/XMLSchema-instance",
}

warnings.filterwarnings("ignore", module="ebooklib.epub")

def ensure_punkt():
    try:
        nltk.data.find("tokenizers/punkt")
    except LookupError:
        nltk.download("punkt")
    try:
        nltk.data.find("tokenizers/punkt_tab")
    except LookupError:
        nltk.download("punkt_tab")

def toc_titles(book):
    """{file name: title} from the EPUB's table of contents, first entry per file."""
    titles = {}

    def walk(entries):
        for entry in entries:
            if isinstance(entry, tuple):  # (Section, [children])
                section, children = entry
                if getattr(section, "href", None):
                    titles.setdefault(os.path.basename(section.href.split("#")[0]), section.title)
                walk(children)
            elif getattr(entry, "href", None):
                titles.setdefault(os.path.basename(entry.href.split("#")[0]), entry.title)

    walk(getattr(book, "toc", []) or [])
    return titles


def chap2text_epub(chap, item_id=None, toc=None, item_name=None):
    """
    Extract chapter title and paragraphs from an EPUB chapter.
    
    Args:
        chap: The chapter content (HTML).
        item_id: The ID of the item in the EPUB spine (for fallback naming).
        toc: {file name: title} from toc_titles() (for fallback title extraction).
        item_name: The item's file name in the EPUB, which is what the TOC refers to.
    
    Returns:
        tuple: (chapter_title_text, paragraphs)
    """
    blacklist = [
        "[document]",
        "noscript",
        "header",
        "html",
        "meta",
        "head",
        "input",
        "script",
    ]
    paragraphs = []
    soup = BeautifulSoup(chap, "html.parser")
    # "".join(p.strings) below would run the words either side of a <br> together
    for br in soup.find_all("br"):
        br.replace_with(" ")

    # Step 1: Try to find chapter title in heading tags (<h1>, <h2>, <h3>)
    heading_tags = ['h1', 'h2', 'h3']
    chapter_title_text = None
    for tag in heading_tags:
        heading = soup.find(tag)
        if heading and heading.text.strip():
            chapter_title_text = heading.text.strip()
            print(f"Found title in <{tag}>: '{chapter_title_text}'")
            break

    # Step 2: If no heading found, try elements with common class names
    if not chapter_title_text:
        common_classes = ['chapter', 'chapter-title', 'title', 'heading']
        for class_name in common_classes:
            element = soup.find(class_=class_name)
            if element and element.text.strip():
                chapter_title_text = element.text.strip()
                print(f"Found title in class '{class_name}': '{chapter_title_text}'")
                break

    # Step 3: Fallback to TOC if provided
    if not chapter_title_text and toc:
        for key in filter(None, (item_name, item_id)):
            if os.path.basename(key) in toc:
                chapter_title_text = toc[os.path.basename(key)]
                print(f"Found title in TOC for item '{item_id}': '{chapter_title_text}'")
                break

    # Step 4: Fallback to item ID or generic name
    if not chapter_title_text:
        chapter_title_text = item_id.replace('.xhtml', '').replace('_', ' ').title() if item_id else None
        print(f"No title found, using fallback: '{chapter_title_text}'")

    # Remove footnotes (links with only numbers)
    for a in soup.findAll("a", href=True):
        if not any(char.isalpha() for char in a.text):
            a.extract()

    # Remove superscript numbers (e.g., footnote markers)
    for sup in soup.findAll("sup"):
        if sup.text.isdigit():
            sup.extract()

    # Extract paragraphs: <p>s, plus quotes, list items etc. that hold their text directly
    # (e.g. <blockquote>text</blockquote>), in document order. A block holding <p>s or other
    # blocks is read through those instead, so nothing is read twice.
    blocks = ["p", "blockquote", "li", "dd", "dt", "pre"]
    chapter_paragraphs = [b for b in soup.find_all(blocks) if not b.find(blocks)]
    if not chapter_paragraphs:
        print(f"No <p> tags found in '{chapter_title_text or item_id}'. Trying <div>.")
        # Only the innermost divs, or nested ones would be read more than once
        chapter_paragraphs = [d for d in soup.find_all("div") if not d.find("div")]

    for p in chapter_paragraphs:
        paragraph_text = "".join(p.strings).strip()
        if paragraph_text:
            paragraphs.append(paragraph_text)

    return chapter_title_text, paragraphs

def get_epub_cover(epub_path):
    try:
        with zipfile.ZipFile(epub_path) as z:
            t = etree.fromstring(z.read("META-INF/container.xml"))
            rootfile_path =  t.xpath("/u:container/u:rootfiles/u:rootfile",
                                        namespaces=namespaces)[0].get("full-path")

            t = etree.fromstring(z.read(rootfile_path))
            cover_meta = t.xpath("//opf:metadata/opf:meta[@name='cover']",
                                        namespaces=namespaces)
            if not cover_meta:
                print("No cover image found.")
                return None
            cover_id = cover_meta[0].get("content")

            cover_item = t.xpath("//opf:manifest/opf:item[@id='" + cover_id + "']",
                                            namespaces=namespaces)
            if not cover_item:
                print("No cover image found.")
                return None
            cover_href = cover_item[0].get("href")
            cover_path = os.path.join(os.path.dirname(rootfile_path), cover_href)
            if os.name == 'nt' and '\\' in cover_path:
                cover_path = cover_path.replace("\\", "/")
            return z.open(cover_path)
    except FileNotFoundError:
        print(f"Could not get cover image of {epub_path}")

def export(book, sourcefile):
    book_contents = []
    cover_image = get_epub_cover(sourcefile)
    image_path = None

    if cover_image is not None:
        image = Image.open(cover_image)
        image_filename = sourcefile.replace(".epub", ".png")
        image_path = os.path.join(image_filename)
        image.save(image_path)
        print(f"Cover image saved to {image_path}")

    # Get the table of contents
    toc = toc_titles(book)

    spine_ids = [spine_tuple[0] for spine_tuple in book.spine if spine_tuple[1] == 'yes']
    items = {item.get_id(): item for item in book.get_items() if item.get_type() == ebooklib.ITEM_DOCUMENT}

    for id in spine_ids:
        item = items.get(id)
        if item is None:
            continue
        # Pass item_id and toc to chap2text_epub
        chapter_title, chapter_paragraphs = chap2text_epub(item.get_content(), item_id=id, toc=toc,
                                                           item_name=item.get_name())
        book_contents.append({"title": chapter_title, "paragraphs": chapter_paragraphs})

    outfile = sourcefile.replace(".epub", ".txt")
    check_for_file(outfile)
    print(f"Exporting {sourcefile} to {outfile}")
    author = book.get_metadata("DC", "creator")[0][0]
    booktitle = book.get_metadata("DC", "title")[0][0]

    with open(outfile, "w", encoding='utf-8') as file:
        file.write(f"Title: {booktitle}\n")
        file.write(f"Author: {author}\n\n")
        file.write(f"# Title\n")
        file.write(f"{booktitle}, by {author}\n\n")
        for i, chapter in enumerate(book_contents, start=1):
            if not chapter["paragraphs"] or chapter["paragraphs"] == ['']:
                continue
            else:
                # Use chapter title if available, otherwise fallback to "Part {i}"
                title = chapter["title"] if chapter["title"] else f"Part {i}"
                file.write(f"# {title}\n\n")
                for paragraph in chapter["paragraphs"]:
                    clean = re.sub(r'[\s\n]+', ' ', paragraph)
                    clean = re.sub(r'[“”]', '"', clean)  # Curly double quotes to standard double quotes
                    clean = re.sub(r'[‘’]', "'", clean)  # Curly single quotes to standard single quotes
                    clean = re.sub(r'--', ', ', clean)
                    file.write(f"{clean}\n\n")

    return book_contents

def check_for_file(filename):
    if os.path.isfile(filename):
        print(f"The file '{filename}' already exists.")
        overwrite = input("Do you want to overwrite the file? (y/n): ")
        if overwrite.lower() != 'y':
            print("Exiting without overwriting the file.")
            sys.exit()
        else:
            os.remove(filename)

def conditional_sentence_case(sent):
    # Split the sentence into words
    words = sent.split()
    length = len(words)
    # Iterate through words to check for three consecutive uppercase words
    for i in range(length - 2):
        if words[i].isupper() and words[i+1].isupper() and words[i+2].isupper():
            # Convert the entire sentence to lowercase and capitalize the first letter
            sent = ' '.join(words).lower().capitalize()
            break  # No need to continue checking once a match is found
    return sent

# Kokoro voice names start with a language letter; kokoro-onnx wants espeak language codes
ONNX_LANGS = {
    "a": "en-us",
    "b": "en-gb",
    "e": "es",
    "f": "fr-fr",
    "h": "hi",
    "i": "it",
    "j": "ja",
    "p": "pt-br",
    "z": "cmn",
}

def _default_model_file(name):
    """models/<name> in the repo if it's there, else <name> in the current directory."""
    bundled = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models", name)
    return bundled if os.path.isfile(bundled) else name

class _HelpFormatter(argparse.ArgumentDefaultsHelpFormatter):
    """Show defaults, but not empty ones like None/False."""
    def _get_help_string(self, action):
        if action.default in (None, False, ""):
            return action.help
        return super()._get_help_string(action)

def build_parser():
    from .render import OUTPUT_MODES

    parser = argparse.ArgumentParser(
        prog="epub2tts-kokoro",
        description="Read an epub, text or markdown file to an audiobook using Kokoro TTS",
        formatter_class=_HelpFormatter,
    )
    parser.add_argument("sourcefile", nargs="?",
                        help="EPUB to extract, a .txt/.md file (or folder of them) to read, or a web "
                             "page (URL or saved .html) whose article to read")

    g = parser.add_argument_group("EPUB extraction")
    g.add_argument("--extract", action="store_true",
                   help="extract the EPUB into a folder with one .txt per chapter, instead of a single .txt")
    g.add_argument("--extract-name", metavar="NAME",
                   help="folder name for --extract (default: 'Title - Author')")

    g = parser.add_argument_group("voice")
    g.add_argument("--engine", choices=["torch", "onnx", "edge"], default="onnx",
                   help="torch (kokoro + PyTorch), onnx (kokoro-onnx + ONNX Runtime) or edge "
                        "(Microsoft Edge online voices, needs internet)")
    g.add_argument("--speaker", default="af_heart", help="kokoro voice to use")
    g.add_argument("--edge-voice", default="en-US-EmmaMultilingualNeural", metavar="VOICE",
                   help="Edge voice to use with --engine edge")
    g.add_argument("--pitch", type=int, default=0, metavar="HZ", help="pitch shift in Hz (edge only)")
    g.add_argument("--blend", metavar="VOICE", help="second voice to mix into --speaker")
    g.add_argument("--blend-amount", type=float, default=50, metavar="PCT",
                   help="percentage of --blend to mix in")
    g.add_argument("--lang", choices=sorted(set(ONNX_LANGS.values())),
                   help="language (default: from the first letter of --speaker)")
    g.add_argument("--speed", type=float, default=1.0, help="reading speed (onnx: 0.5-2.0)")
    g.add_argument("--list-voices", action="store_true",
                   help="list the voices in --onnx-voices (or Edge's, with --engine edge) and exit")

    g = parser.add_argument_group("pronunciation")
    g.add_argument("--dictionary", metavar="FILE", action="append",
                   help="pronunciation dictionary: 'word = /phonemes/' or 'word = respelling' per line "
                        "(see dictionary.example.txt). Repeat it to use several, highest priority "
                        "first: a word's entry in an earlier one wins")
    g.add_argument("--phonemes", metavar="TEXT",
                   help="print the phonemes the engine would speak for TEXT ('-' reads stdin) and exit")

    g = parser.add_argument_group("pauses")
    g.add_argument("--sentence-pause", type=float, default=0.25, metavar="SEC",
                   help="extra pause after . ! ? (onnx only)")
    g.add_argument("--clause-pause", type=float, default=0.10, metavar="SEC",
                   help="extra pause after , ; : (onnx only)")
    g.add_argument("--paragraph-pause", type=float, default=0.6, metavar="SEC",
                   help="pause after each paragraph")
    # Older name for --paragraph-pause, in milliseconds
    g.add_argument("--paragraphpause", type=int, metavar="MS", help=argparse.SUPPRESS)
    g.add_argument("--chapter-pause", type=float, default=2.0, metavar="SEC",
                   help="pause at the end of each chapter")
    g.add_argument("--no-trim", action="store_true",
                   help="keep the model's silence between batches (onnx only)")
    g.add_argument("--notitles", action="store_true", help="do not read chapter titles")

    g = parser.add_argument_group("output")
    g.add_argument("--output-mode", choices=list(OUTPUT_MODES), default="m4b",
                   help="; ".join(f"{k} = {v}" for k, v in OUTPUT_MODES.items()))
    g.add_argument("--outdir", metavar="DIR",
                   help="output folder (default: beside the source, or ./samples for --sample)")
    g.add_argument("--bitrate", default="128k", help="AAC bitrate")
    g.add_argument("--cover", metavar="IMAGE",
                   help="cover image (default: cover.png in a book folder, or <name>.png beside a file)")

    g = parser.add_argument_group("sample")
    g.add_argument("--sample", metavar="TEXT",
                   help="speak TEXT ('-' reads stdin) to a file named after the settings, "
                        "e.g. us_adam_spd95_sp25s_cp10s.wav")
    g.add_argument("--format", choices=["wav", "mp3", "m4a"], default="wav", help="--sample file format")

    g = parser.add_argument_group("onnx engine")
    g.add_argument("--onnx-model", default=_default_model_file("kokoro-v1.0.onnx"), metavar="FILE",
                   help="kokoro-onnx model file")
    g.add_argument("--onnx-voices", default=_default_model_file("voices-v1.0.bin"), metavar="FILE",
                   help="kokoro-onnx voices file")
    g.add_argument("--provider", default="",
                   help="ONNX Runtime execution provider, e.g. CUDAExecutionProvider")
    g.add_argument("--phonemizer", choices=["misaki", "espeak"], default="misaki",
                   help="turns English text into phonemes: misaki (what Kokoro was trained with) or "
                        "espeak (default: misaki; other languages always use espeak)")
    return parser

def main():
    from pathlib import Path
    from .engines import edge_voices, phonemize, voice_names
    from .model import safe_filename
    from .render import render_book, render_sample
    from .settings import TtsSettings
    from .sources import HTML_SUFFIXES, epub_info, extract_epub, fetch_article, load_book, save_article

    parser = build_parser()
    args = parser.parse_args()

    if args.list_voices:
        if args.engine == "edge":
            for v in edge_voices():
                print(f"{v['ShortName']:40} {v['Gender']:7} {v.get('LocaleName', v['Locale'])}")
        else:
            for v in voice_names(args.onnx_voices):
                print(v)
        return

    settings = TtsSettings(
        model_path=args.onnx_model,
        voices_path=args.onnx_voices,
        engine=args.engine,
        voice=args.speaker,
        edge_voice=args.edge_voice,
        edge_pitch=args.pitch,
        blend_voice=args.blend or "",
        blend_amount=args.blend_amount / 100,
        lang=args.lang or "",
        speed=args.speed,
        sentence_pause=args.sentence_pause,
        clause_pause=args.clause_pause,
        trim=not args.no_trim,
        paragraph_pause=args.paragraphpause / 1000 if args.paragraphpause is not None else args.paragraph_pause,
        chapter_pause=args.chapter_pause,
        read_titles=not args.notitles,
        provider=args.provider,
        phonemizer=args.phonemizer,
        dictionaries=args.dictionary or [],
    )
    if settings.engine != "edge" and settings.lang == "" and settings.voice[:1] not in ONNX_LANGS:
        parser.error(f"can't tell the language of speaker '{settings.voice}', use --lang")

    for path in settings.dictionaries:
        if not os.path.isfile(path):
            parser.error(f"dictionary {path} not found")

    if args.phonemes is not None:
        if args.engine == "edge":
            parser.error("--phonemes needs a kokoro engine (onnx or torch)")
        ensure_punkt()
        print(phonemize(settings, sys.stdin.read() if args.phonemes == "-" else args.phonemes))
        return

    if args.sample is not None:
        text = sys.stdin.read() if args.sample == "-" else args.sample
        ensure_punkt()
        render_sample(settings, text, Path(args.outdir or "samples"), args.format, args.bitrate)
        return

    if not args.sourcefile:
        parser.error("sourcefile is required (unless using --sample or --list-voices)")
    source = Path(args.sourcefile)
    if re.match(r"^https?://", args.sourcefile, re.IGNORECASE) or source.suffix.lower() in HTML_SUFFIXES:
        # A web page: save its article as a .md beside the audio, then read that
        article = fetch_article(args.sourcefile)
        out_dir = Path(args.outdir or ".")
        name = f"{article.date} {article.title}" if article.date else article.title
        source = save_article(article, out_dir / f"{safe_filename(name, 110)}.md")
    if not source.exists():
        parser.error(f"{source} not found")

    if source.suffix.lower() == ".epub":
        if args.extract:
            title, author = epub_info(source)
            name = args.extract_name or safe_filename(f"{title} - {author}" if author else title)
            extract_epub(source, Path(args.outdir or source.parent) / name)
        else:
            export(epub.read_epub(str(source)), str(source))
        return

    ensure_punkt()
    book = load_book(source)
    if args.cover:
        if os.path.isfile(args.cover):
            book.cover = Path(args.cover)
        else:
            print(f"Cover image {args.cover} not found")
    render_book(book, settings, Path(args.outdir or source.parent), args.output_mode, args.bitrate)

if __name__ == "__main__":
    main()
