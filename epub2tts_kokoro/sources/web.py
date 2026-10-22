"""Web page (URL or saved .html) -> the article's main text, as a .md file for the Inputs dir.

trafilatura finds the main content and drops menus, ads, comments and footers (readability, the
algorithm behind Firefox's Reader View, steps in when trafilatura stops partway through an
article); what's left is tidied for reading aloud and written as 'Title:'/'Author:' headers plus '# Title' and one
paragraph per block, so sources.text reads it like any other file.
"""

import io
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from ..model import safe_filename

WEB_FOLDER = "Web"
HTML_SUFFIXES = (".html", ".htm")
MIN_ARTICLE_CHARS = 300

# Short lines that are page furniture rather than article text
_JUNK_LINE = re.compile(
    r"^(advertisement|sponsored( content)?|subscribe\b.*|sign up\b.*|read more\b.*|"
    r"related( articles| stories| content)?:?|share( this)?( article| story)?:?|follow us\b.*|"
    r"(image|photo(graph)?|illustration|credit)s?:.*|getty images|listen to this article.*|"
    r"\d+[- ]min(ute)? read|skip to (main )?content|advert(isement)?|continue reading.*|\[edit\])$",
    re.IGNORECASE)
# Headings of end matter: everything from here on is dropped
_END_MATTER = re.compile(r"^(references|notes|footnotes|citations|sources|bibliography|further reading|"
                         r"external links|see also|related (articles|stories|reading))\.?$", re.IGNORECASE)
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
_SUP = re.compile(r"<sup>.*?</sup>", re.IGNORECASE | re.DOTALL)
# A pronunciation opening a parenthesis: Wikipedia's '(/ˌɑːrkiˈɒptərɪks/ ; lit. …'
_IPA = re.compile(r"\(\s*/[^/()]*/\s*;?\s*")
_HEADING = re.compile(r"^#{1,6}\s+(.*?)\s*#*$")
_LIST_ITEM = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_TITLE_SEPARATORS = re.compile(r"\s+[-|–—·:]\s+")
# Prefer readability's text when it's this much longer than trafilatura's
_READABILITY_MARGIN = 1.25
_TRAILING_LIST = 8  # list items in a row at the end of the text that are dropped


@dataclass
class Article:
    url: str
    title: str
    author: str
    date: str       # YYYY-MM-DD, or "" when the page doesn't say
    site: str
    text: str       # paragraphs separated by blank lines
    cover: bytes | None = None  # the page's preview image (og:image), if any


def _download(url: str) -> bytes:
    import trafilatura
    response = trafilatura.fetch_response(url)
    if response is None:
        raise ConnectionError(f"Couldn't reach {url} (offline, or the address is wrong?)")
    if response.status >= 400:
        hint = ""
        if response.status in (401, 403, 429, 451):
            hint = ("\nThe site blocks automated downloads. Open the page in your browser, save it "
                    "with Ctrl+S (Web Page, HTML only) and add the .html file instead.")
        raise ConnectionError(f"{url} returned HTTP {response.status}{hint}")
    return response.data


def _clean_title(title: str, site: str, host: str) -> str:
    """'Archaeopteryx - Wikipedia' -> 'Archaeopteryx' (drop a trailing site name)."""
    parts = _TITLE_SEPARATORS.split(title)
    names = {n.casefold() for n in (site, host.split(".")[0]) if n}
    if len(parts) > 1 and len(parts[-1].split()) <= 4 and any(
            n in parts[-1].casefold() or parts[-1].casefold() in n for n in names):
        parts = parts[:-1]
    return " - ".join(parts).strip()


def _site_name(sitename: str, host: str) -> str:
    """The page's site name, unless it's the owner's ('Wikimedia Foundation, Inc' on wikipedia.org)."""
    base = host.split(".")[0]
    squashed = re.sub(r"\W", "", sitename).casefold()
    if sitename and (not base or base.casefold() in squashed or squashed in host.casefold()):
        return sitename
    return host or sitename


def _clean_body(markdown: str, title: str) -> str:
    text = _MD_ESCAPE.sub(r"\1", _SUP.sub("", markdown))
    text = _IPA.sub("(", text)
    paragraphs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or (len(line) <= 60 and _JUNK_LINE.match(line.strip("*_ "))):
            continue
        if m := _HEADING.match(line):
            if len(paragraphs) >= 3 and _END_MATTER.match(m.group(1).strip("*_ ")):
                break
            # Subheadings are read as short paragraphs, so an article stays one chapter
            line = m.group(1)
            if line and line[-1] not in ".!?:":
                line += "."
        paragraphs.append(line)
    if paragraphs and re.sub(r"[*_]", "", paragraphs[0]).rstrip(".").casefold() == title.casefold():
        paragraphs.pop(0)
    # A long list at the very end is references or links, even without a heading saying so
    tail = len(paragraphs)
    while tail and _LIST_ITEM.match(paragraphs[tail - 1]):
        tail -= 1
    if len(paragraphs) - tail >= _TRAILING_LIST and tail >= 3:
        paragraphs = paragraphs[:tail]
    return "\n\n".join(paragraphs)


def _readability(html) -> str:
    """The main text according to readability, as the same simple markdown trafilatura gives."""
    from bs4 import BeautifulSoup
    from readability import Document
    soup = BeautifulSoup(Document(html).summary(html_partial=True), "lxml")
    blocks = []
    for el in soup.find_all(["p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "pre"]):
        if el.find_parent(["p", "li", "blockquote"]):
            continue  # already part of an outer block
        text = re.sub(r"\s+", " ", el.get_text(" ")).strip()
        if text:
            prefix = {"li": "- "}.get(el.name, "## " if el.name[0] == "h" else "")
            blocks.append(prefix + text)
    return "\n\n".join(blocks)


def _extract(html, url: str) -> str:
    """The main text as markdown, from whichever extractor got the whole article."""
    import trafilatura
    options = dict(url=url, output_format="markdown", include_comments=False, include_images=False,
                   include_links=False, include_tables=False)
    # Default mode beats favor_precision/favor_recall on essays laid out with <br>s (paulgraham.com)
    text = trafilatura.extract(html, **options) or ""
    if len(text) < MIN_ARTICLE_CHARS:
        recall = trafilatura.extract(html, favor_recall=True, **options) or ""
        text = max(text, recall, key=len)
    try:
        other = _readability(html)
    except Exception:
        other = ""
    if len(other.split()) > len(text.split()) * _READABILITY_MARGIN:
        return other
    return text


def _cover(image_url: str | None) -> bytes | None:
    """The preview image as JPEG bytes, or None (covers are a nicety, never an error)."""
    if not image_url:
        return None
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(_download(image_url))).convert("RGB")
        img.thumbnail((1400, 1400))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:
        return None


def fetch_article(source: str) -> Article:
    """Download (or read, for a saved .html file) a page and pull out its article."""
    import trafilatura
    from trafilatura.utils import decode_file
    source = source.strip()
    path = Path(source)
    if path.suffix.lower() in HTML_SUFFIXES and path.is_file():
        html, url = path.read_bytes(), ""
    else:
        url = source if re.match(r"^https?://", source, re.IGNORECASE) else f"https://{source}"
        print(f"Downloading {url}")
        html = _download(url)
    html = decode_file(html)  # readability needs text, not bytes
    text = _extract(html, url)
    if len(text) < MIN_ARTICLE_CHARS:
        raise ValueError("No article text found on that page. It may be built by JavaScript or be "
                         "behind a login; try saving it from your browser and adding the .html file.")
    meta = trafilatura.extract_metadata(html, default_url=url or None)
    host = (meta.hostname if meta and meta.hostname else urlparse(url).hostname or "").removeprefix("www.")
    site = _site_name(meta.sitename if meta and meta.sitename else "", host) or path.stem
    title = _clean_title((meta.title if meta and meta.title else "") or path.stem or host, site, host)
    author = (meta.author or "") if meta else ""
    date = (meta.date or "") if meta else ""
    body = _clean_body(text, title)
    cover = _cover(meta.image if meta else None) if url else None
    print(f"Found '{title}' ({len(body.split())} words)")
    return Article(url or str(path), title, author, date, site, body, cover)


def article_path(article: Article, inputs_dir: Path) -> Path:
    """Inputs/Web/<site>/<date> <title>.md"""
    name = f"{article.date} {article.title}" if article.date else article.title
    return Path(inputs_dir) / WEB_FOLDER / safe_filename(article.site, 60) / f"{safe_filename(name, 110)}.md"


def article_markdown(article: Article) -> str:
    header = [f"Title: {article.title}"]
    if article.author:
        header.append(f"Author: {article.author}")
    # A tag on its own is dropped as unspeakable when the file is read
    header.append(f"<!-- Source: {article.url} -->")
    return "\n".join(header) + f"\n\n# {article.title}\n\n{article.text.strip()}\n"


def save_article(article: Article, path: Path) -> Path:
    """Write the .md (and <name>.jpg cover beside it, which load_book picks up)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(article_markdown(article), encoding="utf-8")
    if article.cover:
        path.with_suffix(".jpg").write_bytes(article.cover)
    print(f"Saved {path}")
    return path
