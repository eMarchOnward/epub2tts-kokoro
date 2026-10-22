"""Inputs: each source turns something (a file, a folder, an EPUB, a web page) into text or a Book."""

from .epub import epub_info, extract_epub
from .text import BOOK_INFO, COVER_NAMES, TEXT_SUFFIXES, clean_text, load_book, parse_text, text_files
from .web import HTML_SUFFIXES, Article, article_markdown, article_path, fetch_article, save_article
