# mediatools

**Keeps a dynamically growing video collection manageable on Linux - on disk
space first.** Shrink videos to HEVC without losing track of what is done,
review short clips in batches, build flat hard-link views of deeply nested
folder trees, back everything up to a second disk **without duplicating hard
links**, and keep versioned snapshots of it with rsnapshot.

[![tests](https://github.com/peddanet/mediatools/actions/workflows/tests.yml/badge.svg?branch=develop)](https://github.com/peddanet/mediatools/actions/workflows/tests.yml)
![python](https://img.shields.io/badge/python-3.12%2B-blue)
![platform](https://img.shields.io/badge/platform-Linux-lightgrey)
![license](https://img.shields.io/badge/license-MIT-green)

```text
mediatools shrink    re-encode videos to HEVC in place, tracked per directory
mediatools estimate  what shrinking could still free, by level, length and bit rate, and how long
mediatools queue     shrink jobs that run one after the other (also proposed by estimate)
mediatools progress  read-only report: which videos are already shrunk
mediatools triage    open short clips in batches, close a window to discard it
mediatools broken    set damaged videos aside, then play, repair, keep or delete them
mediatools flatten   one flat folder of hard links per unit (<unit>/_flat)
mediatools sync      rsync backup that keeps hard links and never deletes
mediatools snapshot  versioned backups with rsnapshot on a removable disk
mediatools config    one local file for paths and names (kept outside the repo)
mediatools rename-db rename shrink databases: rename-db OLD NEW [PATH]
mediatools db-check  find (--fix: repair) shrink databases shared by directories
mediatools duplicates report identical files and likely copies; --link: hard links
mediatools gif       animated GIFs become AV1 videos: report, --convert, --commit
                     (as a shrink run: mediatools shrink --media gif, then --accept)
mediatools where     where configuration, logs, state and data are kept
```

---

## Contents

- [In one minute](#in-one-minute)
- [Typical folder layout](#typical-folder-layout)
- [Safety model](#safety-model)
- [Installation](#installation)
- [First steps](#first-steps)
- [Subcommands](#subcommands)
  - [shrink](#shrink) · [progress](#progress) · [triage](#triage) · [broken](#broken) · [flatten](#flatten) · [sync](#sync) · [snapshot](#snapshot)
- [Configuration](#configuration)
- [How the pieces fit together](#how-the-pieces-fit-together)
- [Data directory](#data-directory)
- [Exit codes](#exit-codes)
- [FAQ](#faq)
- [Development](#development)
- [License](#license)

---

## In one minute

You keep a large local collection of videos and pictures, sorted into one
folder per source, that keeps growing - recordings, footage, downloads, any
mix. After some months the collection has the usual problems:

| Problem | Command | Result |
|---|---|---|
| The disk is full of large H.264 videos | `shrink` | HEVC re-encode, often half the size or less, same file name |
| How much is still left to shrink? | `progress` | read-only report with a time estimate |
| Many short clips you never wanted | `triage` | watch them in batches, close a window to discard the clip |
| Some videos do not decode (cut-off or damaged downloads) | `broken` | set aside in `_broken`, measured, repaired where possible, otherwise deleted |
| Every file is buried four or five folder levels deep | `flatten` | one flat folder of hard links per project, no extra space |
| The backup turns hard links into full copies, or deletes too much | `sync`, `snapshot` | rsync backup that keeps hard links; versioned snapshots |

**The key idea:** a tool that fills the collection (a download or sync tool)
usually decides by *file name* whether it already has a file. mediatools therefore never takes a name away. A shrunk video keeps
its name, a discarded clip leaves an empty placeholder under its name, a flat
view consists of additional names (hard links), and `sync` never deletes. The
next run of that tool fetches only what is really new - not the large originals
again, not the clips you discarded.

> **Before you start:** `shrink` re-encodes *lossy* and then replaces the
> original. There is no undo except a backup. Make a backup first (`sync` or
> `snapshot`) and try `shrink --keep-copies` on a test folder to judge the
> quality - see [First steps](#first-steps).

```text
mediatools shrink    re-encode videos to HEVC in place, tracked per directory
mediatools estimate  what shrinking could still free, by level, length and bit rate, and how long
mediatools queue     shrink jobs that run one after the other (also proposed by estimate)
mediatools progress  read-only report: which videos are already shrunk
mediatools triage    open short clips in batches, close a window to discard it
mediatools broken    set damaged videos aside, then play, repair, keep or delete them
mediatools flatten   one flat folder of hard links per unit (<unit>/_flat)
mediatools sync      rsync backup that keeps hard links and never deletes
mediatools snapshot  versioned backups with rsnapshot on a removable disk
mediatools config    one local file for paths and names (kept outside the repo)
mediatools rename-db rename shrink databases: rename-db OLD NEW [PATH]
mediatools db-check  find (--fix: repair) shrink databases shared by directories
mediatools duplicates report identical files and likely copies; --link: hard links
mediatools gif       animated GIFs become AV1 videos: report, --convert, --commit
                     (as a shrink run: mediatools shrink --media gif, then --accept)
mediatools where     where configuration, logs, state and data are kept
```

## Typical folder layout

mediatools makes no assumption about a particular platform. It works on a
**collection root** whose direct sub-directories are called **units** (one per
project, source or channel); everything below a unit may be nested
arbitrarily (illustrative example):

```text
collection/                      <- collection root ([collection] root)
└── projectA/                    <- unit
    ├── 2024/2024-05-01 session/Videos/making_of_part1.mp4
    ├── 2024/stills/Images/cover_2024.jpg
    ├── extras/...
    └── _flat/                   <- created by flatten: hard links of all media
```

At a few hundred thousand files the three pain points of the table above add
up: disk space, browsing and backups. `mediatools` addresses each with one
subcommand, and all subcommands share one set of rules (which directories are
never entered, how files are identified, where logs go).

## Safety model

| Rule | Where it is enforced |
|---|---|
| Originals are replaced only by a **validated** encode (exit code, video stream, duration) | `shrink` |
| Copy-back and database entry are never separated by an interruption | `shrink` |
| `_flat`, `newShrinkedFiles` and `_broken` are never entered by any scan | all |
| `flatten` writes **only** inside `<unit>/_flat/`; originals are never touched | `flatten` |
| Nothing is removed without an explicit confirmation; default is the trash | `triage` |
| A player that exits immediately is treated as an error, its file is kept | `triage` |
| A damaged video moves aside under all its names and can be put back exactly (manifest) | `broken` |
| A repair replaces a damaged video only after a full decode without errors | `broken` |
| `rsync --delete` is **never** used; target-only files are reported, not removed | `sync` |
| A newer file on the receiving side is never overwritten (`rsync -u`) | `sync` |
| Empty placeholders are never copied over a full file (`rsync --min-size=1`) | `sync` |
| Every run writes a time-stamped log; every flatten run a reversible plan | all |
| `snapshot` refuses to adopt or sync a directory that is not a copy of the source (dry-run probe) | `snapshot` |
| `snapshot` aborts if a run would remove more files than `max_deletions` from the newest snapshot | `snapshot` |
| `snapshot base` keeps an existing copy as permanent base: never written, renamed or copied; runs link unchanged files to it | `snapshot` |
| `snapshot restore` asks before it removes anything (`--delete`) and keeps hard links | `snapshot` |

## Installation

Everything except the system packages in step 1 runs as a **normal user**.

### 1. System packages

| Tool | Needed by | Debian/Ubuntu package |
|---|---|---|
| Python ≥ 3.12 (standard library only) | all | `python3` |
| ffmpeg ≥ 5.1, ffprobe with libx265 | shrink, triage, broken | `ffmpeg` |
| VLC or mpv | triage, broken | `vlc` / `mpv` |
| gio (trash) | triage, broken | `libglib2.0-bin` |
| rsync ≥ 3.0 | sync, snapshot | `rsync` |
| rsnapshot ≥ 1.4 | snapshot | `rsnapshot` |
| git, Python venv module | installation option A | `git`, `python3-venv` |
| pipx | installation option B | `pipx` |
| Tk for Python | gui | `python3-tk` |

```bash
sudo apt install ffmpeg vlc libglib2.0-bin rsync rsnapshot git python3-venv python3-tk
ffmpeg -hide_banner -encoders | grep libx265      # must print a libx265 line
```

`sudo` is needed because apt writes to `/usr` and the package database. You
only need the packages of the subcommands you use.

Hard links require a Linux file system such as ext4, btrfs or XFS on both
sides of a `sync`. exFAT, FAT and NTFS cannot store hard links.

### 2. Install a release

mediatools is always installed from a **release tag** (`vX.Y.Z`) on GitHub,
never from the working files of a clone. `mediatools --version` therefore
shows exactly the release you installed.

**Option A - installer (recommended)**

```bash
cd ~/Downloads && curl -fsSLO https://raw.githubusercontent.com/peddanet/mediatools/main/install.sh
bash install.sh                  # newest release; bash install.sh --list shows all
~/.local/bin/mediatools --version   # e.g. "mediatools 1.14.0"
```

The installer needs `git` and the Python venv module
(`sudo apt install git python3-venv`). It

1. reads the release tags from GitHub and picks the newest one (or the one
   given: `bash install.sh v1.2.0`),
2. installs that release into a virtual environment of its own,
   `~/.local/share/mediatools/venv`,
3. links the command to `~/.local/bin/mediatools` (`BIN_DIR=<folder> bash
   install.sh` for another place; the folder must be in `PATH`; Ubuntu puts
   `~/.local/bin` into `PATH` at login if it exists then, so a first
   installation needs one logout and login),
4. checks that the installed program reports the version of the tag,
5. moves an installation of releases before 1.14.0
   (`~/scripts/mediatools.d/venv`, link `~/scripts/mediatools`) out of the
   way - only what an earlier `install.sh` created: the old venv is removed
   when no process runs from it any more, the old link first points to the
   new release and goes away at a later run once `~/.local/bin` is in
   `PATH`.

**Update** to the newest release: `mediatools update` (or run
`bash install.sh` again). Developers who receive patch archives
(`mediatools-feature-<name>.tar.gz` in `~/Downloads`) use the same
command: after installing a newer release it applies the archives in the
clone (`~/Projects/mediatools`) and releases them with `tools/release.sh`
(details in the developer documentation).
**Remove**: `rm -rf ~/.local/share/mediatools/venv ~/.local/bin/mediatools`
(configuration, logs and data stay; `mediatools where` shows where).

**Option B - pipx**

```bash
pipx ensurepath                  # once: puts ~/.local/bin into PATH, then open a new terminal
pipx install git+https://github.com/peddanet/mediatools.git@v1.2.0
```

Replace `v1.2.0` with the newest tag from the
[releases](https://github.com/peddanet/mediatools/tags). Update by
installing the new tag with `pipx install --force ...@vX.Y.Z`; remove with
`pipx uninstall mediatools`.

Ubuntu 24.04 and later block `pip install --user` for the system Python
(PEP 668); both options use a virtual environment instead.

### 3. Where mediatools keeps its files

mediatools follows the
[XDG Base Directory Specification](https://specifications.freedesktop.org/basedir/latest/):
configuration in `~/.config/mediatools`, logs and runtime state in
`~/.local/state/mediatools`, kept data and the installed release (option
A, `venv/`) in `~/.local/share/mediatools`, re-creatable caches in
`~/.cache/mediatools`.
`mediatools where` prints every place; details in
[Data directory](#data-directory). To keep everything in one folder
instead, set `MEDIATOOLS_HOME` **before** installing, for example in
`~/.profile`:

```bash
echo 'export MEDIATOOLS_HOME="$HOME/mediatools-data"' >> ~/.profile
```

## First steps

Nothing below changes a file until you confirm a question.

```bash
mediatools config --set collection.root=~/Videos/collection   # your collection root
mediatools config                                             # check the effective values
mediatools progress                                           # how much is still H.264?
mediatools triage --dry-run --max-seconds 30                  # how many short clips, how long?
mediatools flatten --dry-run                                  # what would _flat contain?
```

Judge the shrink quality on a copy before touching the collection:

```bash
mkdir -p ~/shrinktest && cp ~/Videos/collection/projectA/some/video.mp4 ~/shrinktest/
mediatools shrink --keep-copies ~/shrinktest                  # result in ~/shrinktest/newShrinkedFiles/
```

`--keep-copies` leaves the originals untouched and records nothing. Compare
both files in a player; if the quality is too low, use a smaller `--crf`
(for example 24).

Then make a backup and start the real work:

```bash
mediatools sync                          # back up; asks for the disk, shows a dry run first
mediatools triage --max-seconds 30       # discard unwanted short clips first
mediatools shrink                        # asks, then runs in the background; 'mediatools stop' stops cleanly
mediatools flatten                       # create the flat hard-link views
```

Every command also accepts an explicit path instead of `[collection] root`.

## Subcommands

### gui

`mediatools gui` opens the monitor window with menus for every further
command (since 1.25.0); everything the
command line can do, the window can do as well:

![mediatools gui: the main window](docs/img/gui_shrink.png)

* **Main window**: the state of the running shrink (as `status` and
  `attach` show it, also for a run started in a terminal), its progress
  lines with a progress bar, the space read, written and freed by all runs,
  the queue, the end of its log, and the buttons *Stop after current file*,
  *Abort now* and *Reload installed release*. *New job...* opens the shrink
  form for videos or GIFs; its options scroll, and *Close* asks before it
  drops changes that were neither run, queued nor saved (since 1.32.1).
  The shrink keeps running when the window is closed.
* **Review GIF results** (menu Jobs, and the button *Review N GIFs...* while
  GIFs wait; since 1.28.0, by job since 1.28.1): every shrink job with its
  waiting GIFs; choose one, read what it does and did, and see its
  converted GIFs per folder; play GIF and video side by side; accept or
  reject (keep the GIF, delete the video) the selection, one folder or the
  whole job; accept names every GIF it leaves and why.
* **Menu Jobs**: triage, broken, flatten, sync, duplicates, gif, snapshot;
  **menu Reports**: progress, estimate, savings; **menu Maintenance**:
  *Settings...*, *Check databases...* (db-check), *Rename databases...*
  (rename-db), *Log and report files...*, *Update...* and the application
  menu entry. Each opens a window of its own: a form with a field per
  option (the fields scroll, since 1.32.1), the command line that will run (*Copy command* puts it on the
  clipboard), *Run*, and *Preview* for commands with `--dry-run`, `--list`
  or `--report-only`; *savings* shows the freed space per session or per
  day, *files* lists logs, reports, flatten plans and state files (*Use as
  flatten undo plan* puts a plan into the flatten form). *Close* only hides
  such a window; a command running in it goes on.
* **Settings** (since 1.27.0, Ctrl+,): `mediatools.ini` in sections with a
  field per key, checked like the commands check it; *Save* writes only the
  changed keys and keeps the comments of the file; *Edit file...* opens the
  file as text. The sections *Privacy* (deny and allow list, opened with the
  desktop's text editor) and *Folders* (what `mediatools where` prints)
  belong to it as well.

The forms are read from the command line itself, so they always have the
same options. Every command runs as `python -m mediatools ...` with the
interpreter of the GUI and shows its output live; questions such as
`[y/N]` are answered in the *Answer* line. *Cancel* acts like Ctrl+C, a
second click terminates the command. A command that may change files
starts only after a confirmation that shows its command line. The values of
the last run of each form are kept in `state/gui.json`.

```bash
mediatools gui                    # open the window
mediatools gui --install-desktop  # add mediatools to the application menu
mediatools gui --remove-desktop   # remove it again
```

The menu entry is the file `~/.local/share/applications/mediatools.desktop`
(freedesktop.org standard) with the mediatools icon in
`~/.local/share/icons/hicolor`; it starts `~/.local/bin/mediatools gui`. The
GUI menu *mediatools > Add to application menu* does the same. The GUI
needs a graphical session and the package `python3-tk`
(`sudo apt install python3-tk`); without them `mediatools gui` says what is
missing.

### shrink

Re-encodes every video below `PATH` with libx265 and **keeps the file
name**, so download tools that skip existing names do not fetch the large
original again.

```bash
mediatools shrink [PATH] [--order largest|smallest|path] [--min-seconds S] [--foreground]
                  [--min-size 300M] [--newer-than YYYY-MM-DD] [--jobs N]
                  [--keep-copies] [--crf 28] [--threads N] [--ext mp4] [-y] [-v]
mediatools shrink                 # on a terminal: list the earlier jobs and continue one
mediatools attach        # (alias: front) watch a shrink running in the background
mediatools update        # apply delivered release patches from ~/Downloads, then install
mediatools stop          # ask it to finish its current file and end (--now: abort it at once)
mediatools status        # running? which release, current or not, which log
```

1. **Plan.** All videos are checked against the database of their
   directory. *The database always has precedence:* a recorded file counts
   as processed, whatever its codec. Matching is by **file name within the
   directory**, so databases written before the collection was moved stay
   valid. Videos that are already HEVC are reported separately (recorded
   without encoding, not counted in volume and time; codecs are cached).
   Then the run reports files, volume, the estimated time and the
   expected size afterwards (both measured on earlier files), lists
   leftover `newShrinkedFiles/` folders of aborted runs, and asks once.
   Leftovers are deleted only after a yes.
2. **Order.** Largest files first by default (most space saved early);
   `--min-seconds 60` leaves short clips for a `triage` session first.
3. **Per file:** already HEVC → recorded only; otherwise encode into
   `newShrinkedFiles/`, validate, copy over the original *in place* (same
   inode, so `_flat` links see the new content), record.

Three progress lines show the whole job (percentage by volume, remaining
time, source GiB read since the first shrink log with their size after
shrinking, source GiB still to go, files), the current file (percentage, size, encoded
part, remaining time) and the disk space (read, written and freed, for this
session and for all sessions); the speed is measured in this and earlier runs:

~~~text
total [###.....................]  15.8 % | ETA 13d14h | since 2026-11-09: 327.7 GiB read (-> 57.3 GiB after shrinking), 1746.2 GiB to go | 412 files done, 18398 to go
file   35 % of 2.40 GiB (0.84 GiB encoded) | 17m left | example_clip.mp4
space  session since 2026-11-12 04:56: 32.6 GiB read -> 5.2 GiB written = 27.4 GiB freed | since 2026-10-20: ...
~~~

The first line counts source GiB: what was *read* since the first shrink
log (all sessions) and what is still *to go*; percentage and ETA follow from these (the ETA divides
the source GiB to go by the speed of the last three hours of running time
of the same job; pauses and other jobs do not count). The size after shrinking is
given in brackets; the space line shows written and freed space. A session
lasts from `mediatools shrink` until the run ends and survives `mediatools
reload`. `mediatools savings` lists the freed space per session
(`--by day`: per day), read from the shrink logs.

Each finished video adds a row to a framed result table (terminal and
`reports/shrink_results_<ts>.txt`); long paths wrap inside their cell:

~~~text
results (also in reports/shrink_results_<ts>.txt):
┌──────┬───────┬──────────┬──────────┬─────────┬──────────┬──────────┬────────┬──────────┐
│   no │ end   │   source │   result │   ratio │   length │     took │ status │ file     │
├──────┼───────┼──────────┼──────────┼─────────┼──────────┼──────────┼────────┼──────────┤
│    1 │ 10:25 │  2815 MB │   284 MB │  10.1 % │ 26.5 min │ 21.3 min │ shrunk │ unit_a/  │
│      │       │          │          │         │          │          │        │ Videos/  │
│      │       │          │          │         │          │          │        │ long     │
│      │       │          │          │         │          │          │        │ clip     │
│      │       │          │          │         │          │          │        │ name.mp4 │
├──────┼───────┼──────────┼──────────┼─────────┼──────────┼──────────┼────────┼──────────┤
│    2 │ 10:25 │  2303 MB │        - │       - │ 60.0 min │  0.5 min │ FAILED │ unit_b/  │
│      │       │          │          │         │          │          │        │ clip.mp4 │
└──────┴───────┴──────────┴──────────┴─────────┴──────────┴──────────┴────────┴──────────┘
~~~

While shrink runs, sleep and idle actions are blocked by a systemd
inhibitor lock (`systemd-inhibit --what=sleep:idle`), released when the run
ends - no wrapper command is needed.

| Key | Effect |
|---|---|
| `mediatools stop` (any terminal) | finish the current file, record it, stop; a queued job stays in the queue, paused |
| `mediatools stop --now` (any terminal) | abort the current file at once - partial output deleted, original untouched; a queued job stays, paused |
| terminal closed | nothing - the run continues in the background; `mediatools attach` shows it again |
| Ctrl+C in `mediatools attach` | leaves the view only; the run continues |
| Ctrl+C once (`--foreground` only) | the same as `mediatools stop` |
| Ctrl+C twice (`--foreground` only) | abort the current file at once - its original stays untouched |

**Background mode.** After the confirmation, `shrink` moves into the
background: the prompt returns, the terminal may be closed, and the run
continues in a session of its own. `mediatools attach` (alias `front`)
shows the last log lines, every new line and the progress lines;
Ctrl+C leaves the view. `--foreground` keeps the run in the terminal as
before.

The next run continues with the files left; a power failure at any moment
loses no file. Overwriting an original is protected by a journal: the
validated output and a marker file are flushed to disk before the copy
starts, so if the machine fails during the copy, the next run repeats it
from the complete output before anything else. A file that ffmpeg cannot
encode is logged and skipped (exit code 2).

By default ffmpeg and the x265 encoder use all logical CPUs but one and run
with the lowest CPU priority (`nice` 19), so the desktop stays responsive
(`--threads N` to change the thread count).

| Option | Meaning |
|---|---|
| `--order` | `largest` (default), `smallest` or `path` (directory order) |
| `--min-seconds S` | leave out videos shorter than S seconds (durations cached) |
| `--min-size SIZE` | leave out videos smaller than SIZE, e.g. `300M` |
| `--newer-than DATE` | leave out videos last modified before DATE (`YYYY-MM-DD`) |
| `--jobs N` | encode N videos at the same time (default `[shrink] jobs`, else 1) |
| `--keep-copies` | leave originals untouched, keep shrunk copies for review, record nothing |
| `--crf N` | libx265 constant rate factor, default 28 |
| `--threads N` | CPU threads for decoding and the x265 pool, default logical CPUs - 1 |
| `--ext LIST` | extensions to process, default `mp4` |
| `-y` | skip the confirmation question |

### progress

```bash
mediatools progress [PATH] [--ext mp4]
```

Read-only. Counts processed videos (recorded in the database of their
directory), those recorded with a different size since, and those still to
do with their volume; estimates the encoding time from the speed measured by
earlier `shrink` runs; reports database rows without a matching file. The
three lists go to the [data directory](#data-directory).

### triage

```bash
mediatools triage [PATH] [--max-seconds 60] [--min-seconds 0] [--batch 10]
                         [--player vlc] [--audio] [--delete] [--no-placeholder]
                         [--include-kept] [--dry-run] [-y]
```

1. Counts the videos with a duration between the two thresholds and reports
   number, batches, total length and a rough review-time estimate, then asks
   whether to start (`--dry-run`: report and list only; `-y`: no start
   question). Durations are cached, so a second count is fast.
2. Opens a batch, **one player process per video** (muted, looping).
3. **Close the window = remove the video. Leave the window open = keep it.**
   Then press Enter.
4. The script lists *remove / keep / player error* and asks for confirmation
   (always, also with `-y`).
5. Removed: the file **and its `_flat` hard links** (otherwise no space would
   be freed). By default an **empty placeholder (0 bytes)** is left under the
   original name, so a downloader that skips existing names does not fetch
   the video again; `--no-placeholder` removes the name completely. Every
   removal is recorded in `state/triage_discarded.tsv`. Kept files are
   remembered and not shown again.

Placeholders are ignored by `shrink`, `progress`, `flatten` and `triage`, and
`sync` never copies them over the full file on the backup (`--min-size=1`).
Whether a downloader really skips a 0-byte file depends on the downloader -
check it once with one video before a large session.

VLC is started with `--no-one-instance --no-playlist-enqueue`; a player that
exits within three seconds counts as an error and its file is kept. Trashed
files can be restored with `gio trash --list` / `gio trash --restore URI`.

### broken

```bash
mediatools broken [PATH] [--collect] [--report TSV] [--dry-run] [-y] [--recheck]
                         [--backup-check] [--review] [--player vlc] [--mute] [--delete]
```

Damaged videos - cut off by an interrupted download, or with data no decoder
can use - waste space and fail every encode. `broken` sets them aside per
shrink root and lets you decide about each one. **Nothing is repaired or
deleted before the backup disk was checked for an intact copy.**

1. `--collect` takes every video that `shrink` recorded as `BROKEN` (its
   trial decode failed) and, with `--report`, the videos of a report file
   (tab-separated, column `path`). Each one is decoded once at the lowest
   CPU priority and measured: how much decodes, how much of that is a frozen
   or black picture, how many decoder errors.
2. A video that decodes completely without a decoder error is a **false
   alarm** (e.g. only irregular time stamps): it is not moved, its
   `BROKEN` entry is removed and shrink encodes it again.
3. Class **hopeless**: does not open, less than 10 % decodes, or more than
   90 % of the decoded part is still or black. Every other video is
   **promising**.
4. The videos move into `<PATH>/_broken/aussichtsreich/` or
   `<PATH>/_broken/hoffnungslos/`, keeping their path relative to `PATH`, so
   unit and origin stay visible. All hard link names move along;
   `_broken/manifest.jsonl` records them for an exact way back.
5. **Backup check** (after `--collect`, with `--backup-check`, or `c` in the
   review): `[broken] backup` is the backup copy of your home on the backup
   disk (same relative paths). Each video is looked for at the same path,
   then by name in the whole backup. A copy counts only if it decodes
   completely without errors. If the disk is not mounted, `broken` says so
   and waits for it.
6. `--review` (terminal or GUI dialog) shows the promising videos first:
   **p** play (with sound at `[broken] volume`, default 30 %; `--mute`
   silences it), **c** check the backup, **b** recover from the backup,
   **r** repair, **k** keep (put back), **d** delete, **s** skip, **q**
   quit. Repair and delete are offered only after the backup check found
   no intact copy. Then the hopeless ones as a group.
7. **Recover** copies the intact backup version into place under all
   names; shrink encodes it again. **Repair** encodes what decodes into a
   clean HEVC file; you accept or discard it. **Delete** removes all names
   (trash; `--delete`: permanently) and can mark the video for a new
   download (`[broken] downloader_db`).

`broken` without options lists what is set aside and how to go on.

`PATH` may be a parent folder: every `_broken` folder below it is read and
covered as well, nothing is collected twice. Measurements and backup
results are kept and reused while a file is unchanged; `--recheck`
measures and checks again.

### flatten

```bash
mediatools flatten [PATH] [--dry-run] [--prune] [--no-abbrev] [--ext LIST] [-y]
mediatools flatten --undo PLAN.tsv
```

`PATH` is the master level; each direct sub-directory is a **unit**. For every
media file of a unit a hard link is created in `<unit>/_flat/`. The link name
encodes the original location:

```text
projectA/2024/2024-05-01 session/Videos/clip.mp4
projectA/_flat/2024__2024-05-01 session__Videos__clip.mp4
```

The file system's name limit is read at run time (`statvfs`; eCryptfs with
encrypted names allows 143 bytes, ext4 255). Names that do not fit are
shortened step by step:

| Level | Rule | Example |
|---|---|---|
| 0 | full path, `__` separated | `footage__2024__Videos__a.mp4` |
| 1 | configured folders abbreviated, id/date compacted | `f__s__987654321-20240501T100000__V__making_of_…_a1b2c3.mp4` |
| 2 | level 1 + front of the file stem cut, tail (id) kept | `f__s__987654321-20240501T100000__V__~project_part_one_…_a1b2c3.mp4` |
| 3 | directory part hashed | `27613887__~making_of_…_a1b2c3.mp4` |

Examples for a 100-byte limit with `abbreviations = footage=f, sessions=s, Videos=V`.

Every link is listed in `<unit>/_flat/_index.tsv` (link name → original
path), and any link can be traced by inode: `find UNIT -samefile LINK`.
Re-runs only add what is missing; a replaced source is re-linked; `--prune`
removes links whose source is gone. Each run saves a plan; `--undo PLAN`
removes exactly the links of that plan.

### sync

```bash
mediatools sync [SOURCE] [TARGET] [--reverse] [--find-duplicates] [--no-report]
                                [--report-only] [-y]
```

Without `TARGET` you are asked which mounted disk to use; the choice is
remembered. The transfer is

```bash
rsync -aHu --no-inc-recursive --min-size=1 --exclude=newShrinkedFiles/ --exclude='*.part' SOURCE/ TARGET/
```

preceded by a dry run with a summary and a confirmation. Before that the
target is checked: not nested with the source, a file system that can store
hard links, and a real hard-link test.

After the transfer a report lists **files that exist only in the target**:

| Status | Meaning |
|---|---|
| `unique` | the only copy - keep unless you know it is obsolete |
| `duplicate` | identical content exists elsewhere on the target |
| `hardlinked` | just another name of a file that is still present |

`--find-duplicates` additionally lists groups of identical files stored in
different inodes (space a deduplication could reclaim). Nothing is deleted.

Run the same command with `--reverse` (or swapped arguments) to copy back.
Because nothing is deleted, a reverse run also restores files you removed on
purpose on the other side - check the dry-run summary.

### snapshot

Versioned backups with [rsnapshot](https://rsnapshot.org/) on a disk that is
not always attached. Every snapshot is a complete directory tree; unchanged
files are hard links to the previous snapshot, so each snapshot costs only
the changed files. Deletions in the source leave the newest snapshot but stay
in the older ones.

```bash
mediatools snapshot check                      # read-only: config, disk, tools, probe
mediatools snapshot adopt /media/USER/DISK/X   # one time: existing copy becomes snapshot 1
mediatools snapshot init                       # or: start with an empty snapshot root
mediatools snapshot run [--dry-run] [-y]       # probe, sync, rotate due levels
mediatools snapshot status                     # list snapshots and last rotations
mediatools snapshot install-trigger            # run automatically when the disk is mounted
```

- **adopt** renames an existing copy on the disk into rsnapshot's layout -
  no data is copied - after a dry-run probe has confirmed that it really is a
  copy of the source. The first state is additionally kept as `stand0`
  (hard-link copy, never rotated away).
- **run** compares source and newest snapshot first, writes the list of files
  that would leave the newest snapshot to `reports/`, refuses if the disk is
  too small or more than `max_deletions` files would go, then runs
  `rsnapshot sync` and rotates: `alpha` every run, `beta` weekly, `gamma`
  monthly, `delta` yearly - measured from the last rotation, because the
  disk is not always attached.
- **install-trigger** writes a systemd *user* unit that is started by the
  disk's mount unit; it runs with `-y`, which aborts instead of asking.

## Configuration

Paths and names that describe a concrete collection are not part of the code.
They live in `~/.config/mediatools/mediatools.ini` (or
`$MEDIATOOLS_HOME/mediatools.ini`), created by `mediatools config --init`:

```ini
[collection]
root = ~/Pictures/collection

[sync]
source = ~

[shrink]
db_name = shrink.db

[broken]
downloader_db =
backup = /mnt/backup/USER
backup_of =
volume = 30

[flatten]
abbreviations = Videos=V, Images=I, Audios=U

[snapshot]
source = ~/Pictures/collection
disk = /media/USER/BACKUP
root = rsnapshot
retain_alpha = 7
retain_beta = 4
retain_gamma = 12
retain_delta = 2
exclude = newShrinkedFiles/
max_deletions = 500
```

`mediatools config` prints the effective values. If the database name is
changed, `mediatools rename-db OLDNAME NEWNAME [PATH]` renames existing
databases (and their `.bak_*` backups) in one pass without further questions
and stores the new name as `[shrink] db_name`; `--dry-run` lists them first.

Every command takes an explicit path, which always wins over the file. To
change a default permanently:

```bash
mediatools config --set collection.root=~/Pictures/other   # shrink, triage, flatten, ...
mediatools config --set sync.source=~                      # default source of sync
mediatools config --set broken.downloader_db=Metadata/media.db   # see broken
mediatools config --set broken.backup=/mnt/backup/USER              # see broken
```

## How the pieces fit together

```mermaid
flowchart LR
  DL[downloader] --> TREE[(media tree)]
  SH[shrink] -->|in place, same inode| TREE
  SH --> DB[(shrink.db per dir)]
  PR[progress] -->|read| DB
  TR[triage] -->|trash file + its _flat links| TREE
  FL[flatten] -->|hard links| FLAT[(unit/_flat)]
  FLAT -. same inode .- TREE
  SY[sync] -->|rsync -aHu| BK[(backup disk)]
  SY --> REP[target-only report]
  SN[snapshot] -->|rsnapshot, link-dest| VS[(versioned snapshots)]
```

## Data directory

Since 1.5.0 mediatools follows the XDG Base Directory layout; the variables
`XDG_CONFIG_HOME`, `XDG_STATE_HOME` and `XDG_DATA_HOME` move the three base
folders when they hold an absolute path. `mediatools where` prints every
place.

```text
~/.config/mediatools/            configuration
  mediatools.ini
  privacy/denylist.txt           local lists of the privacy scan (developers,
  privacy/allowlist.txt          mediatools privacy), mode 600
~/.local/state/mediatools/       logs and runtime state
  logs/      <command>_<YYYY-MM-DD_hh-mm-ss>.log
  state/     triage_kept.tsv, triage_discarded.tsv, shrink.pid,
             shrink.stop (only while stopping), shrink_throughput.json,
             jobs.json, shrink_queue.json, sync_targets.json, snapshot_levels.json
  reports/   shrink_results_*.txt, progress_*.txt, sync_target_only_*.tsv,
             snapshot_removals_*.txt
  snapshot/  rsnapshot.conf (generated), rsnapshot.log
~/.local/share/mediatools/       kept data
  plans/     flatten_<ts>.tsv  (input for --undo)
  releases/  applied patch archives (mediatools update)
  venv/      installed release (install.sh)
~/.cache/mediatools/             re-creatable caches (since 1.14.0; moved from
  triage_durations.tsv           state/ on first use, never overwritten)
  shrink_codecs.tsv
```

**Releases before 1.5.0** kept everything in `~/scripts/mediatools.d`. As
long as data is there, mediatools keeps using it; move it once with

```bash
mediatools stop                  # if a shrink runs: wait until it has stopped
mediatools where --migrate       # refuses while any mediatools process runs
```

Only data moves; the installed release and unknown files stay, and a note
`WHERE-IS-THE-DATA.txt` names the new places; with it, the old folder is
never used again. With `MEDIATOOLS_HOME` set,
everything stays in that one folder with the old file names
(`privacy_denylist.txt`, `privacy_allowlist.txt`).

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success (also: user declined at a confirmation) |
| 1 | error or interrupted |
| 2 | `shrink`: at least one file could not be encoded |
| 130 | `triage` interrupted with Ctrl+C |

## FAQ

**Does `_flat` double the disk usage?** No. A hard link is a second name for
the same data. `du` counts it once; `tree --du` counts it per name.

**Does `sync` copy `_flat` twice?** No, as long as source and `_flat` are in
the same run (`-H` only sees hard links inside the transfer set) and the
target file system supports hard links.

**Why does `sync` not delete files on the backup?** Deliberately. A
single-copy mirror is the last line of defence; deletions are left to a
human, supported by the target-only report. `snapshot` is the alternative
that does propagate deletions, because older snapshots keep the files.

**Is it tied to one platform?** No. Folder abbreviations, the database name
and all paths come from the configuration file; the defaults are generic.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'   # development venv, once
git config core.hooksPath .githooks      # pre-push hook runs the gates
tools/check.sh                           # privacy, shell, format, lint, types, security,
                                         # tests (needs ffmpeg, rsync, rsnapshot, shellcheck)
tools/build_docs.sh                      # API reference, diagrams and PDFs up to date
                                         # (the tests fail while they are not)
```

`tools/check.sh` activates `.venv` itself for its run; to call
`mediatools` from the clone, activate it in the terminal
(`source .venv/bin/activate`).

Local files of a developer (configuration, privacy lists, no-reply git
identity) and their samples in `examples/`: [CONTRIBUTING.md](CONTRIBUTING.md#local-files-of-a-developer).

Inside the development venv `mediatools` runs the code of the clone, and
`mediatools --version` says so: `mediatools 1.2.0 (source checkout
~/Projects/mediatools, not an installed release)`. The installed release
(`~/.local/bin/mediatools`) is not affected by anything in the clone.

Branching: `main` holds releases only (tag `vX.Y.Z`), `develop` integrates,
work happens on `feature/*` branches; `tools/release.sh` merges them,
lets GitHub check the result once and publishes releases.
Details in [CONTRIBUTING.md](CONTRIBUTING.md).

Coding standard: one class per module, Google-style docstrings for every
class, method and function (checked by pylint's `docparams` extension),
maximum line length 120, standard library only, external programs called
without a shell.

```text
src/mediatools/
├── cli.py                  Cli               argument parsing and dispatch
├── core/                   Config, DataDir, RunLog, MediaTypes, MediaProbe, TreeWalker, Prompt,
│                           VersionInfo
├── shrink/                 ShrinkDatabase, DatabaseRenamer, HevcEncoder, Shrinker, ProgressReport
├── triage/                 CandidateFinder, PlayerSession, FlatLinkResolver,
│                           FileRemover, KeptList, Triage
├── flatten/                FlatNamer, FlatIndex, FlatPlan/PlanEntry, Flattener
├── sync/                   FsCheck, TargetPicker, RsyncRunner, TargetReport, Syncer
└── snapshot/               SnapshotSettings, RsnapshotConf, SyncProbe, LevelSchedule,
                            Snapshotter, SystemdTrigger
```

Documentation:

| Document | Content |
|---|---|
| [`docs/handbook.md`](docs/handbook.md) | user handbook: installation, every subcommand, safety design |
| [`docs/developer.md`](docs/developer.md) | architecture, UML class/sequence/state/activity diagrams, data formats, testing, release |
| [`docs/api.md`](docs/api.md) | API reference generated from the docstrings |
| [`docs/eta.md`](docs/eta.md) | how the remaining time (ETA) of a shrink job is estimated: variables, running time, backtest, proposed model |

## License

MIT, see [LICENSE](LICENSE).
