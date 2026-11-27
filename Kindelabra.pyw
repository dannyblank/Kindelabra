#!/usr/bin/env python3
# author: Richard Peng
# project: Kindelabra
# website: http://www.richardpeng.com/projects/kindelabra/
# repository: https://github.com/richardpeng/Kindelabra
# license: Creative Commons GNU GPL v2
#  (http://creativecommons.org/licenses/GPL/2.0/)
#
# Modified by DannyBlank (https://github.com/dannyblank/Kindelabra), November 2026:
#  - Ported from Python 2 / PyGTK to Python 3 / Tkinter, with Kindle auto-detection
#  - Search, sorting, Author / File name / In collections columns, right-click menus
#  - Move, delete and rename books, new folders, bulk "Title" / "Author - Title" rename
#  - Edit title and author, eject button, "Who is using it?" window
#  - Shows unsupported and leftover files; fixed crash on ASINs not on the device
"""Kindelabra: manage the collections of a Kindle 2/3/4/DX over USB.

Run it with Python 3.8+ (Tkinter is included in the python.org installer).
Double-click this file, or run:  python Kindelabra.pyw
"""

import os
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog, font as tkfont

APP_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, APP_DIR)
import kindle  # noqa: E402
import winhandles  # noqa: E402


def release_cwd():
    """Windows file dialogs can switch our working folder to the Kindle, which
    stops Windows from ejecting it. Always switch back to the program's folder."""
    try:
        os.chdir(APP_DIR)
    except OSError:
        pass

VERSION = '1.1'
APP = 'Kindelabra'


def enable_hidpi():
    """Crisp text on high-DPI Windows screens."""
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


class KindleUI:
    def __init__(self, root):
        self.root = root
        self.kindle = None
        self.db = None
        self.dirty = False
        self.file_iids = {}    # left tree iid -> book hash
        self.folder_iids = {}  # left tree iid -> folder ('documents/...')
        self.col_iids = {}     # right tree iid -> collection name
        self.item_iids = {}    # right tree iid -> (collection name, item string)
        self.counts = {}       # book hash -> number of collections it's in

        self.folder_var = tk.StringVar()
        self.search_var = tk.StringVar()
        self.unfiled_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar()
        self.sort_by = ('title', False)   # column, descending

        self._setup_style()
        self._build_ui()
        self._bind_keys()

        root.title('%s %s' % (APP, VERSION))
        root.geometry('1150x720')
        root.minsize(800, 450)
        root.protocol('WM_DELETE_WINDOW', self.on_close)

        self.status("Plug in your Kindle and pick its drive, or click Detect")
        root.after(200, self.detect, True)

    # ---------- layout ----------

    def _setup_style(self):
        style = ttk.Style(self.root)
        if 'vista' not in style.theme_names() and 'aqua' not in style.theme_names():
            style.theme_use('clam')
        line = tkfont.nametofont('TkDefaultFont').metrics('linespace')
        style.configure('Treeview', rowheight=line + 8)
        bold = tkfont.nametofont('TkDefaultFont').copy()
        bold.configure(weight='bold')
        self.bold_font = bold
        style.configure('Header.TLabel', font=bold)
        style.configure('Status.TLabel', padding=(8, 3))

    def _build_ui(self):
        root = self.root
        root.columnconfigure(0, weight=1)
        root.rowconfigure(1, weight=1)

        # Top bar: Kindle folder + file actions
        top = ttk.Frame(root, padding=(8, 8, 8, 4))
        top.grid(row=0, column=0, sticky='ew')
        top.columnconfigure(1, weight=1)
        ttk.Label(top, text='Kindle drive:').grid(row=0, column=0, padx=(0, 6))
        entry = ttk.Entry(top, textvariable=self.folder_var)
        entry.grid(row=0, column=1, sticky='ew')
        entry.bind('<Return>', lambda e: self.load(self.folder_var.get()))
        ttk.Button(top, text='Browse…', command=self.browse).grid(row=0, column=2, padx=(6, 0))
        ttk.Button(top, text='Detect', command=self.detect).grid(row=0, column=3, padx=(6, 0))
        ttk.Separator(top, orient='vertical').grid(row=0, column=4, sticky='ns', padx=10)
        ttk.Button(top, text='⟳ Refresh', command=self.refresh).grid(row=0, column=5)
        ttk.Button(top, text='Open backup…', command=self.open_collection).grid(row=0, column=6, padx=(6, 0))
        ttk.Button(top, text='💾 Save to Kindle', command=self.save).grid(row=0, column=7, padx=(6, 0))
        if os.name == 'nt':
            ttk.Button(top, text='⏏ Eject', command=self.eject).grid(row=0, column=8, padx=(6, 0))
            ttk.Button(top, text='Who is using it?', command=self.show_handles).grid(row=0, column=9, padx=(6, 0))

        # Main area: books | buttons | collections
        paned = ttk.PanedWindow(root, orient='horizontal')
        paned.grid(row=1, column=0, sticky='nsew', padx=8, pady=4)

        left = ttk.Frame(paned)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(2, weight=1)
        ttk.Label(left, text='Books on the Kindle', style='Header.TLabel').grid(row=0, column=0, sticky='w', pady=(0, 4))
        filt = ttk.Frame(left)
        filt.grid(row=1, column=0, sticky='ew', pady=(0, 4))
        filt.columnconfigure(1, weight=1)
        ttk.Label(filt, text='🔍').grid(row=0, column=0, padx=(0, 4))
        search = ttk.Entry(filt, textvariable=self.search_var)
        search.grid(row=0, column=1, sticky='ew')
        self.search_entry = search
        ttk.Checkbutton(filt, text='Only books in no collection', variable=self.unfiled_var,
                        command=self.build_file_tree).grid(row=0, column=2, padx=(8, 0))
        self.search_var.trace_add('write', lambda *a: self.build_file_tree())

        self.fileview = ttk.Treeview(left, columns=('author', 'file', 'cols'), selectmode='extended')
        self.fileview.heading('#0', text='Title', anchor='w', command=lambda: self.sort_files('title'))
        self.fileview.heading('author', text='Author', anchor='w', command=lambda: self.sort_files('author'))
        self.fileview.heading('file', text='File name', anchor='w', command=lambda: self.sort_files('file'))
        self.fileview.heading('cols', text='In collections', command=lambda: self.sort_files('cols'))
        self.fileview.column('#0', width=280, stretch=True)
        self.fileview.column('author', width=140, stretch=True)
        self.fileview.column('file', width=260, stretch=True)
        self.fileview.column('cols', width=95, stretch=False, anchor='center')
        self.fileview.tag_configure('folder', font=self.bold_font)
        self.fileview.tag_configure('unfiled', foreground='#1a5fb4')
        self.fileview.tag_configure('unsupported', foreground='#a05a00')
        self.fileview.tag_configure('other', foreground='#888888')
        self._with_scrollbar(left, self.fileview, row=2)

        mid = ttk.Frame(paned, padding=(6, 30, 6, 0))
        buttons = [
            ('Add  →', self.add_files, 'Add selected books to the selected collection(s)  [Enter / double-click]'),
            ('←  Remove', self.del_files, 'Remove selected books from their collection  [Delete]'),
            None,
            ('New collection', self.add_collection, 'Ctrl+N'),
            ('Rename', self.rename_collection, 'F2'),
            ('Delete collection', self.del_collection, 'Delete the selected collection(s)'),
            None,
            ('Undo all changes', self.revert, 'Reload collections from the last save'),
            None,
            ('Rename / edit…', self.edit_books, 'Change title, author or file name of the selected book(s)  [F2]'),
            ('New folder…', lambda: self.new_folder(), 'Create an empty folder (inside the selected folder, if any)'),
            ('Move to folder…', self._move_button, 'Move the selected books into another folder on the Kindle'),
            ('Delete from Kindle…', self.delete_books, 'Permanently delete the selected books from the Kindle'),
        ]
        self.buttons = {}
        for b in buttons:
            if b is None:
                ttk.Separator(mid).pack(fill='x', pady=10)
                continue
            text, cmd, tip = b
            btn = ttk.Button(mid, text=text, command=cmd)
            btn.pack(fill='x', pady=2)
            Tooltip(btn, tip)
            self.buttons[text] = btn

        right = ttk.Frame(paned)
        right.columnconfigure(0, weight=1)
        right.rowconfigure(1, weight=1)
        ttk.Label(right, text='Collections', style='Header.TLabel').grid(row=0, column=0, sticky='w', pady=(0, 4))
        self.colview = ttk.Treeview(right, columns=('author', 'count'), selectmode='extended')
        self.colview.heading('#0', text='Collection / book', anchor='w')
        self.colview.heading('author', text='Author', anchor='w')
        self.colview.heading('count', text='Books')
        self.colview.column('#0', width=300, stretch=True)
        self.colview.column('author', width=140, stretch=True)
        self.colview.column('count', width=60, stretch=False, anchor='center')
        self.colview.tag_configure('collection', font=self.bold_font)
        self.colview.tag_configure('missing', foreground='#888888')
        self._with_scrollbar(right, self.colview, row=1)

        paned.add(left, weight=1)
        paned.add(mid, weight=0)
        paned.add(right, weight=1)

        bar = ttk.Frame(root, relief='sunken')
        bar.grid(row=2, column=0, sticky='ew')
        ttk.Label(bar, textvariable=self.status_var, style='Status.TLabel').pack(side='left')

        # Context menus
        self.file_menu = tk.Menu(root, tearoff=False)
        self.col_menu = tk.Menu(root, tearoff=False)

    def _with_scrollbar(self, parent, tree, row):
        frame = ttk.Frame(parent)
        frame.grid(row=row, column=0, sticky='nsew')
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        sb = ttk.Scrollbar(frame, orient='vertical', command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.grid(row=0, column=0, sticky='nsew', in_=frame)
        sb.grid(row=0, column=1, sticky='ns')
        tree.lift(frame)

    def _bind_keys(self):
        r = self.root
        r.bind('<Control-s>', lambda e: self.save())
        r.bind('<Control-n>', lambda e: self.add_collection())
        r.bind('<Control-o>', lambda e: self.open_collection())
        r.bind('<Control-f>', lambda e: self.search_entry.focus_set())
        r.bind('<F5>', lambda e: self.refresh())
        self.fileview.bind('<Double-1>', self._on_file_double)
        self.fileview.bind('<Return>', lambda e: self.add_files())
        self.fileview.bind('<Button-3>', self._file_context)
        self.fileview.bind('<Delete>', lambda e: self.delete_books())
        self.fileview.bind('<F2>', lambda e: self.edit_books())
        self.colview.bind('<Delete>', self._on_col_delete)
        self.colview.bind('<F2>', lambda e: self.rename_collection())
        self.colview.bind('<Button-3>', self._col_context)
        if sys.platform == 'darwin':
            self.fileview.bind('<Button-2>', self._file_context)
            self.colview.bind('<Button-2>', self._col_context)

    # ---------- helpers ----------

    def status(self, message):
        self.status_var.set(message)
        self.root.update_idletasks()

    def set_dirty(self, dirty=True):
        self.dirty = dirty
        mark = '● ' if dirty else ''
        self.root.title('%s%s %s' % (mark, APP, VERSION))

    def ready(self):
        if not self.kindle or self.db is None:
            self.status('Load your Kindle first')
            return False
        return True

    def confirm_discard(self):
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel(APP, 'You have unsaved changes. Save them to the Kindle first?')
        if answer is None:
            return False
        if answer:
            return self.save()
        return True

    # ---------- loading ----------

    def browse(self):
        start = self.folder_var.get() or os.path.expanduser('~')
        path = filedialog.askdirectory(title="Select your Kindle's drive", initialdir=start, mustexist=True)
        release_cwd()
        if path:
            self.load(path)

    def detect(self, quiet=False):
        found = kindle.find_kindles()
        if found:
            self.load(found[0])
            if len(found) > 1:
                self.status('Found several Kindles, loaded %s' % found[0])
        elif not quiet:
            messagebox.showinfo(APP, "No Kindle found. Make sure it's plugged in and shows up as a drive, "
                                     "then use Browse… to pick it.")

    def load(self, path):
        if not path or not self.confirm_discard():
            return
        path = os.path.abspath(path)
        k = kindle.Kindle(path)
        if not k.is_connected():
            self.status('No Kindle found at %s (needs "documents" and "system" folders)' % path)
            return
        self.folder_var.set(path)
        self.kindle = k
        self.colfile = k.collections_file
        self.refresh(reload_db=True)

    def refresh(self, reload_db=False):
        if not self.kindle:
            self.status('Load your Kindle first')
            return
        self.root.config(cursor='watch')
        try:
            self.status('Reading books…')
            self.kindle.init_data(progress=self._progress)
            if reload_db or self.db is None:
                self.db = kindle.CollectionDB(self.colfile)
                self.set_dirty(False)
            self.redraw()
            kinds = [b.kind for b in self.kindle.files.values()]
            extra = []
            if kinds.count('unsupported'):
                extra.append('%d in formats this Kindle can\'t open' % kinds.count('unsupported'))
            if kinds.count('other'):
                extra.append('%d other files' % kinds.count('other'))
            self.status('Loaded %d books and %d collections from %s%s' %
                        (kinds.count('book'), len(self.db), self.kindle.root,
                         ' (plus %s)' % ', '.join(extra) if extra else ''))
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror(APP, 'Could not read the Kindle:\n%s' % e)
        finally:
            self.root.config(cursor='')

    def _progress(self, n):
        if n % 20 == 0:
            self.status('Reading books… %d' % n)

    @staticmethod
    def _ask_open(**kw):
        path = filedialog.askopenfilename(**kw)
        release_cwd()
        return path

    def revert(self):
        if not self.ready():
            return
        if self.dirty and not messagebox.askyesno(APP, 'Throw away all changes since the last save?'):
            return
        self.colfile = self.kindle.collections_file
        self.db = kindle.CollectionDB(self.colfile)
        self.set_dirty(False)
        self.redraw()
        self.status('Collections reloaded from the Kindle')

    def open_collection(self):
        if not self.ready():
            return
        path = self._ask_open(
            title='Open a collections file or backup',
            initialdir=os.path.join(self.kindle.root, 'system'),
            filetypes=[('Collections', '*.json *.backup'), ('All files', '*.*')])
        if not path:
            return
        try:
            self.db = kindle.CollectionDB(path)
        except Exception as e:
            messagebox.showerror(APP, 'Could not read that file:\n%s' % e)
            return
        self.db.colfile = self.kindle.collections_file
        self.set_dirty(True)
        self.redraw()
        self.status('Loaded %s. Click Save to write it to the Kindle.' % os.path.basename(path))

    # ---------- drawing ----------

    def redraw(self):
        self._count_memberships()
        self.build_file_tree()
        self.build_col_tree()

    def _count_memberships(self):
        self.counts = {}
        if self.db is None or not self.kindle:
            return
        for col in self.db.values():
            seen = set()
            for item in col['items']:
                book = self.kindle.find_item(item)
                if book and book.hash not in seen:
                    seen.add(book.hash)
                    self.counts[book.hash] = self.counts.get(book.hash, 0) + 1

    def build_file_tree(self):
        tree = self.fileview
        was_closed = {self.folder_iids[i] for i in self.folder_iids
                      if tree.exists(i) and not tree.item(i, 'open')}
        selected = {self.folder_iids[i] for i in tree.selection() if i in self.folder_iids}
        tree.delete(*tree.get_children())
        self.file_iids = {}
        self.folder_iids = {}
        if not self.kindle:
            return
        query = self.search_var.get().strip().lower()
        unfiled_only = self.unfiled_var.get()
        folders = {}

        def folder_node(parts):
            parent = ''
            for i in range(len(parts)):
                key = tuple(parts[:i + 1])
                if key not in folders:
                    rel = '/'.join(key)
                    folders[key] = tree.insert(parent, 'end', text='📁 ' + parts[i], tags=('folder',),
                                               open=rel not in was_closed)
                    self.folder_iids[folders[key]] = rel
                parent = folders[key]
            return parent

        if not query and not unfiled_only:
            # show every folder, including empty ones
            for rel in self.kindle.folders():
                folder_node(rel.split('/'))

        col, desc = self.sort_by
        keyfuncs = {
            'title': lambda b: b.display_name.lower(),
            'author': lambda b: ((b.author or '\uffff').lower(), b.display_name.lower()),
            'cols': lambda b: (self.counts.get(b.hash, 0), b.display_name.lower()),
            'file': lambda b: b.filename.lower(),
        }
        books = sorted(self.kindle.files.values(), key=keyfuncs[col], reverse=desc)
        books.sort(key=lambda b: b.path.rsplit('/', 1)[0].lower())  # stable: keep order within folders
        for book in books:
            if query and not any(query in (t or '').lower()
                                 for t in (book.display_name, book.filename, book.author)):
                continue
            count = self.counts.get(book.hash, 0)
            if unfiled_only and (count or book.kind != 'book'):
                continue
            rel = book.path[len(kindle.KINDLEROOT) + 1:].split('/')
            parent = folder_node(rel[:-1])
            if book.kind == 'book':
                tags = () if count else ('unfiled',)
                text, cols = book.display_name, count or '–'
            else:
                tags = (book.kind,)
                text, cols = '%s   (%s)' % (book.display_name, book.note), ''
            iid = tree.insert(parent, 'end', text=text, values=(book.author or '', book.filename, cols),
                              tags=tags)
            self.file_iids[iid] = book.hash
        reselect = [i for i, rel in self.folder_iids.items() if rel in selected]
        if reselect:
            tree.selection_set(reselect)

    def sort_files(self, col):
        cur, desc = self.sort_by
        self.sort_by = (col, not desc if col == cur else False)
        arrow = ' ▼' if self.sort_by[1] else ' ▲'
        for c, label in (('#0', 'Title'), ('author', 'Author'), ('file', 'File name'), ('cols', 'In collections')):
            key = 'title' if c == '#0' else c
            self.fileview.heading(c, text=label + (arrow if key == col else ''))
        self.build_file_tree()

    def build_col_tree(self):
        tree = self.colview
        # remember what was open/selected so a redraw doesn't lose your place
        was_open = {self.col_iids[i] for i in self.col_iids if tree.exists(i) and tree.item(i, 'open')}
        selected = set()
        for iid in tree.selection():
            if iid in self.col_iids:
                selected.add((self.col_iids[iid], None))
            elif iid in self.item_iids:
                selected.add(self.item_iids[iid])
        first_draw = not self.col_iids
        tree.delete(*tree.get_children())
        self.col_iids, self.item_iids = {}, {}
        if self.db is None:
            return
        reselect = []
        for name in sorted(self.db, key=str.lower):
            items = self.db[name]['items']
            rows = []
            for item in items:
                book = self.kindle.find_item(item) if self.kindle else None
                if book:
                    rows.append((book.display_name, item, (), book.author or ''))
                else:
                    rows.append(('⚠ not on this Kindle: %s' % item, item, ('missing',), ''))
            rows.sort(key=lambda r: (bool(r[2]), r[0].lower()))
            cid = tree.insert('', 'end', text=name, values=('', len(items)), tags=('collection',),
                              open=(first_draw or name in was_open))
            self.col_iids[cid] = name
            if (name, None) in selected:
                reselect.append(cid)
            for text, item, tags, author in rows:
                iid = tree.insert(cid, 'end', text=text, values=(author, ''), tags=tags)
                self.item_iids[iid] = (name, item)
                if (name, item) in selected:
                    reselect.append(iid)
        if reselect:
            tree.selection_set(reselect)
            tree.see(reselect[0])

    # ---------- selection ----------

    def selected_hashes(self):
        """Books selected on the left; a selected folder means everything in it."""
        hashes = []

        def walk(iid):
            if iid in self.file_iids:
                if self.file_iids[iid] not in hashes:
                    hashes.append(self.file_iids[iid])
            for child in self.fileview.get_children(iid):
                walk(child)

        for iid in self.fileview.selection():
            walk(iid)
        return hashes

    def selected_collections(self):
        """Collections selected on the right (a selected book counts as its collection)."""
        names = []
        for iid in self.colview.selection():
            name = self.col_iids.get(iid) or self.item_iids.get(iid, (None,))[0]
            if name and name not in names:
                names.append(name)
        return names

    # ---------- book actions ----------

    def add_files(self, targets=None):
        if not self.ready():
            return
        hashes = self.selected_hashes()
        targets = targets or self.selected_collections()
        if not hashes:
            self.status('Select one or more books (or a folder) on the left')
            return
        if not targets:
            self.status('Select the collection to add to on the right (or right-click the books)')
            return
        skipped = [h for h in hashes if self.kindle.files[h].kind != 'book']
        hashes = [h for h in hashes if self.kindle.files[h].kind == 'book']
        if not hashes:
            self.status("Those files can't go in collections (the Kindle 3 doesn't list them as books)")
            return
        added = 0
        for name in targets:
            col = self.db[name]
            for h in hashes:
                book = self.kindle.files[h]
                if not book.all_items() & set(col['items']):
                    col['items'].append(book.collection_item)
                    added += 1
        if added:
            self.set_dirty()
            self.redraw()
        msg = ('Added %d book(s) to %s' % (added, ', '.join(targets)) if added
               else 'Those books are already in that collection')
        if skipped:
            msg += " (skipped %d file(s) the Kindle 3 can't open)" % len(skipped)
        self.status(msg)

    def del_files(self):
        if not self.ready():
            return
        removed = 0
        for iid in self.colview.selection():
            if iid in self.item_iids:
                name, item = self.item_iids[iid]
                items = self.db[name]['items']
                if item in items:
                    items.remove(item)
                    removed += 1
        if removed:
            self.set_dirty()
            self.redraw()
            self.status('Removed %d book(s)' % removed)
        else:
            self.status('Select books inside a collection on the right to remove them')

    def _on_file_double(self, event):
        iid = self.fileview.identify_row(event.y)
        if iid in self.file_iids:
            self.add_files()
            return 'break'

    def _on_col_delete(self, event=None):
        sel = self.colview.selection()
        if any(i in self.item_iids for i in sel):
            self.del_files()
        elif sel:
            self.del_collection()

    # ---------- collection actions ----------

    def ask_name(self, title, prompt, initial=''):
        name = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self.root)
        return name.strip() if name else ''

    def add_collection(self, add_selected_books=False):
        if not self.ready():
            return None
        name = self.ask_name('New collection', 'Name of the new collection:')
        if not name:
            return None
        if name in self.db:
            self.status('A collection called "%s" already exists' % name)
            return None
        self.db.new_collection(name)
        self.set_dirty()
        if add_selected_books:
            self.add_files(targets=[name])
        else:
            self.redraw()
        for iid, n in self.col_iids.items():
            if n == name:
                self.colview.selection_set(iid)
                self.colview.see(iid)
        self.status('Created collection "%s"' % name)
        return name

    def rename_collection(self):
        if not self.ready():
            return
        names = [self.col_iids[i] for i in self.colview.selection() if i in self.col_iids]
        if len(names) != 1:
            self.status('Select a single collection to rename')
            return
        old = names[0]
        new = self.ask_name('Rename collection', 'New name:', old)
        if not new or new == old:
            return
        if new in self.db:
            self.status('A collection called "%s" already exists' % new)
            return
        self.db.rename(old, new)
        self.set_dirty()
        self.redraw()
        self.status('Renamed "%s" to "%s"' % (old, new))

    def del_collection(self):
        if not self.ready():
            return
        names = [self.col_iids[i] for i in self.colview.selection() if i in self.col_iids]
        if not names:
            self.status('Select the collection(s) to delete')
            return
        msg = ('Delete the collection "%s"?' % names[0] if len(names) == 1
               else 'Delete these %d collections?\n\n%s' % (len(names), '\n'.join(names)))
        if not messagebox.askyesno(APP, msg + '\n\nThe books themselves stay on the Kindle.'):
            return
        for n in names:
            del self.db[n]
        self.set_dirty()
        self.redraw()
        self.status('Deleted %d collection(s)' % len(names))

    # ---------- context menus ----------

    def _file_context(self, event):
        iid = self.fileview.identify_row(event.y)
        if not self.ready():
            return
        m = self.file_menu
        m.delete(0, 'end')
        if not iid:
            m.add_command(label='New folder…', command=lambda: self.new_folder('documents'))
            m.tk_popup(event.x_root, event.y_root)
            return
        if iid not in self.fileview.selection():
            self.fileview.selection_set(iid)
        if iid in self.folder_iids:
            rel = self.folder_iids[iid]
            m.add_command(label='New folder inside "%s"…' % rel.split('/')[-1],
                          command=lambda: self.new_folder(rel))
            m.add_separator()
            if not self.selected_hashes():
                m.add_command(label='Delete empty folder', command=self.delete_books)
                m.tk_popup(event.x_root, event.y_root)
                return
        add = tk.Menu(m, tearoff=False)
        for name in sorted(self.db, key=str.lower):
            add.add_command(label=name, command=lambda n=name: self.add_files(targets=[n]))
        if self.db:
            add.add_separator()
        add.add_command(label='New collection…', command=lambda: self.add_collection(add_selected_books=True))
        m.add_cascade(label='Add to collection', menu=add)
        m.add_cascade(label='Move to folder', menu=self._folder_menu(m))
        m.add_command(label='Rename / edit details…', command=self.edit_books)
        m.add_separator()
        m.add_command(label='Delete from Kindle…', command=self.delete_books)
        m.tk_popup(event.x_root, event.y_root)

    def _folder_menu(self, parent):
        menu = tk.Menu(parent, tearoff=False)
        for rel in self.kindle.folders():
            label = 'documents (top level)' if rel == 'documents' else '📁 ' + rel[len('documents/'):]
            menu.add_command(label=label, command=lambda r=rel: self.move_books(r))
        menu.add_separator()
        menu.add_command(label='New folder and move here…', command=self.new_folder_and_move)
        return menu

    def _move_button(self):
        if not self.ready():
            return
        if not self.selected_hashes():
            self.status('Select the books (or a folder) to move on the left')
            return
        btn = self.buttons['Move to folder…']
        self._move_menu = self._folder_menu(self.root)
        self._move_menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())

    def _col_context(self, event):
        iid = self.colview.identify_row(event.y)
        if not self.ready():
            return
        if iid and iid not in self.colview.selection():
            self.colview.selection_set(iid)
        m = self.col_menu
        m.delete(0, 'end')
        if iid in self.item_iids:
            m.add_command(label='Remove from collection', command=self.del_files)
        elif iid in self.col_iids:
            m.add_command(label='Add selected books here', command=self.add_files)
            m.add_command(label='Rename…', command=self.rename_collection)
            m.add_command(label='Delete collection', command=self.del_collection)
        m.add_separator()
        m.add_command(label='New collection…', command=self.add_collection)
        m.tk_popup(event.x_root, event.y_root)

    # ---------- moving and deleting book files ----------

    def new_folder(self, parent_rel=None):
        """Create an empty folder without moving anything."""
        if not self.ready():
            return
        if parent_rel is None:
            sel = [self.folder_iids[i] for i in self.fileview.selection() if i in self.folder_iids]
            parent_rel = sel[0] if len(sel) == 1 else 'documents'
        if not (parent_rel == 'documents' or parent_rel.startswith('documents/')):
            parent_rel = 'documents'
        where = 'documents' if parent_rel == 'documents' else parent_rel
        name = self.ask_name('New folder', 'New folder inside %s:\n(use / for subfolders, e.g. Sci-Fi/Space)' % where)
        if not name:
            return
        inside = parent_rel[len('documents'):].strip('/')
        try:
            rel = self.kindle.make_folder((inside + '/' + name) if inside else name)
        except (ValueError, OSError) as e:
            messagebox.showerror(APP, str(e))
            return
        self.search_var.set('')
        self.unfiled_var.set(False)
        self.build_file_tree()
        for iid, r in self.folder_iids.items():
            if r == rel:
                self.fileview.selection_set(iid)
                self.fileview.see(iid)
        self.status('Created folder %s. Select books and use "Move to folder…" to fill it.' % rel)

    def new_folder_and_move(self):
        if not self.ready():
            return
        name = self.ask_name('New folder', 'Folder name (inside documents).\nUse / for a subfolder, e.g. Sci-Fi/Space:')
        if not name:
            return
        try:
            rel = self.kindle.make_folder(name)
        except (ValueError, OSError) as e:
            messagebox.showerror(APP, str(e))
            return
        if self.selected_hashes():
            self.move_books(rel)
        else:
            self.redraw()
            self.status('Created folder %s' % rel)

    def move_books(self, dest_rel):
        if not self.ready():
            return
        hashes = self.selected_hashes()
        if not hashes:
            self.status('Select the books (or a folder) to move on the left')
            return
        moved, errors = 0, []
        self.root.config(cursor='watch')
        try:
            for h in hashes:
                book = self.kindle.files.get(h)
                if not book:
                    continue
                try:
                    new = self.kindle.move_book(h, dest_rel)
                except Exception as e:
                    errors.append('%s: %s' % (book.display_name, e))
                    continue
                errors += ['%s: %s' % (new.display_name, p) for p in new.problems]
                if new.hash != h:
                    # sideloaded books are tracked by path: point collections at the new path
                    self.db.replace_item('*' + h, '*' + new.hash)
                    moved += 1
        finally:
            self.root.config(cursor='')
        if moved:
            self.set_dirty()
            self.save(quiet=True)
        self.redraw()
        self._reselect_books(dest_rel)
        if errors:
            messagebox.showwarning(APP, 'Some books or their tracking files were not moved:\n\n' + '\n'.join(errors[:15]))
        self.status('Moved %d book(s) to %s. Collections were updated and saved.' % (moved, dest_rel)
                    if moved else 'Nothing was moved')

    def _reselect_books(self, dest_rel):
        prefix = kindle.KINDLEROOT + '/' + dest_rel + '/'
        sel = [i for i, h in self.file_iids.items()
               if self.kindle.files[h].path.startswith(prefix)]
        if sel:
            self.fileview.see(sel[0])

    def delete_books(self):
        if not self.ready():
            return
        hashes = self.selected_hashes()
        if not hashes:
            empty = [self.folder_iids[i] for i in self.fileview.selection()
                     if i in self.folder_iids and self.folder_iids[i] not in kindle.FOLDERS]
            if empty and messagebox.askyesno(APP, 'Delete the empty folder(s)?\n\n' + '\n'.join(empty)):
                done = 0
                for rel in empty:
                    try:
                        self.kindle.remove_empty_folder(rel)
                        done += 1
                    except OSError as e:
                        messagebox.showerror(APP, 'Could not delete %s:\n%s' % (rel, e))
                self.build_file_tree()
                self.status('Deleted %d folder(s)' % done)
            elif not empty:
                self.status('Select the books (or a folder) to delete on the left')
            return
        names = [self.kindle.files[h].display_name for h in hashes]
        listing = '\n'.join('• ' + n for n in names[:12])
        if len(names) > 12:
            listing += '\n… and %d more' % (len(names) - 12)
        if not messagebox.askyesno(
                'Delete from Kindle',
                'Permanently delete %d file(s) from the Kindle?\n\n%s\n\n'
                'This cannot be undone (there is no recycle bin on the Kindle). '
                'Reading positions and notes for these books are deleted too.' % (len(names), listing),
                icon='warning', default='no'):
            return
        deleted, errors = 0, []
        for h in hashes:
            book = self.kindle.files.get(h)
            if not book:
                continue
            forms = book.all_items()
            try:
                self.kindle.delete_book(h)
            except Exception as e:
                errors.append('%s: %s' % (book.display_name, e))
                continue
            self.db.remove_items(forms)
            deleted += 1
        if deleted:
            self.set_dirty()
            self.save(quiet=True)
        self.redraw()
        if errors:
            messagebox.showwarning(APP, 'Some books were not deleted:\n\n' + '\n'.join(errors[:15]))
        self.status('Deleted %d book(s) from the Kindle' % deleted)

    # ---------- renaming / editing details ----------

    def edit_books(self):
        if not self.ready():
            return
        hashes = [self.file_iids[i] for i in self.fileview.selection() if i in self.file_iids]
        if not hashes:
            self.status('Select a book on the left to rename or edit')
            return
        books = [self.kindle.files[h] for h in hashes]
        result = EditDialog(self.root, books).result
        if not result:
            return
        title, author, filename, pattern = result
        changed, errors, collections_changed = 0, [], False
        self.root.config(cursor='watch')
        if pattern:  # same order as the preview, so " (2)" lands on the same book
            books = sorted(books, key=lambda b: b.filename.lower())
        try:
            for book in books:
                h = book.hash
                try:
                    if book.editable and (title is not None or author is not None):
                        new_title = title if (title is not None and title != book.title) else None
                        new_author = author if (author is not None and author != (book.author or '')) else None
                        if new_title is not None or new_author is not None:
                            book = self.kindle.set_details(h, new_title, new_author)
                            changed += 1
                    target = filename
                    if pattern:
                        target = name_from_pattern(pattern, book.title, book.author)
                    if target and target != os.path.splitext(book.filename)[0]:
                        if pattern:  # bulk: avoid clashing with another book of the same name
                            target = self.kindle.unique_name(book, target)
                        new = self.kindle.rename_book(book.hash, target)
                        errors += ['%s: %s' % (new.display_name, p) for p in new.problems]
                        if new.hash != h:
                            self.db.replace_item('*' + h, '*' + new.hash)
                            collections_changed = True
                        changed += 1
                except Exception as e:
                    traceback.print_exc()
                    errors.append('%s: %s' % (book.display_name, e))
        finally:
            self.root.config(cursor='')
        if collections_changed:
            self.set_dirty()
            self.save(quiet=True)
        self.redraw()
        if errors:
            messagebox.showwarning(APP, 'Some changes failed:\n\n' + '\n'.join(errors[:15]))
        if changed:
            self.status('Updated %d book(s). Restart the Kindle to see the changes.' % len(books))
        elif not errors:
            self.status('Nothing needed changing')

    # ---------- saving ----------

    def save(self, quiet=False):
        if not self.ready():
            return False
        try:
            self.db.save(self.kindle.collections_file)
        except Exception as e:
            traceback.print_exc()
            messagebox.showerror(APP, 'Could not save:\n%s' % e)
            return False
        self.colfile = self.kindle.collections_file
        self.set_dirty(False)
        if not quiet:
            self.status('Saved. Eject the Kindle, then restart it (Menu → Settings → Menu → Restart) '
                        'to see the new collections.')
        return True

    def eject(self):
        """Save if needed, let go of the drive, and ask Windows to eject it."""
        if not self.kindle:
            self.status('No Kindle loaded')
            return
        if not self.confirm_discard():
            return
        drive = os.path.splitdrive(self.kindle.root)[0]  # e.g. 'G:'
        if not drive:
            self.status('Eject only works for a drive letter')
            return
        release_cwd()
        self.kindle = None
        self.db = None
        self.set_dirty(False)
        self.redraw()
        self.status('Ejecting %s…' % drive)
        ps = ('(New-Object -ComObject Shell.Application).Namespace(17).ParseName("%s").InvokeVerb("Eject")'
              % drive)
        try:
            subprocess.run(['powershell', '-NoProfile', '-Command', ps], timeout=20,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception as e:
            messagebox.showerror(APP, 'Could not ask Windows to eject %s:\n%s' % (drive, e))
            return
        for _ in range(10):  # Windows takes a moment
            if not os.path.exists(drive + '\\'):
                self.status('Ejected %s. You can unplug the Kindle now.' % drive)
                messagebox.showinfo(APP, 'The Kindle (%s) was ejected. You can unplug it now.\n\n'
                                         'Restart it if you changed collections or titles.' % drive)
                return
            time.sleep(0.5)
            self.root.update()
        self.status('%s is still connected. Another program is probably using it.' % drive)
        if messagebox.askyesno(APP, 'Windows could not eject %s, so another program is still using it.\n\n'
                                    'Show which programs have it open?' % drive, icon='warning'):
            HandlesWindow(self.root, drive)

    def show_handles(self):
        drive = os.path.splitdrive(self.kindle.root if self.kindle else self.folder_var.get())[0]
        if not drive:
            self.status('Load your Kindle first (or type its drive letter)')
            return
        release_cwd()
        HandlesWindow(self.root, drive)

    def on_close(self):
        if self.confirm_discard():
            self.root.destroy()


def safe_filename(text, limit=150):
    """Make text usable as a Windows/Kindle file name."""
    text = text.replace(':', ' -')
    text = ''.join('_' if c in '<>"/\\|?*' or ord(c) < 32 else c for c in text)
    text = ' '.join(text.split()).strip(' .')
    return text[:limit].rstrip(' .')


def name_from_pattern(pattern, title, author):
    """'title' -> Title, 'author_title' -> Author - Title (falls back to Title)."""
    title = (title or '').strip()
    author = (author or '').strip()
    if not title:
        return None
    if pattern == 'author_title' and author:
        return safe_filename('%s - %s' % (author, title))
    return safe_filename(title)


class EditDialog(tk.Toplevel):
    """Edit title, author and file name. Result: (title, author, filename); None = unchanged."""

    def __init__(self, parent, books):
        super().__init__(parent)
        self.result = None
        self.books = books
        single = len(books) == 1
        book = books[0]
        editable = [b for b in books if b.editable]
        self.title('Rename / edit' if single else 'Edit %d books' % len(books))
        self.transient(parent)
        self.resizable(True, True)
        frm = ttk.Frame(self, padding=14)
        frm.pack(fill='both', expand=True)
        frm.columnconfigure(1, weight=1)

        self.title_var = tk.StringVar(value=(book.title or '') if single else '')
        self.author_var = tk.StringVar(value=(book.author or '') if single else self._common_author())
        self.file_var = tk.StringVar(value=os.path.splitext(book.filename)[0])

        row = 0
        if single:
            ttk.Label(frm, text='Title:').grid(row=row, column=0, sticky='w', pady=3)
            self.title_entry = ttk.Entry(frm, textvariable=self.title_var, width=55)
            self.title_entry.grid(row=row, column=1, columnspan=2, sticky='ew', pady=3)
            row += 1
        ttk.Label(frm, text='Author:').grid(row=row, column=0, sticky='w', pady=3)
        self.author_entry = ttk.Entry(frm, textvariable=self.author_var, width=55)
        self.author_entry.grid(row=row, column=1, columnspan=2, sticky='ew', pady=3)
        row += 1
        ttk.Label(frm, text='Several authors: separate them with &', foreground='#666').grid(
            row=row, column=1, columnspan=2, sticky='w')
        row += 1

        if not editable:
            note = ('Title and author are stored inside the book, and can only be changed for '
                    '.mobi / .azw / .azw3 / .prc books without DRM. For %s, the Kindle shows the file name.'
                    % book.ext.upper() if single else
                    'None of these books allow changing title/author (only non-DRM .mobi/.azw/.azw3/.prc do).')
            if single:
                self.title_entry.state(['disabled'])
            self.author_entry.state(['disabled'])
            ttk.Label(frm, text=note, wraplength=420, foreground='#a05a00').grid(
                row=row, column=0, columnspan=3, sticky='w', pady=(4, 0))
            row += 1
        elif len(editable) < len(books):
            ttk.Label(frm, text='Author will only change for the %d .mobi/.azw/.azw3/.prc book(s).' % len(editable),
                      foreground='#a05a00').grid(row=row, column=0, columnspan=3, sticky='w')
            row += 1

        if single:
            ttk.Separator(frm).grid(row=row, column=0, columnspan=3, sticky='ew', pady=10)
            row += 1
            ttk.Label(frm, text='File name:').grid(row=row, column=0, sticky='w', pady=3)
            ttk.Entry(frm, textvariable=self.file_var).grid(row=row, column=1, sticky='ew', pady=3)
            ttk.Label(frm, text='.' + book.ext).grid(row=row, column=2, sticky='w', padx=(4, 0))
            row += 1
            quick = ttk.Frame(frm)
            quick.grid(row=row, column=1, columnspan=2, sticky='w')
            ttk.Button(quick, text='Use "Title"', command=lambda: self._fill_file('title')).pack(side='left')
            ttk.Button(quick, text='Use "Author - Title"',
                       command=lambda: self._fill_file('author_title')).pack(side='left', padx=(6, 0))
            row += 1
        else:
            ttk.Separator(frm).grid(row=row, column=0, columnspan=3, sticky='ew', pady=10)
            row += 1
            ttk.Label(frm, text='File names:').grid(row=row, column=0, sticky='nw', pady=3)
            self.pattern_var = tk.StringVar(value='keep')
            opts = ttk.Frame(frm)
            opts.grid(row=row, column=1, columnspan=2, sticky='w')
            for value, label in (('keep', 'Keep current file names'),
                                 ('title', 'Rename to "Title"'),
                                 ('author_title', 'Rename to "Author - Title"')):
                ttk.Radiobutton(opts, text=label, value=value, variable=self.pattern_var,
                                command=self._update_preview).pack(anchor='w')
            row += 1
            pv = ttk.Frame(frm)
            pv.grid(row=row, column=0, columnspan=3, sticky='nsew', pady=(6, 0))
            pv.columnconfigure(0, weight=1)
            pv.rowconfigure(0, weight=1)
            frm.rowconfigure(row, weight=1)
            self.preview = ttk.Treeview(pv, columns=('old', 'arrow', 'new'), show='headings',
                                        height=min(max(len(books), 4), 14), selectmode='none')
            self.preview.heading('old', text='Current file name', anchor='w')
            self.preview.heading('arrow', text='')
            self.preview.heading('new', text='New file name', anchor='w')
            self.preview.column('old', width=430, stretch=True)
            self.preview.column('arrow', width=30, stretch=False, anchor='center')
            self.preview.column('new', width=380, stretch=True)
            self.preview.tag_configure('same', foreground='#888888')
            self.preview.tag_configure('clash', foreground='#a05a00')
            ysb = ttk.Scrollbar(pv, orient='vertical', command=self.preview.yview)
            xsb = ttk.Scrollbar(pv, orient='horizontal', command=self.preview.xview)
            self.preview.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
            self.preview.grid(row=0, column=0, sticky='nsew')
            ysb.grid(row=0, column=1, sticky='ns')
            xsb.grid(row=1, column=0, sticky='ew')
            row += 1
            self.preview_note = ttk.Label(frm, text='', foreground='#666')
            self.preview_note.grid(row=row, column=0, columnspan=3, sticky='w')
            self.author_var.trace_add('write', lambda *a: self._update_preview())
            row += 1
            ttk.Label(frm, text='Tracking files (.sdr, .mbp, .han…) are renamed with each book, and '
                                'collections are kept.', foreground='#666', wraplength=460).grid(
                row=row, column=0, columnspan=3, sticky='w', pady=(4, 0))
            row += 1
            self._update_preview()

        btns = ttk.Frame(frm)
        btns.grid(row=row, column=0, columnspan=3, sticky='e', pady=(14, 0))
        ttk.Button(btns, text='Cancel', command=self.destroy).pack(side='right')
        ttk.Button(btns, text='Save', command=self._ok).pack(side='right', padx=(0, 6))
        self.bind('<Return>', lambda e: self._ok())
        self.bind('<Escape>', lambda e: self.destroy())

        self.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - self.winfo_height()) // 3
        self.geometry('+%d+%d' % (max(x, 0), max(y, 0)))
        self.grab_set()
        (self.title_entry if single and editable else self.author_entry).focus_set()
        self.wait_window()

    def _common_author(self):
        authors = {b.author or '' for b in self.books if b.editable}
        return authors.pop() if len(authors) == 1 else ''

    def _fill_file(self, pattern):
        author = self.author_var.get() if not self.author_entry.instate(['disabled']) \
            else (self.books[0].author or '')
        name = name_from_pattern(pattern, self.title_var.get() or self.books[0].display_name, author)
        if name:
            self.file_var.set(name)

    def _new_author(self, book):
        typed = self.author_var.get().strip()
        return typed if (typed and book.editable) else (book.author or '')

    def _update_preview(self):
        pattern = self.pattern_var.get()
        tree = self.preview
        tree.delete(*tree.get_children())
        taken = {}       # names already used in each folder by this batch
        changing = clashes = 0
        for book in sorted(self.books, key=lambda b: b.filename.lower()):
            folder = os.path.dirname(book.fullpath)
            stem = None if pattern == 'keep' else name_from_pattern(
                pattern, book.title or None, self._new_author(book))
            if not stem:
                note = '(no title stored, keeps its name)' if pattern != 'keep' else ''
                tree.insert('', 'end', values=(book.filename, '', note or book.filename), tags=('same',))
                continue
            ext = '.' + book.ext
            candidate, n = stem, 2
            used = taken.setdefault(os.path.normcase(folder), set())
            while True:
                path = os.path.join(folder, candidate + ext)
                own = os.path.normcase(path) == os.path.normcase(book.fullpath)
                if os.path.normcase(candidate + ext) not in used and (own or not os.path.exists(path)):
                    break
                candidate = '%s (%d)' % (stem, n)
                n += 1
            used.add(os.path.normcase(candidate + ext))
            new = candidate + ext
            if new == book.filename:
                tree.insert('', 'end', values=(book.filename, '=', 'unchanged'), tags=('same',))
            else:
                changing += 1
                tags = ('clash',) if candidate != stem else ()
                clashes += bool(tags)
                tree.insert('', 'end', values=(book.filename, '→', new), tags=tags)
        if pattern == 'keep':
            self.preview_note.configure(text='%d book(s) selected. File names stay as they are.' % len(self.books))
        else:
            extra = ', %d get " (2)" because the name is already taken' % clashes if clashes else ''
            self.preview_note.configure(text='%d of %d file(s) will be renamed%s.' % (changing, len(self.books), extra))

    def _ok(self):
        single = len(self.books) == 1
        title = self.title_var.get().strip() if single else None
        author = self.author_var.get().strip()
        if not single and not author:
            author = None  # left empty: don't wipe everyone's author
        filename = self.file_var.get().strip() if single else None
        pattern = None if single or self.pattern_var.get() == 'keep' else self.pattern_var.get()
        if single and title == '':
            messagebox.showerror(APP, 'The title can\'t be empty', parent=self)
            return
        if single and not filename:
            messagebox.showerror(APP, 'The file name can\'t be empty', parent=self)
            return
        if filename:
            filename = safe_filename(filename, limit=200)
        self.result = (title, author, filename, pattern)
        self.destroy()


def ctypes_shell_execute(verb, exe, args):
    """ShellExecuteW, e.g. verb='runas' to start a program as administrator."""
    import ctypes
    return ctypes.windll.shell32.ShellExecuteW(None, verb, exe, args, APP_DIR, 0)


class HandlesWindow(tk.Toplevel):
    """Lists the programs that have files/folders open on a drive, like Resource Monitor."""

    PROTECTED = {'explorer.exe', 'csrss.exe', 'wininit.exe', 'winlogon.exe', 'services.exe',
                 'lsass.exe', 'smss.exe', 'svchost.exe', 'system'}

    def __init__(self, parent, drive):
        super().__init__(parent)
        self.drive = drive
        self.results = []
        self.title('Programs using %s' % drive)
        self.geometry('900x420')
        self.transient(parent)
        frm = ttk.Frame(self, padding=10)
        frm.pack(fill='both', expand=True)
        frm.columnconfigure(0, weight=1)
        frm.rowconfigure(1, weight=1)
        self.info = ttk.Label(frm, text='Searching…', wraplength=860)
        self.info.grid(row=0, column=0, sticky='w', pady=(0, 6))

        box = ttk.Frame(frm)
        box.grid(row=1, column=0, sticky='nsew')
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(box, columns=('pid', 'path'), selectmode='browse')
        self.tree.heading('#0', text='Program', anchor='w')
        self.tree.heading('pid', text='PID')
        self.tree.heading('path', text='Open file / folder', anchor='w')
        self.tree.column('#0', width=220, stretch=False)
        self.tree.column('pid', width=70, stretch=False, anchor='center')
        self.tree.column('path', width=560, stretch=True)
        sb = ttk.Scrollbar(box, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        sb.grid(row=0, column=1, sticky='ns')

        btns = ttk.Frame(frm)
        btns.grid(row=2, column=0, sticky='ew', pady=(8, 0))
        self.refresh_btn = ttk.Button(btns, text='⟳ Search again', command=self.refresh)
        self.refresh_btn.pack(side='left')
        ttk.Button(btns, text='Close selected program…', command=self.close_program).pack(side='left', padx=6)
        if not winhandles.is_admin():
            ttk.Button(btns, text='🛡 Search as administrator', command=self.refresh_admin).pack(side='left')
        ttk.Button(btns, text='Done', command=self.destroy).pack(side='right')
        self.bind('<Escape>', lambda e: self.destroy())
        self.refresh()

    def refresh(self):
        self.tree.delete(*self.tree.get_children())
        self.info.configure(text='Searching for programs using %s… (this can take a few seconds)' % self.drive)
        self.refresh_btn.state(['disabled'])
        self.config(cursor='watch')
        box = {}

        def work():
            try:
                box['result'] = winhandles.find_open_handles(self.drive)
            except Exception as e:
                box['error'] = e

        self._wait_for(work, box)

    def refresh_admin(self):
        """Run the search elevated (Windows asks for permission) to include every program."""
        import json
        import tempfile
        out = os.path.join(tempfile.gettempdir(), 'kindelabra-handles-%d.json' % os.getpid())
        for p in (out, out + '.part'):
            if os.path.exists(p):
                os.remove(p)
        script = os.path.join(APP_DIR, 'winhandles.py')
        args = '"%s" %s --out "%s"' % (script, self.drive, out)
        ret = ctypes_shell_execute('runas', sys.executable, args)
        if ret <= 32:
            self.info.configure(text='Administrator search was cancelled.')
            return
        self.tree.delete(*self.tree.get_children())
        self.info.configure(text='Searching as administrator…')
        self.refresh_btn.state(['disabled'])
        self.config(cursor='watch')
        box = {}

        def work():
            for _ in range(600):
                if os.path.exists(out):
                    with open(out, encoding='utf-8') as f:
                        data = json.load(f)
                    os.remove(out)
                    if 'error' in data:
                        box['error'] = data['error']
                    else:
                        box['result'] = (data['results'], 0)
                    return
                time.sleep(0.1)
            box['error'] = 'no answer from the administrator search'

        self._wait_for(work, box)

    def _wait_for(self, work, box):
        t = threading.Thread(target=work, daemon=True)
        t.start()
        started = time.time()

        def poll():
            if not self.winfo_exists():
                return
            if t.is_alive():
                if time.time() - started > 60:
                    self._done('The search is taking too long. Try Resource Monitor instead '
                               '(Win+R, resmon, CPU > Associated Handles).')
                    return
                self.after(150, poll)
                return
            if 'error' in box:
                self._done('Could not search: %s\nTry Resource Monitor instead '
                           '(Win+R, resmon, CPU > Associated Handles).' % box['error'])
            else:
                self._show(*box['result'])

        poll()

    def _done(self, text):
        self.info.configure(text=text)
        self.refresh_btn.state(['!disabled'])
        self.config(cursor='')

    def _show(self, results, skipped):
        self.results = results
        for r in results:
            r['self'] = r['pid'] == os.getpid()
            label = r['name'] + ('  (Kindelabra itself)' if r['self'] else '')
            pid_iid = self.tree.insert('', 'end', iid='pid%d' % r['pid'], text=label,
                                       values=(r['pid'], r['exe']), open=True)
            for p in r['paths']:
                self.tree.insert(pid_iid, 'end', text='', values=('', p))
        if results:
            text = ('%d program(s) have something open on %s. Close them (or the window showing the '
                    'Kindle), then eject again.' % (len(results), self.drive))
        else:
            text = 'No programs have files open on %s, so it should eject now.' % self.drive
        if skipped and not winhandles.is_admin():
            text += ('\nSome system or administrator programs can\'t be checked unless Kindelabra runs as '
                     'administrator. If it still won\'t eject, those may be the cause (often antivirus or '
                     'the search indexer).')
        self._done(text)

    def close_program(self):
        sel = self.tree.selection()
        if not sel:
            self.info.configure(text='Select a program in the list first')
            return
        iid = sel[0] if sel[0].startswith('pid') else self.tree.parent(sel[0])
        r = next((x for x in self.results if 'pid%d' % x['pid'] == iid), None)
        if not r:
            return
        if r['self']:
            messagebox.showinfo(APP, 'That is Kindelabra itself. Close the main window to release the drive.',
                                parent=self)
            return
        if r['name'].lower() in self.PROTECTED:
            extra = (' Close the File Explorer window that shows the Kindle instead.'
                     if r['name'].lower() == 'explorer.exe' else '')
            messagebox.showinfo(APP, '%s is part of Windows, so Kindelabra won\'t close it.%s'
                                % (r['name'], extra), parent=self)
            return
        if not messagebox.askyesno(APP, 'Close %s (PID %d)?\n\nAny unsaved work in it may be lost.'
                                   % (r['name'], r['pid']), icon='warning', parent=self):
            return
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.run(['taskkill', '/PID', str(r['pid'])], capture_output=True, creationflags=flags)
        time.sleep(2)
        still = subprocess.run(['tasklist', '/FI', 'PID eq %d' % r['pid'], '/NH'],
                               capture_output=True, text=True, creationflags=flags).stdout
        if str(r['pid']) in still:
            if messagebox.askyesno(APP, '%s didn\'t close. Force it to close?' % r['name'],
                                   icon='warning', parent=self):
                subprocess.run(['taskkill', '/F', '/PID', str(r['pid'])], capture_output=True,
                               creationflags=flags)
                time.sleep(1)
        self.refresh()


class Tooltip:
    """Small hover tooltip for buttons."""

    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind('<Enter>', self.show)
        widget.bind('<Leave>', self.hide)

    def show(self, event=None):
        if self.tip or not self.text:
            return
        x = self.widget.winfo_rootx() + 10
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry('+%d+%d' % (x, y))
        tk.Label(tw, text=self.text, background='#ffffe0', relief='solid', borderwidth=1,
                 padx=6, pady=3).pack()

    def hide(self, event=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


def main():
    release_cwd()
    enable_hidpi()
    root = tk.Tk()
    try:
        KindleUI(root)
    except Exception:
        messagebox.showerror(APP, traceback.format_exc())
        raise
    root.mainloop()


if __name__ == '__main__':
    main()
