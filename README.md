# ProtoShare – lab protocol sharing for NadeemLab

ProtoShare lets everyone in the group write, find, improve and discuss lab
protocols in one place. It runs on **Windows and macOS** (and Linux), needs
**no server and no accounts**, and keeps every protocol in a folder the lab
already shares: a OneDrive/SharePoint, Dropbox or Box folder, or a lab network
drive.

![ProtoShare screenshot](docs/screenshot.jpg)

## Features

- **Protocol library**: title, category, status (draft / active / archived),
  tags, summary and the protocol text written in simple Markdown (headings,
  numbered steps, tables, bold, links).
- **Search** across titles, tags, reagents and the full text, with filters by
  category, status and tag.
- **Version history**: every save is a new revision with the author's name and
  a change note. You can view, compare (line by line) and restore any earlier
  revision.
- **Safe simultaneous editing**: if someone is editing a protocol you are told
  who. If two people save, the second person sees what changed and decides;
  nothing is silently overwritten.
- **Attachments**: PDFs, gel images, plate layouts, spreadsheets. Images can be
  shown inside the protocol.
- **Discussion**: comments under each protocol for tips, troubleshooting and
  results.
- **Bench mode**: `- [ ]` checklists can be ticked off while you work.
- **Print / PDF** and **export to Markdown**. **Duplicate** a protocol to make
  your own variant.
- **Deleted protocols go to a `trash` folder** in the library and can be
  recovered.

## How it works

```
 Your Mac/PC                         Shared folder (OneDrive, Dropbox, network drive…)
┌──────────────────────┐             ┌────────────────────────────────────────────┐
│ ProtoShare app       │  reads and  │ protoshare-library.json                    │
│ (runs locally, opens │◀──writes──▶ │ protocols/western-blot-3f2a/protocol.md    │
│ in your web browser) │             │                         /protocol.json     │
└──────────────────────┘             │                         /attachments/…     │
                                     │                         /history/…         │
 Colleague's Mac/PC ◀──── synced ───▶│                         /comments/…        │
                                     └────────────────────────────────────────────┘
```

Each person runs ProtoShare on their own computer. The app opens in the web
browser, but it is **only reachable from that computer** (it listens on
`127.0.0.1`), and it talks to nothing on the internet. Your sync service moves
the files between colleagues.

The files are plain Markdown and JSON, so protocols stay readable without
ProtoShare.

## Installation

### Option A: ready-made app (no Python needed)

1. Open the [Releases page](https://github.com/aftabnadim/Lab_Software/releases)
   and download **ProtoShare-Windows.zip** or **ProtoShare-macOS.zip**.
2. **Windows:** unzip, then double-click `ProtoShare.exe`. If Windows
   SmartScreen warns about an unrecognised app, click *More info → Run anyway*.
   A small black window opens; keep it open while you use ProtoShare.
3. **Mac:** unzip and drag `ProtoShare.app` to *Applications*. The first time,
   **right-click → Open → Open**, because the app isn't signed by Apple.
   The ready-made Mac app is for Apple-silicon Macs (M1 or newer). On an older
   Intel Mac, use Option B.

### Option B: run with Python (any Windows, Mac or Linux)

1. Install Python 3.9 or newer from <https://www.python.org/downloads/>
   (on Windows, tick **"Add python.exe to PATH"**).
2. Download this repository (*Code → Download ZIP*) and unzip it.
3. Double-click **`Start ProtoShare (Windows).bat`** or
   **`Start ProtoShare (Mac).command`**. On a Mac, if it says it can't be
   opened, right-click → Open once.

No extra packages are needed. ProtoShare uses only the Python standard library.

## First-time setup

**One person (e.g. the lab manager) creates the library:**

1. Create a folder in the lab's shared storage, e.g.
   `OneDrive – <University>/NadeemLab/Protocols`, and share it with the group.
2. Start ProtoShare, enter your name, choose **"Create a new library in this
   folder"** and paste the folder path.

**Everyone else:**

1. Make sure the shared folder is synced to your computer (OneDrive/SharePoint:
   *Add shortcut to My files* or *Sync*; Dropbox/Box: accept the share).
2. Start ProtoShare, enter your name, keep **"Open an existing library"**, paste
   the path of the same folder and click *Get started*.

To copy a folder path, select the folder in **Windows** File Explorer and press
`Ctrl+Shift+C`. On a **Mac**, select it in Finder and press `⌥ Option + ⌘ Cmd + C`.

## Everyday use

| Task | How |
|---|---|
| Find a protocol | Type in the search box (it searches the full text), or filter by category, status or tag |
| Write a new protocol | **+ New protocol**. A template with Purpose / Materials / Safety / Procedure is filled in |
| Improve a protocol | **Edit**, change the text, describe your change in the box at the bottom, **Save** (or `Ctrl/Cmd+S`) |
| See what changed | **History → Compare** |
| Undo a bad change | **History → Restore** (the restore is saved as a new revision, so nothing is lost) |
| Make your own variant | **Duplicate**, then edit the copy |
| Attach a file | Drag files onto the *Attachments* box. In the editor, **Insert** puts a link (or the image) in the text |
| Take it to the bench | **Print / PDF**, or tick the checkboxes on screen |
| Stop the app | **Quit** (top right) |

### Markdown cheat sheet

```markdown
## Section heading
1. Numbered step
2. Next step
   - sub-point
- [ ] Checkbox item
**bold**, *italic*, `code`
> **Caution:** wear gloves
| Reagent | Stock | Final |
|---|---|---|
| NaCl | 5 M | 150 mM |
[link text](https://example.org)
![gel](attachments/gel.png)
```

## FAQ

**What if two people edit the same protocol at the same time?**
The second person to open it sees a warning. If both save anyway, the second
person sees a comparison and can choose to keep theirs (the other version stays
in History) or discard theirs.

**What if I'm offline?**
You can keep working on the synced copy. When you come back online, your sync
service uploads your changes. If someone else changed the same protocol, the
sync service may create a "conflicted copy" file. ProtoShare points out such
files so you can merge them.

**Where are my settings stored?**
Your name and library path are stored per user:
`%APPDATA%\ProtoShare` (Windows), `~/Library/Application Support/ProtoShare`
(Mac) or `~/.config/protoshare` (Linux). The protocols themselves live only in
the shared folder.

**Backups?**
The shared folder is the database. Your cloud service's version history and
backups cover it, and ProtoShare keeps its own revision history inside it.

**Is this secure?**
The app only accepts connections from your own computer. Who can see the
protocols is decided entirely by who has access to the shared folder.

## For developers

```bash
python -m protoshare            # start (opens the browser)
python -m protoshare --help     # options: --port, --library, --no-browser
python -m unittest discover -s tests -v
```

- `protoshare/storage.py`: the file-based library (protocols, revisions,
  attachments, comments, edit locks)
- `protoshare/server.py`: local HTTP/JSON API (standard library only)
- `protoshare/static/`: the browser interface (vanilla JS, no build step)
- `.github/workflows/build.yml`: runs the tests on Windows, macOS and Linux. It
  builds `ProtoShare.exe` and `ProtoShare.app` with PyInstaller when a tag such as
  `v1.0.0` is pushed, or when the workflow is started by hand.

To publish a new release:

```bash
git tag v1.0.1 && git push origin v1.0.1
```

## License

MIT. See [LICENSE](LICENSE).
