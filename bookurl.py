#! /usr/bin/env python3

# Copyright (C) 2026 Read Etexts contributors
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.

"""Turn catalog paths from bookcatalog.txt into download URLs.

No GTK imports, so this module can be unit tested on its own.

Project Gutenberg (US) entries look like /1/3/4/1342/1342; the last
segment is the book number.  The old /dirs zip addresses return 404 now.
The plain text is at https://www.gutenberg.org/cache/epub/<id>/pg<id>.txt.
A few books have no plain text file but have files/<id>/<id>-0.zip.

Project Gutenberg Australia entries look like PGA/ebooks06/0608301.zip.
The zip files are gone.  The book is now 0608301.txt or, if there is no
text file, 0608301h.html.  Some catalog directories are wrong (for
example ebooks00); the first two digits of the file name give the
directory in that case.

Some catalog paths are damaged (stray bytes or letters in the path).
They raise CatalogPathError instead of producing a bad URL.
"""

import gzip
import re
import zipfile
from html.parser import HTMLParser

GUTENBERG_TEXT_URL = 'https://www.gutenberg.org/cache/epub/%d/pg%d.txt'
GUTENBERG_ZIP_URL = 'https://www.gutenberg.org/files/%d/%d-0.zip'
AU_BASE_URL = 'https://gutenberg.net.au/'

GUTENBERG = 'gutenberg'
AUSTRALIA = 'australia'

_GUTENBERG_PATH = re.compile(r'(/[0-9]+)+')
_AU_PATH = re.compile(r'PGA/(ebooks[0-9a-z]*)/([^/]+)\.zip')


class CatalogPathError(ValueError):
    """The catalog path cannot be turned into a download address."""

    def __init__(self, reason, path):
        ValueError.__init__(self, reason)
        self.reason = reason
        self.path = path


def parse_catalog_line(line):
    """Split one catalog line into (title, author, path).

    Bytes are decoded as ISO-8859-1, as the activity already does.
    The path is the text after the last '|', because a few titles and
    authors contain '|' themselves.  Returns None if the line does not
    have all three fields.
    """
    if isinstance(line, bytes):
        line = line.decode('iso-8859-1')
    line = line.rstrip('\r\n')
    if line.count('|') < 2:
        return None
    title, rest = line.split('|', 1)
    author, path = rest.rsplit('|', 1)
    return title, author, path.strip()


def gutenberg_id_from_path(path):
    """Return the book number for a well formed US catalog path, or None."""
    if not _GUTENBERG_PATH.fullmatch(path):
        return None
    segments = path.strip('/').split('/')
    if len(segments) < 2:
        return None
    book_id = segments[-1]
    # Directories are the leading digits of the book number, one each,
    # followed by the book number twice.
    if segments != list(book_id[:-1]) + [book_id, book_id]:
        return None
    return int(book_id)


def download_candidates(path):
    """Return (kind, [urls]) for a catalog path.

    Raises CatalogPathError when the path is damaged or uses the old
    '/etext' form, which does not contain a book number.
    """
    if path is None:
        raise CatalogPathError('empty', path)
    path = path.strip()
    if not path:
        raise CatalogPathError('empty', path)

    if path.startswith('PGA'):
        match = _AU_PATH.fullmatch(path)
        if not match:
            raise CatalogPathError('damaged', path)
        directory, stem = match.groups()
        directories = [directory]
        if re.fullmatch(r'[0-9]{7}', stem):
            other = 'ebooks' + stem[:2]
            if other not in directories:
                directories.append(other)
        urls = []
        for ext in ('.txt', 'h.html'):
            for one_dir in directories:
                urls.append(AU_BASE_URL + one_dir + '/' + stem + ext)
        return AUSTRALIA, urls

    if path.startswith('/etext'):
        raise CatalogPathError('old-etext', path)

    book_id = gutenberg_id_from_path(path)
    if book_id is None:
        raise CatalogPathError('damaged', path)
    return GUTENBERG, [GUTENBERG_TEXT_URL % (book_id, book_id),
                       GUTENBERG_ZIP_URL % (book_id, book_id)]


def is_html_url(url):
    url = url.lower()
    return url.endswith('.html') or url.endswith('.htm')


class _TextExtractor(HTMLParser):
    _BLOCK = {'p', 'div', 'br', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'tr',
              'li', 'pre', 'blockquote', 'table', 'hr'}
    _SKIP = {'script', 'style', 'head', 'noscript'}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.parts = []
        self._skip = 0
        self._pre = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip += 1
        elif tag == 'pre':
            self._pre += 1
            self.parts.append('\n')
        elif tag in self._BLOCK:
            self.parts.append('\n')

    def handle_startendtag(self, tag, attrs):
        if tag == 'br':
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self._SKIP:
            if self._skip:
                self._skip -= 1
        elif tag == 'pre':
            if self._pre:
                self._pre -= 1
            self.parts.append('\n')
        elif tag in self._BLOCK:
            self.parts.append('\n')

    def handle_data(self, data):
        if self._skip:
            return
        if not self._pre:
            data = re.sub(r'\s*\n\s*', ' ', data)
        self.parts.append(data)


def html_to_text(data):
    """Convert an HTML book (bytes) to plain text (UTF-8 bytes)."""
    charset = 'utf-8'
    head = data[:2048].decode('ascii', 'replace').lower()
    match = re.search(r'charset=\s*["\']?\s*([a-z0-9_\-]+)', head)
    if match:
        charset = match.group(1)
    try:
        text = data.decode(charset)
    except (LookupError, UnicodeDecodeError):
        text = data.decode('utf-8', 'replace')
    parser = _TextExtractor()
    parser.feed(text)
    parser.close()
    out = ''.join(parser.parts)
    out = re.sub(r'[ \t]+\n', '\n', out)
    out = re.sub(r'\n{3,}', '\n\n', out)
    return out.strip('\n').encode('utf-8') + b'\n'


def decode_chunked(data):
    """Decode an HTTP/1.1 chunked body.

    GlibURLDownloader reads the raw socket, so a response sent with
    Transfer-Encoding: chunked (Project Gutenberg Australia HTML pages)
    is saved with the chunk sizes still in it.  Returns the decoded
    bytes, or None if data is not a well formed chunked body.
    """
    pos = 0
    out = []
    while True:
        nl = data.find(b'\r\n', pos)
        if nl < 0 or nl - pos > 16:
            return None
        line = data[pos:nl].split(b';')[0].strip()
        if not line or not re.fullmatch(b'[0-9a-fA-F]+', line):
            return None
        size = int(line, 16)
        pos = nl + 2
        if size == 0:
            # Trailer headers may follow; the body ends with an empty line.
            if data[pos:].strip(b'\r\n') and not data[pos:].endswith(b'\r\n'):
                return None
            return b''.join(out)
        if pos + size > len(data):
            return None
        out.append(data[pos:pos + size])
        pos += size
        if data[pos:pos + 2] != b'\r\n':
            return None
        pos += 2


def _looks_like_html(data):
    start = data[:512].lstrip().lower()
    return start.startswith(b'<!doctype html') or start.startswith(b'<html')


def prepare_downloaded_file(path, url):
    """Make a downloaded file readable by load_document().

    * gzip content is decompressed (some Project Gutenberg text files are
      stored gzipped and served with Content-Encoding: gzip, which
      urllib does not decode);
    * an HTML book from an .html address is converted to plain text;
    * an HTML page from any other address is rejected as an error page;
    * a zip without a text file inside is rejected;
    * an empty file is rejected.

    Returns path.  Raises ValueError if the file is not a book.
    """
    with open(path, 'rb') as f:
        data = f.read()

    if b'\r\n' in data[:18] and not zipfile.is_zipfile(path):
        decoded = decode_chunked(data)
        if decoded is not None:
            data = decoded
            with open(path, 'wb') as f:
                f.write(data)

    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
        with open(path, 'wb') as f:
            f.write(data)

    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path, 'r') as zf:
            names = [n for n in zf.namelist() if n != 'annotations.pkl']
            if not any(n.lower().endswith('.txt') for n in names):
                raise ValueError('zip file contains no text file: %r' % names)
        return path

    if _looks_like_html(data):
        if is_html_url(url):
            data = html_to_text(data)
            with open(path, 'wb') as f:
                f.write(data)
            return path
        raise ValueError('received an HTML page instead of a book')

    if not data.strip():
        raise ValueError('received an empty file')
    return path
