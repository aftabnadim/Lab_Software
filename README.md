# ProtoShare – lab protocol sharing for NadeemLab

ProtoShare lets everyone in the group write lab protocols, have them reviewed
and finalized by the PI, and share files with each other. It runs on
**Windows and macOS** (and Linux), needs **no server**, and stores everything on
the lab's **OneDrive** or **Google Drive** (Dropbox, Box or a network drive
work too).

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

ProtoShare connects to **OneDrive** or **Google Drive** through their desktop
apps, which keep a synced copy of your drive on your computer. Everything
ProtoShare saves (protocols, drafts, uploaded images, PDFs and Excel files)
lands in that folder and is uploaded to the drive automatically. You never
type a password into ProtoShare.

Install the desktop app first (most universities already have it):
- **OneDrive:** built into Windows. On a Mac, install *OneDrive* from the App
  Store and sign in with your university account.
- **Google Drive:** install
  [Google Drive for desktop](https://www.google.com/drive/download/) and sign in.

### For the PI (once)

1. Start ProtoShare and enter your **name and email**.
2. Under **Connect the lab's storage**, click your drive (e.g.
   *OneDrive – Umeå universitet* or *Google Drive – My Drive*). ProtoShare
   finds it by itself.
3. Browse to where the lab's folders should go (use **New folder** if you
   like), type a library name such as `NadeemLab Protocols` and click
   **Create library here**. ProtoShare creates two folders,
   `NadeemLab Protocols` and `NadeemLab Protocols - Workspace`, and makes you
   the reviewer.
4. Share the two folders. **Settings → Sharing with the lab** shows the exact
   steps for your drive:

   | Folder | OneDrive | Google Drive |
   |---|---|---|
   | `NadeemLab Protocols` (library) | students **Can view**, other reviewers **Can edit** | students **Viewer**, other reviewers **Editor** |
   | `NadeemLab Protocols - Workspace` | everyone **Can edit** | everyone **Editor** |

5. Optional, in **Settings → Reviewers and access**:
   - add other reviewers by email (e.g. a postdoc);
   - set **allowed email domains** (e.g. `umu.se`) so only university
     addresses can use the library.

> **Google Drive:** create the folders in **My Drive** and share them, as
> above. Don't use a Google *shared drive*: there, every member has the same
> access to all folders, so students could change finalized protocols.

### For students and members

1. Open the share invitations for **both folders** and add them to your drive:
   - OneDrive: **Add shortcut to My files**.
   - Google Drive: right-click the folder in *Shared with me* →
     **Organize → Add shortcut** → *My Drive*.

   Put both shortcuts in the same place so the folders sit side by side.
2. Start ProtoShare and enter your **name** and **university email address**.
3. Your lab's library appears under **Libraries on this computer**. Click
   **Open this library**. (If it isn't listed, click your drive and browse
   to the `NadeemLab Protocols` folder, then **Open**.)

Now anything you write or share in ProtoShare (drafts, images, PDFs, Excel
sheets…) is saved to the lab's Workspace folder on the drive and synced to
everyone.

Without the desktop apps you can still type a folder path under **Enter a
folder path instead** (e.g. a Dropbox or network-drive folder).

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

**I don't see the OneDrive / Google Drive option.**
- Make sure the drive's desktop app is installed and signed in: on Windows,
  the OneDrive cloud icon by the clock; on a Mac, OneDrive or Google Drive
  in the menu bar.
- If a library is already open, the drive option is under
  **Settings → Storage → Connect to OneDrive or Google Drive**.
- After updating ProtoShare, close the old ProtoShare window (or click
  *Quit*). Version 1.2.1 and newer close an older running copy by
  themselves.

**Can ProtoShare sign in to OneDrive or Google Drive directly?**
No. It uses the drive's desktop app, which already handles sign-in, offline
work and syncing. This keeps your password out of ProtoShare and needs no
setup by the university's IT department.

**Where are my files on the drive?**
Protocols are in the library folder, and drafts, discussions and shared files
are in the Workspace folder, as ordinary files you can also open in OneDrive
or Google Drive on the web.

**What if I'm offline?**
Keep working. The drive app uploads the changes when you're back online.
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
- `protoshare/drives.py`: finds OneDrive and Google Drive folders on Windows
  and macOS, and looks for libraries on them.
- `protoshare/static/`: the browser interface (plain JavaScript, no build
  step).
- `.github/workflows/build.yml`: runs the tests on Windows, macOS and Linux.
  When a tag like `v1.1.0` is pushed, it builds `ProtoShare.exe` and
  `ProtoShare.app` and attaches them to the release.

## License

MIT. See [LICENSE](LICENSE).
