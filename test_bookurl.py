# Unit tests for bookurl.py (run: python3 -m pytest test_bookurl.py)

import gzip
import io
import os
import tempfile
import unittest
import zipfile

import bookurl


class CatalogLineTest(unittest.TestCase):

    def test_plain_line(self):
        self.assertEqual(
            bookurl.parse_catalog_line(b'Pride and Prejudice|Jane Austen|/1/3/4/1342/1342\n'),
            ('Pride and Prejudice', 'Jane Austen', '/1/3/4/1342/1342'))

    def test_pipe_inside_title(self):
        self.assertEqual(
            bookurl.parse_catalog_line('A|B|Author|/1/1342/1342'),
            ('A', 'B|Author', '/1/1342/1342'))

    def test_missing_fields(self):
        self.assertIsNone(bookurl.parse_catalog_line('only title'))
        self.assertIsNone(bookurl.parse_catalog_line('title|author'))


class GutenbergPathTest(unittest.TestCase):

    def test_old_and_new_ids(self):
        self.assertEqual(bookurl.gutenberg_id_from_path('/1/11/11'), 11)
        self.assertEqual(bookurl.gutenberg_id_from_path('/1/3/4/1342/1342'), 1342)
        self.assertEqual(
            bookurl.gutenberg_id_from_path('/5/9/7/8/59783/59783'), 59783)

    def test_candidates(self):
        kind, urls = bookurl.download_candidates('/1/3/4/1342/1342')
        self.assertEqual(kind, bookurl.GUTENBERG)
        self.assertEqual(urls, [
            'https://www.gutenberg.org/cache/epub/1342/pg1342.txt',
            'https://www.gutenberg.org/files/1342/1342-0.zip'])

    def test_damaged_paths(self):
        for path in ['/\xa0/\xc2/\xa0/\xa0\xc2\xa05/\xa0\xc2\xa05',
                     '/)/1/)14/)14', '/e/)/2/e)20/e)20', '/1/3/4/1342/1343',
                     '/abc', '', None]:
            with self.assertRaises(bookurl.CatalogPathError, msg=repr(path)):
                bookurl.download_candidates(path)

    def test_old_etext(self):
        with self.assertRaises(bookurl.CatalogPathError) as cm:
            bookurl.download_candidates('/etext/1342')
        self.assertEqual(cm.exception.reason, 'old-etext')


class AustraliaPathTest(unittest.TestCase):

    def test_normal(self):
        kind, urls = bookurl.download_candidates('PGA/ebooks06/0608301.zip')
        self.assertEqual(kind, bookurl.AUSTRALIA)
        self.assertEqual(urls, [
            'https://gutenberg.net.au/ebooks06/0608301.txt',
            'https://gutenberg.net.au/ebooks06/0608301h.html'])

    def test_wrong_directory_adds_fallback(self):
        kind, urls = bookurl.download_candidates('PGA/ebooks00/0200451.zip')
        self.assertEqual(urls, [
            'https://gutenberg.net.au/ebooks00/0200451.txt',
            'https://gutenberg.net.au/ebooks02/0200451.txt',
            'https://gutenberg.net.au/ebooks00/0200451h.html',
            'https://gutenberg.net.au/ebooks02/0200451h.html'])

    def test_damaged(self):
        with self.assertRaises(bookurl.CatalogPathError):
            bookurl.download_candidates('PGA/ebooks06/')


class PrepareFileTest(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def write(self, data):
        path = os.path.join(self.dir, 'f')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def read(self, path):
        with open(path, 'rb') as f:
            return f.read()

    def test_plain_text_unchanged(self):
        p = self.write(b'Hello book\n')
        bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/cache/epub/1/pg1.txt')
        self.assertEqual(self.read(p), b'Hello book\n')

    def test_gzip_decompressed(self):
        p = self.write(gzip.compress(b'Gzipped book\n'))
        bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/cache/epub/7825/pg7825.txt')
        self.assertEqual(self.read(p), b'Gzipped book\n')

    def test_chunked_decoded(self):
        body = b'5\r\nHello\r\n6\r\n world\r\n0\r\n\r\n'
        self.assertEqual(bookurl.decode_chunked(body), b'Hello world')
        p = self.write(body)
        bookurl.prepare_downloaded_file(p, 'https://gutenberg.net.au/ebooks06/0608301.txt')
        self.assertEqual(self.read(p), b'Hello world')

    def test_text_starting_like_hex_not_decoded(self):
        self.assertIsNone(bookurl.decode_chunked(b'Chapter 1\r\nIt was...'))

    def test_html_book_converted(self):
        p = self.write(b'<html><head><title>x</title></head><body><p>One</p><p>Two &amp; three</p></body></html>')
        bookurl.prepare_downloaded_file(p, 'https://gutenberg.net.au/ebooks13/1306111h.html')
        text = self.read(p).decode('utf-8')
        self.assertIn('One', text)
        self.assertIn('Two & three', text)
        self.assertNotIn('<p>', text)
        self.assertNotIn('x', text.split('\n')[0])

    def test_html_error_page_rejected(self):
        p = self.write(b'<!DOCTYPE html><html><body>Not found</body></html>')
        with self.assertRaises(ValueError):
            bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/cache/epub/1/pg1.txt')

    def test_zip_with_text_kept(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('2291.txt', 'book')
        p = self.write(buf.getvalue())
        bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/files/2291/2291-0.zip')
        self.assertTrue(zipfile.is_zipfile(p))

    def test_zip_without_text_rejected(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as zf:
            zf.writestr('2291.html', '<html></html>')
        p = self.write(buf.getvalue())
        with self.assertRaises(ValueError):
            bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/files/2291/2291-0.zip')

    def test_empty_rejected(self):
        p = self.write(b'   \n')
        with self.assertRaises(ValueError):
            bookurl.prepare_downloaded_file(p, 'https://www.gutenberg.org/x.txt')


if __name__ == '__main__':
    unittest.main()
