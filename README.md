# ProtoShare – lab protocol sharing for NadeemLab

ProtoShare lets everyone in the group write lab protocols, have them reviewed
and finalized by the PI, and share files with each other. It runs on
**Windows and macOS** (and Linux), needs **no server**, and keeps everything
in folders the lab already shares on OneDrive/SharePoint, Dropbox, Box or a
network drive.

![A reviewer looking at a draft submitted for review](docs/screenshot.jpg)

## Features

**Write → review → finalize**
- Students and members write protocols as **drafts**. Each person sees only
  their own drafts; reviewers (the PI) see all of them.
- **Submit for review**: the reviewer can edit the draft, comment, or click
  **Request changes** to send it back with feedback.
- **Publish (finalize)**: the reviewer publishes the draft, and it becomes a
  finalized protocol that everyone in the lab can see.
- On a finalized protocol, anyone can click **Suggest changes**. This starts a
  draft of the next version, which goes through the same review. Reviewers can
  compare it line by line with the current version before publishing.
- Only reviewers can edit or delete finalized protocols. This is enforced by
  the folder permissions themselves, not just by the app (see
  [How it works](#how-it-works)).

**Shared files (any format)**

![The shared files page](docs/files.jpg)

- Share images, PDFs, Excel sheets, Word documents, slides, instrument data or
  any other file with the whole lab, with a description and category.
- Images, PDFs and text open in the browser. Other files download and open in
  their usual program (Excel, Word…).
- The person who uploaded a file can edit its details, replace it with a new
  version (old versions are kept) or delete it.
- **Reviewers can lock a file.** Once locked, nobody can edit, replace or
  delete it until a reviewer unlocks it.

**People and email addresses**
- Everyone signs in with their **name and email address**, and the address
  must be valid. Everything they write, upload or approve is recorded under
  their email.
- Reviewers can limit the library to university addresses (e.g. `umu.se`).
- Reviewers see a **People** page listing everyone who uses the library, with
  their email, role and when they were last active.

**Protocols**
- Markdown text with headings, numbered steps, tables, checklists to tick at
  the bench, and images.
- Search across all text, and filter by category, tag or status (finalized,
  drafts, waiting for review, archived).
- Full **version history** with line-by-line comparison and restore.
- Attachments, a discussion thread on every protocol, **Print / PDF**, and
  **Export to Markdown**.
- Safe simultaneous editing: you're warned when someone else is editing, and
  nothing is silently overwritten.

## How it works

ProtoShare uses **two shared folders**:

| Folder | What it holds | Students & members | Reviewers |
|---|---|---|---|
| `NadeemLab Protocols` (the **library**) | finalized protocols, locked files | **Can view** | Can edit |
| `NadeemLab Protocols - Workspace` | drafts, shared files, discussions, people list | Can edit | Can edit |

Students only have *view* access to the library, so OneDrive/Dropbox itself
stops them from changing finalized protocols or locked files. ProtoShare
locks a file by moving it into the library, and unlocks it by moving it back.

Each person runs ProtoShare on their own computer. The app opens in the web
browser, is **only reachable from that computer** (it listens on
`127.0.0.1`), and doesn't connect to anything on the internet. The sync
service moves the files between colleagues. Everything is stored as plain
Markdown, JSON and your original files, so nothing is locked inside the app.

## Installation

### Option A: ready-made app (no Python needed)

1. Open the [Releases page](https://github.com/aftabnadim/Lab_Software/releases/latest)
   and download **ProtoShare-Windows.zip** or **ProtoShare-macOS.zip**.
2. **Windows:** unzip and double-click `ProtoShare.exe`. If SmartScreen warns
   about an unrecognised app, click *More info → Run anyway*. Keep the small
   black window open while you use ProtoShare.
3. **Mac:** unzip and drag `ProtoShare.app` to *Applications*. The first time,
   **right-click → Open → Open**, because the app isn't signed by Apple.
   The ready-made Mac app is for Apple-silicon Macs (M1 or newer). On an Intel
   Mac, use Option B.

### Option B: run with Python (any Windows, Mac or Linux)

1. Install Python 3.9+ from <https://www.python.org/downloads/>. On Windows,
   tick **"Add python.exe to PATH"**.
2. Download this repository (*Code → Download ZIP*) and unzip it.
3. Double-click **`Start ProtoShare (Windows).bat`** or
   **`Start ProtoShare (Mac).command`**.

## Setup

### For the PI (once)

1. In OneDrive/SharePoint (or Dropbox/Box), create a folder, e.g.
   `NadeemLab Protocols`.
2. Start ProtoShare, enter your **name and email**, choose **"Create a new
   library in this folder"** and paste the folder's path. ProtoShare creates a
   second folder next to it, `NadeemLab Protocols - Workspace`, and makes you
   the reviewer.
3. Share the two folders:
   - `NadeemLab Protocols`: students and members **Can view**, other
     reviewers **Can edit**.
   - `NadeemLab Protocols - Workspace`: everyone **Can edit**.
4. Optional, in **Settings → Reviewers and access**:
   - add other reviewers by email (e.g. a postdoc);
   - set **allowed email domains** (e.g. `umu.se`) so only university
     addresses can use the library.

### For students and members

1. Accept both shares and add **both folders** to your computer. In
   OneDrive/SharePoint use *Add shortcut to My files* (or *Sync*). Keep the
   two folders side by side.
2. Start ProtoShare and enter your **name** and **university email address**.
3. Keep **"Open an existing library"**, paste the path of the
   `NadeemLab Protocols` folder (not the Workspace) and click *Get started*.

To copy a folder path: on **Windows**, select the folder in File Explorer and
press `Ctrl+Shift+C`. On a **Mac**, select it in Finder and press
`⌥ Option + ⌘ Cmd + C`.

## Everyday use

| I want to… | Student / member | Reviewer (PI) |
|---|---|---|
| Write a new protocol | **+ New protocol** → write → **Submit for review** | same, then **Publish** it yourself |
| Review a draft | – | Home shows **Waiting for your review**. Open the draft, then **Edit**, comment, **Request changes** or **Publish (finalize)** |
| Improve a finalized protocol | **Suggest changes** → edit → **Submit for review** | **Edit** it directly, or publish someone's suggestion |
| Share an image, PDF or Excel file | **Files** → drop the file in | same |
| Protect a file | – | **Files** → **🔒 Lock** (and **🔓 Unlock**) |
| See who uses the library | – | **Settings → See everyone who uses the library** |
| Undo a change | – | **History → Restore** |
| Take a protocol to the bench | **Print / PDF**, or tick the checkboxes on screen | same |

### Markdown cheat sheet

```markdown
## Section heading
1. Numbered step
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

**Can students see each other's drafts?**
Not in ProtoShare: each student sees only their own drafts, and reviewers see
all of them. The draft files are in the Workspace folder, which everyone can
edit, so someone who browses that folder directly could open them. Don't put
anything there that must stay secret from other lab members.

**Does ProtoShare verify that people own their email address?**
It checks that the address is valid and, if you set allowed domains, that it
belongs to the university. It cannot send a confirmation code, because it has
no mail server. The real protection is that only people you shared the
folders with can reach the protocols at all, and students can't change
finalized protocols or locked files whatever they type.

**What if two people edit at the same time?**
The second person to open the item gets a warning. If both save, the second
person sees a comparison and chooses whether to keep their version. The
other version stays in History.

**What if I'm offline?**
Keep working. Your sync service uploads the changes when you're back online.
If it creates a "conflicted copy" file, ProtoShare points it out.

**Where are my settings stored?**
Your name, email and folder paths are kept in `%APPDATA%\ProtoShare`
(Windows), `~/Library/Application Support/ProtoShare` (Mac) or
`~/.config/protoshare` (Linux).

**Backups?**
The two shared folders are the database. Your cloud service's version
history covers them, and ProtoShare keeps its own revision history and trash
folders inside them.

## For developers

```bash
python -m protoshare            # start (opens the browser)
python -m protoshare --help     # options: --port, --library, --no-browser
python -m unittest discover -s tests -v
```

- `protoshare/storage.py`: the library, workspace, review workflow
  (`publish_draft`), shared files with locking, and the people list.
- `protoshare/server.py`: the local HTTP/JSON API with role checks. It uses
  only the standard library.
- `protoshare/static/`: the browser interface (plain JavaScript, no build
  step).
- `.github/workflows/build.yml`: runs the tests on Windows, macOS and Linux.
  When a tag like `v1.1.0` is pushed, it builds `ProtoShare.exe` and
  `ProtoShare.app` and attaches them to the release.

## License

MIT. See [LICENSE](LICENSE).
