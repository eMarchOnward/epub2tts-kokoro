"""EPUB -> folder of per-chapter .txt files (plus cover and book.json), read by sources.text."""

import json
import re
from pathlib import Path

from ..epub2tts_kokoro import chap2text_epub, get_epub_cover, toc_titles
from ..model import safe_filename
from ..textnorm import looks_like_heading, normalize_title
from .text import BOOK_INFO, clean_text


def epub_info(epub_path: Path) -> tuple[str, str]:
    from ebooklib import epub
    book = epub.read_epub(str(epub_path))
    title = book.get_metadata("DC", "title")
    author = book.get_metadata("DC", "creator")
    return (title[0][0] if title else Path(epub_path).stem,
            author[0][0] if author else "")


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.casefold())


def _same_words(a: str, b: str) -> bool:
    return _words(a) == _words(b)


def _contains_words(longer: str, shorter: str) -> bool:
    """Whether shorter's words end longer's ('RENDEZVOUS 1: CHIMPANZEES', 'CHIMPANZEES')."""
    a, b = _words(longer), _words(shorter)
    return bool(b) and a[-len(b):] == b


def extract_epub(epub_path: Path, out_dir: Path) -> list[Path]:
    """Write each EPUB chapter to out_dir as 'NN Title.txt', plus cover and book.json."""
    import ebooklib
    from ebooklib import epub
    from PIL import Image

    epub_path, out_dir = Path(epub_path), Path(out_dir)
    book = epub.read_epub(str(epub_path))
    title, author = epub_info(epub_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / BOOK_INFO).write_text(json.dumps({"title": title, "author": author}, indent=2),
                                     encoding="utf-8")

    cover = get_epub_cover(str(epub_path))
    if cover is not None:
        Image.open(cover).save(out_dir / "cover.png")
        print("Saved cover.png")

    toc = toc_titles(book)
    items = {item.get_id(): item for item in book.get_items() if item.get_type() == ebooklib.ITEM_DOCUMENT}
    chapters = []
    carried = ""  # the title of a page that had nothing but its title
    for item_id, linear in book.spine:
        item = items.get(item_id)
        if item is None or linear != "yes":
            continue
        ch_title, paragraphs = chap2text_epub(item.get_content(), item_id=item_id, toc=toc,
                                              item_name=item.get_name())
        ch_title = normalize_title(clean_text(ch_title or ""))
        # chap2text_epub's last resort; not a real title
        fallback = normalize_title(item_id.replace(".xhtml", "").replace("_", " ").title())
        if ch_title == fallback:
            ch_title = ""
        paragraphs = [clean_text(p) for p in paragraphs]
        paragraphs = [p for p in paragraphs if p]
        if paragraphs and looks_like_heading(paragraphs[0]):
            # A heading styled as a <p>: use it when there's no real title, or when it's a
            # fuller version of the TOC's ('RENDEZVOUS 1: CHIMPANZEES' vs 'CHIMPANZEES')
            heading = normalize_title(paragraphs[0])
            if not ch_title or _contains_words(heading, ch_title):
                ch_title = heading
        # Books that style the title as a <p> would otherwise have it read twice
        if paragraphs and ch_title and _same_words(paragraphs[0], ch_title):
            paragraphs.pop(0)
        if not paragraphs:
            if ch_title:
                carried = f"{carried}. {ch_title}" if carried else ch_title
            continue
        if carried:
            ch_title = f"{carried}. {ch_title}" if ch_title else carried
            carried = ""
        chapters.append((ch_title or fallback or f"Part {len(chapters) + 1}", paragraphs))

    width = max(2, len(str(len(chapters))))
    written = []
    for i, (ch_title, paragraphs) in enumerate(chapters, start=1):
        f = out_dir / f"{i:0{width}d} {safe_filename(ch_title, 80)}.txt"
        f.write_text(f"# {ch_title}\n\n" + "\n\n".join(paragraphs) + "\n", encoding="utf-8")
        written.append(f)
    print(f"Extracted {len(written)} chapters from '{title}' to {out_dir}")
    return written
