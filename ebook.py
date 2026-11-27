#!/usr/bin/env python3
# author: Richard Peng
# project: Kindelabra
# website: http://www.richardpeng.com/projects/kindelabra/
# repository: https://github.com/richardpeng/Kindelabra
# license: Creative Commons GNU GPL v2
#  (http://creativecommons.org/licenses/GPL/2.0/)
#
# Modified by DannyBlank (https://github.com/dannyblank/Kindelabra), November 2026:
#  - Ported to Python 3 (bytes handling, files closed after reading)
#  - Safer MOBI/EXTH parsing: EXTH flag, text encoding, repeated author records
#  - Read authors (MOBI/AZW/AZW3, Topaz) and PDF titles/authors
#  - Edit title and author inside non-DRM MOBI/AZW/AZW3/PRC books (verified before saving)
"""Read titles, ASINs and content types from Kindle book files."""

import os
import re
import struct
import zipfile


def _decode(data, encoding='utf-8'):
    """Turn raw bytes from a book header into text."""
    if data is None:
        return None
    if isinstance(data, str):
        return data
    try:
        return data.decode(encoding).strip('\x00').strip()
    except (UnicodeDecodeError, LookupError):
        return data.decode('cp1252', errors='replace').strip('\x00').strip()


class Sectionizer:
    """Reads the PalmDB record table of a MOBI/AZW file."""

    def __init__(self, filename):
        self.f = open(filename, 'rb')
        try:
            header = self.f.read(78)
            if len(header) < 78:
                raise ValueError('file too short')
            self.ident = header[0x3C:0x3C + 8]
            if self.ident not in (b'BOOKMOBI', b'TEXtREAd'):
                raise ValueError('invalid file format')
            num_sections, = struct.unpack_from('>H', header, 76)
            sections = self.f.read(num_sections * 8)
            self.sections = struct.unpack_from('>%dL' % (num_sections * 2), sections, 0)[::2] + (0xfffffff,)
        except Exception:
            self.f.close()
            raise

    def load_section(self, section):
        before, after = self.sections[section:section + 2]
        self.f.seek(before)
        return self.f.read(after - before)

    def close(self):
        self.f.close()


class Mobi:
    """MOBI / AZW metadata: full title, authors and EXTH records (raw bytes)."""

    def __init__(self, filename):
        self.title = None
        self.exth = {}       # type -> first value
        self.exth_all = {}   # type -> all values (some, like author, can repeat)
        self.encoding = 'utf-8'
        self.encrypted = False
        try:
            sections = Sectionizer(filename)
        except (OSError, ValueError, struct.error):
            return
        try:
            header = sections.load_section(0)
            if header[16:20] != b'MOBI':
                return
            self.encrypted = struct.unpack_from('>H', header, 12)[0] != 0
            encoding_id, = struct.unpack_from('>L', header, 28)
            self.encoding = 'utf-8' if encoding_id == 65001 else 'cp1252'
            len_mobi = struct.unpack_from('>L', header, 20)[0] + 16
            titleoffset, titlelen = struct.unpack_from('>LL', header, 84)
            self.title = _decode(header[titleoffset:titleoffset + titlelen], self.encoding) or None
            for rectype, data in _read_exth(header, len_mobi):
                self.exth.setdefault(rectype, data)
                self.exth_all.setdefault(rectype, []).append(data)
        except (struct.error, IndexError, ValueError):
            self.title = None
        finally:
            sections.close()

    def exth_text(self, rectype):
        """An EXTH record as text, or None."""
        value = self.exth.get(rectype)
        return _decode(value, self.encoding) if value else None

    @property
    def authors(self):
        names = [_decode(v, self.encoding) for v in self.exth_all.get(100, [])]
        return ' & '.join(n for n in names if n) or None


def _read_exth(header, len_mobi):
    """Yield (type, data) for each EXTH record in MOBI record 0."""
    exth_flags, = struct.unpack_from('>L', header, 128)
    if not (exth_flags & 0x40) or header[len_mobi:len_mobi + 4] != b'EXTH':
        return
    len_exth, count = struct.unpack_from('>LL', header, len_mobi + 4)
    pos, end = len_mobi + 12, len_mobi + len_exth
    for _ in range(count):
        if pos + 8 > end:
            break
        rectype, reclen = struct.unpack_from('>LL', header, pos)
        if reclen < 8:
            break
        yield rectype, header[pos + 8:pos + reclen]
        pos += reclen


def set_mobi_metadata(filename, title=None, author=None):
    """Change the title and/or author stored inside a MOBI/AZW/PRC file.

    Rewrites record 0 (the book header) and shifts the record table. The new file
    is written next to the old one, checked, and only then swapped in.
    """
    with open(filename, 'rb') as f:
        data = f.read()
    if data[0x3C:0x3C + 8] != b'BOOKMOBI':
        raise ValueError('Not a MOBI file')
    num, = struct.unpack_from('>H', data, 76)
    offsets = [struct.unpack_from('>L', data, 78 + i * 8)[0] for i in range(num)]
    rec0_end = offsets[1] if num > 1 else len(data)
    rec0 = data[offsets[0]:rec0_end]
    if rec0[16:20] != b'MOBI':
        raise ValueError('No MOBI header found')
    if struct.unpack_from('>H', rec0, 12)[0] != 0:
        raise ValueError('This book is DRM-protected, so its details can\'t be edited')
    encoding = 'utf-8' if struct.unpack_from('>L', rec0, 28)[0] == 65001 else 'cp1252'
    len_mobi = struct.unpack_from('>L', rec0, 20)[0] + 16
    old_toff, old_tlen = struct.unpack_from('>LL', rec0, 84)
    old_title = rec0[old_toff:old_toff + old_tlen]

    def enc(text):
        try:
            return text.encode(encoding)
        except UnicodeEncodeError:
            raise ValueError('"%s" has characters this older book format can\'t store' % text)

    records = list(_read_exth(rec0, len_mobi))
    if title is not None:
        records = [r for r in records if r[0] != 503] + [(503, enc(title))]
    if author is not None:
        records = [r for r in records if r[0] != 100]
        for name in [a.strip() for a in author.split('&') if a.strip()]:
            records.append((100, enc(name)))
    body = b''.join(struct.pack('>LL', t, 8 + len(d)) + d for t, d in records)
    exth = b'EXTH' + struct.pack('>LL', 12 + len(body), len(records)) + body
    exth += b'\0' * (-len(exth) % 4)

    title_bytes = enc(title) if title is not None else old_title
    head = bytearray(rec0[:len_mobi])
    flags, = struct.unpack_from('>L', head, 128)
    struct.pack_into('>L', head, 128, flags | 0x40)
    new_toff = len(head) + len(exth)
    struct.pack_into('>LL', head, 84, new_toff, len(title_bytes))
    new_rec0 = bytes(head) + exth + title_bytes + b'\0\0'
    new_rec0 += b'\0' * (-len(new_rec0) % 4)

    delta = len(new_rec0) - len(rec0)
    table = bytearray(data[78:78 + num * 8])
    for i in range(1, num):
        struct.pack_into('>L', table, i * 8, offsets[i] + delta)
    new_data = data[:78] + bytes(table) + data[78 + num * 8:offsets[0]] + new_rec0 + data[rec0_end:]

    tmp = filename + '.kindelabra-tmp'
    with open(tmp, 'wb') as f:
        f.write(new_data)
    try:
        check = Mobi(tmp)
        want = title if title is not None else _decode(old_title, encoding)
        if (check.exth_text(503) or check.title) != want.strip():
            raise ValueError('Verification failed, the book was not changed')
        if author is not None and (check.authors or '') != ' & '.join(
                a.strip() for a in author.split('&') if a.strip()):
            raise ValueError('Verification failed, the book was not changed')
        os.replace(tmp, filename)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def pdf_info(filename):
    """Best-effort title/author from a PDF's (uncompressed) Info dictionary."""
    try:
        with open(filename, 'rb') as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            tail = f.read()
            f.seek(0)
            head = f.read(65536)
    except OSError:
        return None, None
    out = []
    for key in (b'Title', b'Author'):
        value = None
        for chunk in (tail, head):
            m = re.search(rb'/' + key + rb'\s*\(((?:\\.|[^\\)])*)\)', chunk, re.S)
            if m:
                raw = re.sub(rb'\\([()\\])', rb'\1', m.group(1))
                if raw.startswith(b'\xfe\xff'):
                    value = raw[2:].decode('utf-16-be', errors='replace')
                else:
                    value = raw.decode('latin-1')
                value = value.strip() or None
                break
        out.append(value)
    return out[0], out[1]


class Kindlet:
    """Kindlet (AZW2) metadata from META-INF/MANIFEST.MF."""

    def __init__(self, filename):
        # For official apps, the ASIN is in the Amazon-ASIN field and the
        # title in the Implementation-Title field.
        self.title = None
        self.asin = None
        try:
            with zipfile.ZipFile(filename, 'r') as kindlet:
                manifest = _decode(kindlet.read('META-INF/MANIFEST.MF'))
        except (OSError, KeyError, zipfile.BadZipFile):
            return
        title = re.search(r'^Implementation-Title: (.*?)$', manifest, re.MULTILINE)
        if title and title.group(1).strip():
            self.title = title.group(1).strip()
        asin = re.search(r'^Amazon-ASIN: (.*?)$', manifest, re.MULTILINE)
        if asin and asin.group(1).strip():
            self.asin = asin.group(1).strip()


# Topaz metadata parsing. Adapted from code by Greg Riker in Calibre.

class StreamSlicer:
    def __init__(self, stream, start=0, stop=None):
        self._stream = stream
        self.start = start
        if stop is None:
            stream.seek(0, 2)
            stop = stream.tell()
        self.stop = stop
        self._len = stop - start

    def __getitem__(self, key):
        stream = self._stream
        base = self.start
        if isinstance(key, int):
            stream.seek(base + key)
            return stream.read(1)
        if isinstance(key, slice):
            start, stop, stride = key.indices(self._len)
            if stride < 0:
                start, stop = stop, start
            size = stop - start
            if size <= 0:
                return b''
            stream.seek(base + start)
            data = stream.read(size)
            if stride != 1:
                data = data[::stride]
            return data
        raise TypeError('stream indices must be integers')


class Topaz:
    """Topaz (TPZ / AZW1) metadata: title, ASIN and content type."""

    def __init__(self, filename):
        self.title = self.asin = self.type = self.authors = None
        with open(filename, 'rb') as stream:
            self.data = StreamSlicer(stream)
            if not self.data[:4].startswith(b'TPZ'):
                raise ValueError("'%s': Not a Topaz file" % filename)
            offset = 4
            self.header_records, consumed = self.decode_vwi(self.data[offset:offset + 4])
            offset += consumed
            self.topaz_headers = self.get_headers(offset)

            if b'metadata' not in self.topaz_headers:
                raise ValueError("'%s': Invalid Topaz format - no metadata record" % filename)
            md_offset = self.topaz_headers[b'metadata']['blocks'][0]['offset'] + self.base
            if self.data[md_offset + 1:md_offset + 9] != b'metadata':
                raise ValueError("'%s': Damaged metadata record" % filename)

            self.get_original_metadata()
            self.title = _decode(self.metadata.get(b'Title'))
            self.asin = _decode(self.metadata.get(b'ASIN'))
            self.type = _decode(self.metadata.get(b'CDEType'))
            self.authors = _decode(self.metadata.get(b'Authors'))

    @staticmethod
    def decode_vwi(data):
        pos, val = 0, 0
        while pos < len(data):
            b = data[pos]
            pos += 1
            val = (val << 7) | (b & 0x7F)
            if (b & 0x80) == 0:
                break
        return val, pos

    def get_headers(self, offset):
        topaz_headers = {}
        for _ in range(self.header_records):
            offset += 1
            taglen, consumed = self.decode_vwi(self.data[offset:offset + 4])
            offset += consumed
            tag = self.data[offset:offset + taglen]
            offset += taglen
            num_vals, consumed = self.decode_vwi(self.data[offset:offset + 4])
            offset += consumed
            blocks = {}
            for val in range(num_vals):
                hdr_offset, consumed = self.decode_vwi(self.data[offset:offset + 4])
                offset += consumed
                len_uncomp, consumed = self.decode_vwi(self.data[offset:offset + 4])
                offset += consumed
                len_comp, consumed = self.decode_vwi(self.data[offset:offset + 4])
                offset += consumed
                blocks[val] = dict(offset=hdr_offset, len_uncomp=len_uncomp, len_comp=len_comp)
            topaz_headers[tag] = dict(blocks=blocks)
        self.eoth = self.data[offset]
        offset += 1
        self.base = offset
        return topaz_headers

    def get_original_metadata(self):
        offset = self.base + self.topaz_headers[b'metadata']['blocks'][0]['offset']
        taglen, consumed = self.decode_vwi(self.data[offset:offset + 4])
        offset += consumed + taglen
        offset += 1  # flags
        num_recs = ord(self.data[offset])
        offset += 1
        self.metadata = {}
        for _ in range(num_recs):
            taglen, consumed = self.decode_vwi(self.data[offset:offset + 4])
            offset += consumed
            tag = self.data[offset:offset + taglen]
            offset += taglen
            md_len, consumed = self.decode_vwi(self.data[offset:offset + 4])
            offset += consumed
            self.metadata[tag] = self.data[offset:offset + md_len]
            offset += md_len
