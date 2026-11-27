#!/usr/bin/env python3
# author: Richard Peng
# project: Kindelabra
# website: http://www.richardpeng.com/projects/kindelabra/
# repository: https://github.com/richardpeng/Kindelabra
# license: Creative Commons GNU GPL v2
#  (http://creativecommons.org/licenses/GPL/2.0/)
#
# Modified by DannyBlank (https://github.com/dannyblank/Kindelabra), November 2026:
#  - Ported to Python 3; book paths worked out relative to the Kindle root
#  - Move, rename and delete books along with their tracking files (.sdr, .mbp, .han...)
#  - Folder management, AZW3 support, detection of unsupported and leftover files
#  - Collections updated when books move or are renamed; safer (atomic) saving
#  - Fixed "#ASIN^None" entries and lookups of ASINs that aren't on the device
"""Access a Kindle 2/3/4/DX filesystem and its system/collections.json."""

import datetime
import hashlib
import json
import os
import shutil
import string
import time

import ebook

KINDLEROOT = '/mnt/us'
# AZW3 (KF8) works on the Kindle Keyboard with firmware 3.4 or newer.
FILTER = {'pdf', 'mobi', 'prc', 'txt', 'tpz', 'azw1', 'azw', 'azw3', 'manga', 'azw2', 'zip'}
FOLDERS = ['documents', 'pictures']
# Files/folders the Kindle keeps next to a book: reading position, notes, page numbers.
SIDECAR_EXTS = ['.sdr', '.mbp', '.mbs', '.tan', '.pds', '.pdt', '.apnx', '.ea', '.phl',
                '.han', '.pdr', '.sa', '.eal', '.azw3f', '.azw3r', '.yjf', '.yjr', '.azw6', '.res']
# Book formats that exist on Kindles but a Kindle 2/3/4 can't open.
UNSUPPORTED = {'kfx', 'azw8', 'epub', 'kpf'}
# Small files Kindles create to track books (reading position, notes, etc).
DATA_EXTS = {e[1:] for e in SIDECAR_EXTS}


def get_kindle_path(path, root):
    """The path the Kindle itself uses for a file, e.g. /mnt/us/documents/x.mobi."""
    rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    return KINDLEROOT + '/' + rel.replace('\\', '/')


def get_hash(kindle_path):
    """SHA-1 of the Kindle path: how the Kindle identifies sideloaded files."""
    return hashlib.sha1(kindle_path.encode('utf-8')).hexdigest()


class Collection(dict):
    """One collection: {'items': [...], 'lastAccess': ms, 'locale': 'en-US'}."""

    @property
    def items_list(self):
        return self.setdefault('items', [])

    def has_item(self, item):
        return item in self.items_list


class CollectionDB(dict):
    """All collections, keyed by collection name."""

    def __init__(self, colfile=None):
        super().__init__()
        self.colfile = colfile
        data = {}
        if colfile and os.path.exists(colfile):
            with open(colfile, 'r', encoding='utf-8') as f:
                text = f.read().strip()
            if text:
                data = json.loads(text)
        for key, value in data.items():
            name, _, locale = key.rpartition('@')
            if not name:  # key without an @
                name, locale = key, 'en-US'
            col = Collection(value)
            col['locale'] = locale
            col.setdefault('items', [])
            self[name] = col

    def to_kindle_db(self):
        """Back to the Kindle's JSON layout: {"Name@locale": {...}}."""
        out = {}
        for name, col in self.items():
            value = dict(col)
            locale = value.pop('locale', 'en-US')
            out['%s@%s' % (name, locale)] = value
        return out

    def new_collection(self, name):
        self[name] = Collection({'items': [], 'lastAccess': int(time.time() * 1000), 'locale': 'en-US'})

    def rename(self, old, new):
        self[new] = self.pop(old)

    def replace_item(self, old, new):
        """Point every collection entry `old` at `new` (used when a book moves)."""
        for col in self.values():
            items = col['items']
            if old in items:
                if new in items:
                    items.remove(old)
                else:
                    items[items.index(old)] = new

    def remove_items(self, forms):
        """Drop these entries from every collection (used when a book is deleted)."""
        for col in self.values():
            col['items'][:] = [i for i in col['items'] if i not in forms]

    def save(self, colfile=None):
        """Write collections.json, keeping a timestamped backup of the old one."""
        colfile = colfile or self.colfile
        if os.path.exists(colfile):
            now = datetime.datetime.now().strftime('%Y%m%d%H%M%S')
            backup = os.path.join(os.path.dirname(colfile), '%s-collections.json.backup' % now)
            os.replace(colfile, backup)
        tmp = colfile + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(self.to_kindle_db(), f, separators=(',', ':'), ensure_ascii=True)
        os.replace(tmp, colfile)
        self.colfile = colfile


class Ebook:
    """A file in documents/pictures.

    kind is 'book' (the Kindle can show it), 'unsupported' (a book format this
    Kindle can't open, e.g. AZW3) or 'other' (any other file, e.g. leftover
    Kindle data files or images).
    """

    def __init__(self, path, root, kind='book'):
        self.kind = kind
        self.fullpath = path
        self.path = get_kindle_path(path, root)
        self.hash = get_hash(self.path)
        self.filename = os.path.basename(path)
        self.title = None
        self.author = None
        self.asin = None
        self.type = None
        self.error = None
        self.problems = []      # tracking files that couldn't be moved/renamed
        self.editable = False   # can title/author inside the file be changed?
        self.ext = ext = os.path.splitext(path)[1][1:].lower()
        if kind == 'other':
            return
        try:
            if ext in ('mobi', 'azw', 'prc', 'azw3'):
                meta = ebook.Mobi(path)
                if meta.title:
                    self.title = meta.exth_text(503) or meta.title
                    self.author = meta.authors
                    self.asin = meta.exth_text(113)
                    self.type = meta.exth_text(501)
                    self.editable = not meta.encrypted
            elif ext in ('tpz', 'azw1'):
                meta = ebook.Topaz(path)
                self.title, self.asin, self.type = meta.title, meta.asin, meta.type
                self.author = meta.authors
            elif ext == 'pdf':
                self.title, self.author = ebook.pdf_info(path)
            elif ext == 'azw2':
                meta = ebook.Kindlet(path)
                self.title = meta.title
                if meta.asin:
                    self.asin = meta.asin
                    self.type = 'AZW2'
                # No ASIN: probably a developer app. The Kindle then uses the
                # path hash, which is what we fall back to as well.
        except Exception as e:  # a broken file must not stop the scan
            self.error = str(e)

    @property
    def display_name(self):
        return self.title or self.filename

    @property
    def note(self):
        """Short explanation shown next to files the Kindle won't list as books."""
        if self.kind == 'unsupported':
            return '%s: Kindle 3 can\'t open this' % self.ext.upper()
        if self.kind == 'other':
            if self.ext in DATA_EXTS:
                return 'leftover Kindle data file'
            if self.ext in ('jpg', 'jpeg', 'png', 'gif', 'bmp'):
                return 'picture'
            return 'other file'
        return ''

    @property
    def uses_asin(self):
        return bool(self.asin and self.type)

    @property
    def collection_item(self):
        """The entry the Kindle stores in a collection for this book."""
        if self.uses_asin:
            return '#%s^%s' % (self.asin, self.type)
        return '*' + self.hash

    def all_items(self):
        """Every form this book could be stored under in a collection."""
        forms = {'*' + self.hash}
        if self.uses_asin:
            forms.add('#%s^%s' % (self.asin, self.type))
        return forms


class Kindle:
    """Access a Kindle filesystem."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.files = {}       # hash -> Ebook
        self.by_asin = {}     # asin -> Ebook

    @property
    def collections_file(self):
        return os.path.join(self.root, 'system', 'collections.json')

    def is_connected(self):
        """True if the folder looks like a Kindle (has documents and system)."""
        return (os.path.isdir(os.path.join(self.root, 'documents')) and
                os.path.isdir(os.path.join(self.root, 'system')))

    def init_data(self, progress=None):
        self.files = {}
        self.by_asin = {}
        if not self.is_connected():
            return
        for folder in FOLDERS:
            for dirpath, dirs, files in os.walk(os.path.join(self.root, folder)):
                # .sdr folders belong to a book and move/delete with it
                dirs[:] = sorted((d for d in dirs if not d.lower().endswith('.sdr')), key=str.lower)
                ext_of = {f: os.path.splitext(f)[1][1:].lower() for f in files}
                books = [f for f in files if ext_of[f] in FILTER or ext_of[f] in UNSUPPORTED]
                companions = set()
                for b in books:
                    for c in self.companions(os.path.join(dirpath, b)):
                        companions.add(os.path.basename(c).lower())
                for filename in sorted(files, key=str.lower):
                    if filename.lower() in companions or filename.startswith('.'):
                        continue
                    ext = ext_of[filename]
                    kind = 'book' if ext in FILTER else 'unsupported' if ext in UNSUPPORTED else 'other'
                    book = Ebook(os.path.join(dirpath, filename), self.root, kind)
                    self._remember(book)
                    if progress:
                        progress(len(self.files))

    # ---------- folders and file operations ----------

    @property
    def documents(self):
        return os.path.join(self.root, 'documents')

    def folders(self):
        """Every folder under documents, as paths relative to the Kindle root ('documents/...')."""
        out = []
        for dirpath, dirs, files in os.walk(self.documents):
            dirs[:] = [d for d in dirs if not d.lower().endswith('.sdr')]
            for d in dirs:
                out.append(os.path.relpath(os.path.join(dirpath, d), self.root).replace('\\', '/'))
        return ['documents'] + sorted(out, key=str.lower)

    def make_folder(self, rel):
        """Create a folder under documents. rel is e.g. 'Sci-Fi' or 'Sci-Fi/Space'."""
        parts = [p.strip() for p in rel.replace('\\', '/').split('/') if p.strip()]
        if not parts:
            raise ValueError('Folder name is empty')
        for p in parts:
            if p in ('.', '..') or any(c in p for c in '<>:"|?*') or p.lower().endswith('.sdr'):
                raise ValueError('"%s" is not a valid folder name' % p)
        if parts[0].lower() == 'documents':
            parts = parts[1:]
        path = os.path.join(self.documents, *parts)
        os.makedirs(path, exist_ok=True)
        return os.path.relpath(path, self.root).replace('\\', '/')

    def rename_book(self, filehash, new_name):
        """Rename a book file (keeps its extension) and its sidecar files. Returns the new Ebook."""
        book = self.files[filehash]
        new_name = new_name.strip()
        stem, ext = os.path.splitext(book.filename)
        if new_name.lower().endswith(ext.lower()):
            new_name = new_name[:-len(ext)]
        if not new_name or new_name in ('.', '..') or any(c in new_name for c in '<>:"/\\|?*'):
            raise ValueError('"%s" is not a valid file name' % new_name)
        folder = os.path.dirname(book.fullpath)
        target = os.path.join(folder, new_name + ext)
        if target == book.fullpath:
            return book
        if os.path.normcase(target) != os.path.normcase(book.fullpath) and os.path.exists(target):
            raise FileExistsError('"%s" already exists in that folder' % (new_name + ext))
        sidecars = self.companions(book.fullpath)
        os.rename(book.fullpath, target)
        problems = self._transfer_companions(sidecars, book.fullpath, target)
        self._forget(book)
        new = Ebook(target, self.root, book.kind)
        new.problems = problems
        self._remember(new)
        return new

    def unique_name(self, book, stem):
        """stem, or 'stem (2)', 'stem (3)'… if another file in the folder already uses it."""
        folder = os.path.dirname(book.fullpath)
        ext = os.path.splitext(book.filename)[1]
        candidate, n = stem, 2
        while True:
            path = os.path.join(folder, candidate + ext)
            if not os.path.exists(path) or os.path.normcase(path) == os.path.normcase(book.fullpath):
                return candidate
            candidate = '%s (%d)' % (stem, n)
            n += 1

    def set_details(self, filehash, title=None, author=None):
        """Change the title/author stored inside a MOBI/AZW/PRC book. Returns the reloaded Ebook."""
        book = self.files[filehash]
        if not book.editable:
            raise ValueError('Title and author can only be changed in non-DRM .mobi/.azw/.azw3/.prc books')
        ebook.set_mobi_metadata(book.fullpath, title=title, author=author)
        self._forget(book)
        new = Ebook(book.fullpath, self.root, book.kind)
        self._remember(new)
        return new

    def remove_empty_folder(self, rel):
        """Delete a folder only if there are no files anywhere inside it."""
        path = os.path.join(self.root, *rel.split('/'))
        for dirpath, dirs, files in os.walk(path):
            if files:
                raise OSError('"%s" is not empty (it has %s)' % (rel, files[0]))
        for dirpath, dirs, files in os.walk(path, topdown=False):
            os.rmdir(dirpath)

    @staticmethod
    def companions(fullpath):
        """Files the Kindle keeps beside a book (reading position, notes, page numbers)."""
        folder = os.path.dirname(fullpath)
        name = os.path.basename(fullpath)
        stem = os.path.splitext(name)[0]
        wanted = {(base + ext).lower() for base in (stem, name) for ext in SIDECAR_EXTS}
        try:
            entries = os.listdir(folder)
        except OSError:
            return []
        return [os.path.join(folder, e) for e in sorted(entries) if e.lower() in wanted]

    @staticmethod
    def _renamed(base, old_name, new_name):
        """Sidecar name for the new book name: 'Old.sdr' -> 'New.sdr', 'Old.mobi.mbp' -> 'New.mobi.mbp'."""
        old_stem, new_stem = os.path.splitext(old_name)[0], os.path.splitext(new_name)[0]
        if base.lower().startswith(old_name.lower()):
            return new_name + base[len(old_name):]
        if base.lower().startswith(old_stem.lower()):
            return new_stem + base[len(old_stem):]
        return base

    def _transfer_companions(self, sidecars, old_full, new_full):
        """Move/rename a book's tracking files to match its new path. Returns problems."""
        old_name, new_name = os.path.basename(old_full), os.path.basename(new_full)
        new_dir = os.path.dirname(new_full)
        problems = []
        for src in sidecars:
            dest = os.path.join(new_dir, self._renamed(os.path.basename(src), old_name, new_name))
            try:
                if os.path.normcase(src) != os.path.normcase(dest) and os.path.exists(dest):
                    # stale tracking file of a book that isn't there: replace it
                    if os.path.isdir(dest):
                        shutil.rmtree(dest)
                    else:
                        os.remove(dest)
                shutil.move(src, dest)
                if os.path.isdir(dest) and old_name != new_name:
                    # files inside Book.sdr are named after the book too
                    for inner in os.listdir(dest):
                        renamed = self._renamed(inner, old_name, new_name)
                        if renamed != inner and not os.path.exists(os.path.join(dest, renamed)):
                            os.rename(os.path.join(dest, inner), os.path.join(dest, renamed))
            except OSError as e:
                problems.append('%s: %s' % (os.path.basename(src), e))
        return problems

    def move_book(self, filehash, dest_rel):
        """Move a book (and its sidecar files) into dest_rel. Returns the new Ebook."""
        book = self.files[filehash]
        dest_dir = os.path.join(self.root, *dest_rel.split('/'))
        if os.path.normcase(os.path.dirname(book.fullpath)) == os.path.normcase(dest_dir):
            return book
        target = os.path.join(dest_dir, book.filename)
        if os.path.exists(target):
            raise FileExistsError('"%s" already exists in %s' % (book.filename, dest_rel))
        old_dir = os.path.dirname(book.fullpath)
        sidecars = self.companions(book.fullpath)
        shutil.move(book.fullpath, target)
        problems = self._transfer_companions(sidecars, book.fullpath, target)
        self._forget(book)
        new = Ebook(target, self.root, book.kind)
        new.problems = problems
        self._remember(new)
        self.prune_empty(old_dir)
        return new

    def delete_book(self, filehash):
        """Permanently delete a book and its sidecar files from the Kindle."""
        book = self.files[filehash]
        for s in self.companions(book.fullpath):
            if os.path.isdir(s):
                shutil.rmtree(s)
            else:
                os.remove(s)
        os.remove(book.fullpath)
        self._forget(book)
        self.prune_empty(os.path.dirname(book.fullpath))
        return book

    def prune_empty(self, folder):
        """Remove folders left empty, up to (not including) documents/pictures."""
        stop = {os.path.normcase(os.path.join(self.root, f)) for f in FOLDERS}
        folder = os.path.abspath(folder)
        while os.path.normcase(folder) not in stop and os.path.normcase(folder).startswith(
                os.path.normcase(self.root)):
            try:
                if os.listdir(folder):
                    break
                os.rmdir(folder)
            except OSError:
                break
            folder = os.path.dirname(folder)

    def _forget(self, book):
        self.files.pop(book.hash, None)
        if book.asin and self.by_asin.get(book.asin) is book:
            del self.by_asin[book.asin]
            for other in self.files.values():
                if other.asin == book.asin:
                    self.by_asin[book.asin] = other
                    break

    def _remember(self, book):
        self.files[book.hash] = book
        if book.asin and book.kind == 'book':
            self.by_asin.setdefault(book.asin, book)

    def find_item(self, item):
        """The Ebook a collection entry points to, or None if it's not on the device."""
        if item.startswith('*'):
            return self.files.get(item[1:])
        if item.startswith('#'):
            asin = item[1:].split('^', 1)[0]
            return self.by_asin.get(asin)
        return None


def find_kindles():
    """Folders that look like a connected Kindle (drive letters on Windows)."""
    candidates = []
    if os.name == 'nt':
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            kernel32.SetErrorMode(1)  # no "insert a disk" pop-ups for empty drives
            mask = kernel32.GetLogicalDrives()
            letters = [d for i, d in enumerate(string.ascii_uppercase) if mask >> i & 1]
        except Exception:
            letters = list(string.ascii_uppercase)
        candidates = ['%s:\\' % d for d in letters if d not in 'AB']
    else:
        for base in ('/media', '/run/media', '/Volumes', '/mnt'):
            if os.path.isdir(base):
                for entry in os.listdir(base):
                    path = os.path.join(base, entry)
                    candidates.append(path)
                    if os.path.isdir(path):
                        try:
                            candidates += [os.path.join(path, e) for e in os.listdir(path)]
                        except OSError:
                            pass
    found = []
    for path in candidates:
        try:
            if Kindle(path).is_connected():
                found.append(path)
        except OSError:
            pass
    return found
