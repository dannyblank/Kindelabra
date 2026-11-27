# Kindelabra

Manage the collections, books and files on an older Kindle from your PC over USB. You can organise collections, move, rename and delete books, fix titles and authors, and find out what's stopping the Kindle from ejecting.

This is a Python 3 rewrite of [Richard Peng's Kindelabra](https://github.com/richardpeng/Kindelabra) (last updated 2013). The original only did collections and needed Python 2 and PyGTK, which are hard to install today. This version uses Tkinter, which comes with Python, and adds a lot more.

## Which Kindles does it work on?

| Kindle | Works? |
|---|---|
| Kindle 2, Kindle DX | Untested
| Kindle 3 / Kindle Keyboard | ✅ (AZW3 books need firmware 3.4 or newer) |
| Kindle 4 (non-touch) | Untested
| Kindle Touch, Paperwhite, Voyage, Oasis, Basic, Scribe and newer | ❌ |

Newer Kindles keep collections in an internal database instead of `system/collections.json`, so no PC tool can edit them over USB (unless the Kindle is jailbroken).

<img width="1672" height="750" alt="image" src="https://github.com/user-attachments/assets/64bed7ec-e15a-4678-84e9-c8f32d2b6884" />


## Getting started

1. Install [Python 3.8 or newer](https://www.python.org/downloads/). Tkinter is included with the python.org installer. Nothing else is needed.
2. Download this repository (green **Code** button → **Download ZIP**) and unzip it.
3. Plug in your Kindle and double-click **`Kindelabra.pyw`**, or run `python Kindelabra.pyw` in a terminal.

The Kindle is found automatically. If it isn't, click **Browse…** and pick its drive.

## How to use it

Books on the Kindle are on the left, collections on the right.

### Collections
- **Add books to a collection:** select books (or a whole folder) on the left and a collection on the right, then click **Add →** or double-click a book. You can also right-click the books → **Add to collection**.
- **Remove a book:** select it inside a collection and press **Delete**.
- **New / rename / delete a collection:** **Ctrl+N**, **F2**, or select it and press **Delete**.
- **Save:** press **Ctrl+S**. A dated backup of the old `collections.json` is kept in the Kindle's `system` folder, and **Open backup…** restores one.

### Books and files
- **Move books between folders:** select them, then **Move to folder…** or right-click → **Move to folder**. Moved books stay in their collections.
- **New folder:** use the **New folder…** button, or right-click a folder or an empty space.
- **Rename / edit (F2):**
  - change the title and author the Kindle shows (non-DRM `.mobi`, `.azw`, `.azw3`, `.prc`)
  - rename the file, with **"Title"** and **"Author - Title"** buttons that fill in the name for you
- **Bulk rename:** select several books and press **F2** to rename them all to "Title" or "Author - Title". A table shows every old and new name side by side before anything changes. You can set the same author on all of them at the same time.
- **Delete from Kindle:** select books and press **Delete**. You're asked to confirm first, because the Kindle has no recycle bin.

### Finding things
- Columns for **Title**, **Author**, **File name** and **In collections**. Click a header to sort.
- **Search box:** filters by title, author or file name.
- **"Only books in no collection"** shows what you haven't sorted yet.
- Files the Kindle 3 can't open (EPUB, KFX) are shown in **orange**. Leftover Kindle data files (`.sa`, `.pdr`, `.eal`…) are shown in **grey**, and you can move or delete them.

### Finishing up
1. Click **⏏ Eject**.
2. Unplug the Kindle and restart it. Either slide the power switch and hold it for about 15 seconds, or go to **Home → Menu → Settings**, press **Menu** again, and choose **Restart**.
3. Your new collections and titles appear after the restart.

### Kindle won't eject?
Click **Who is using it?** It lists every program that has a file or folder open on the Kindle, with its name, PID and the files, like Resource Monitor's "Associated Handles" search.
- **Search as administrator** includes system programs such as antivirus and the search indexer.
- **Close selected program…** closes a program for you. It won't close parts of Windows itself.

## Good to know

- **Collections follow your books.** The Kindle tracks sideloaded books by their file path. Moving or renaming a book in Kindelabra updates its collections automatically. Doing it in Windows Explorer drops the book from its collections.
- **Tracking files follow your books.** The Kindle keeps reading position, notes and page numbers in files next to each book: the `.sdr` folder plus `.mbp`, `.apnx`, `.han` and similar files. These move, get renamed and get deleted along with their book, so you don't lose your place.
- **Folders don't appear on the Kindle 3.** It lists all books together, so folders only help you keep things tidy on the PC. Use collections to organise what you see on the Kindle.
- **Amazon books with DRM** can be moved and put in collections, but their title and author can't be edited.

## What changed from the original

### The original (v0.2, Richard Peng)
- A Python 2 program with a PyGTK (GTK 2) window.
- Opened the Kindle's `system/collections.json` and showed books and collections side by side.
- Could create, rename and delete collections, add and remove books, undo unsaved changes, and save with a timestamped backup.
- Read titles and Amazon IDs from MOBI, AZW, PRC, Topaz and Kindlet files.
- Identified sideloaded books by a SHA-1 hash of their path on the Kindle (`/mnt/us/documents/...`), and Amazon books by `#ASIN^type`, the same way the Kindle does.

### What this version adds

**Runs on modern systems**
- Ported to Python 3, with a Tkinter window instead of PyGTK. There's nothing extra to install.
- Finds the Kindle drive automatically.
- Looks sharp on high-DPI screens.
- Asks before closing if you have unsaved changes.

**Collections**
- Right-click menus, keyboard shortcuts (Ctrl+S, Ctrl+N, F2, Delete, F5, Ctrl+F) and tooltips.
- A count of how many collections each book is in, plus a filter for books in no collection.
- Amazon books that are in a collection but not on the device are shown greyed out. The original hid them silently.
- **Open backup…** restores an earlier `collections.json`.

**Managing books and files (new)**
- Move books between folders and create new folders. Empty folders are cleaned up afterwards.
- Delete books from the Kindle, with a confirmation that lists what will be deleted.
- Rename book files, and edit the title and author stored inside MOBI/AZW/AZW3/PRC books. The edited book is written to a new copy, checked, and only then swapped in.
- Bulk rename to "Title" or "Author - Title", with a full side-by-side preview. Name clashes get " (2)".
- Collections are updated automatically whenever a book moves or is renamed.
- The Kindle's tracking files (reading position, notes, page numbers) move, rename and get deleted with their book. This includes renaming the files inside the `.sdr` folder.

**Seeing what's on the Kindle**
- Author and File name columns, sortable columns, and search by title, author or file name.
- Every file is listed, including empty folders. Unsupported formats (EPUB, KFX) and leftover data files are clearly marked.
- AZW3 is supported, because the Kindle Keyboard reads it on firmware 3.4 and newer.
- Authors are read from MOBI/AZW/AZW3, Topaz and most PDFs. Titles are read from PDFs too.

**Ejecting**
- **⏏ Eject** button.
- **Who is using it?** finds the programs keeping the drive busy, optionally as administrator, and can close them.
- Fixed Kindelabra itself keeping the drive busy: Windows file dialogs used to switch its working folder to the Kindle.

**Bugs fixed from the original**
- It crashed when a collection held an Amazon book that wasn't on the device.
- It wrote broken `#ASIN^None` entries for books with an Amazon ID but no content type.
- It left book files open after reading them.
- Book paths are now worked out relative to the Kindle's root. The old pattern match could produce the wrong ID for nested folders.
- Saving now writes to a temporary file first, so unplugging mid-save can't leave a half-written `collections.json`.
- More robust MOBI header parsing: it checks the EXTH flag, handles the text encoding, and reads repeated author records.

## Files

| File | What it does |
|---|---|
| `Kindelabra.pyw` | The program (the window and everything you click) |
| `kindle.py` | Reads the Kindle's files and collections; moves, renames and deletes books |
| `ebook.py` | Reads and edits book details (MOBI/AZW/AZW3, Topaz, Kindlet, PDF) |
| `winhandles.py` | Windows only: finds programs with files open on a drive. Also works on its own: `python winhandles.py G:` |

## Credits and license

The original Kindelabra was written by [Richard Peng](https://github.com/richardpeng/Kindelabra) and released under the GNU General Public License version 2. This version is released under the same license.

Read the full license text at [gnu.org/licenses/old-licenses/gpl-2.0.html](https://www.gnu.org/licenses/old-licenses/gpl-2.0.html). In short, you can use, change and share this program, but changed versions must stay under GPL v2 and include their source code. It comes with no warranty.
