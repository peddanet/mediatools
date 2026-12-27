---
title: "mediatools -- Handbook"
subtitle: "Architecture, operation and safety design of shrink, progress, triage, flatten, sync and snapshot"
author: "Peter Wein"
lang: en-GB
abstract: |
  mediatools is a Python package (standard library only) with subcommands
  for maintaining large local media collections on Linux: `shrink`
  re-encodes videos to HEVC in place and records them in a per-directory
  SQLite database; `progress` reports the shrink status read-only; `triage`
  presents short clips in batches, one player window each, and removes the
  clips whose windows the user closed together with their hard links;
  `broken` sets damaged videos aside, measures how much of each still
  decodes and lets the user repair, keep or delete them;
  `flatten` creates, per unit, a flat directory of hard links whose names
  encode the original location within the file-system name limit; `sync`
  copies a tree to a backup disk with rsync while preserving hard links,
  never deletes, and reports files that exist only on the target;
  `snapshot` keeps versioned rsnapshot backups on a removable disk, adopts
  an existing copy without copying data and refuses implausible runs after
  a dry-run probe. All machine-specific paths and names live in one local
  configuration file outside the repository. This handbook describes
  installation, configuration, the architecture (one class per module), the
  decision logic and safety rules of every subcommand, the backup strategy,
  testing and troubleshooting. All behaviour described is covered by the
  automated tests of the release; the snapshot workflow was additionally
  run end to end on an ext4 file system.
toc: true
toc-depth: 2
numbersections: true
geometry: margin=2.1cm
fontsize: 10pt
mainfont: DejaVu Serif
sansfont: DejaVu Sans
monofont: DejaVu Sans Mono
colorlinks: true
linkcolor: blue
urlcolor: blue
header-includes: |
  \usepackage{tcolorbox}
  \usepackage{float}
  \floatplacement{figure}{H}
  \renewenvironment{Shaded}{\begin{tcolorbox}[colback=gray!12,
    colframe=gray!12,boxrule=0pt,arc=0pt,left=4pt,right=4pt,
    top=3pt,bottom=3pt]}{\end{tcolorbox}}
---

# Overview

## Purpose

mediatools keeps a dynamically growing video collection manageable - on disk
space first. Such a collection is organised in one folder per source and
keeps growing, whether it is filled by hand, by a camera import or by a
download tool. It turns into a deeply nested tree with large H.264 videos,
many unwanted short clips and backups that silently turn hard links into
full copies.

The central design rule follows from how tools that fill a collection work:
download and sync tools usually decide by **file name** whether a file is
already present. mediatools therefore
never takes a name away -- a shrunk video keeps its name, a discarded clip
leaves an empty placeholder, a flat view consists of additional names (hard
links), and `sync` never deletes. The next download run fetches only what
is really new.

`shrink` re-encodes lossy and replaces the original; the only undo is a
backup. The recommended order for a new user is therefore: configure, look
(`progress`, `--dry-run`), judge the quality with `shrink --keep-copies` on
a test folder, back up, then work (section "First steps").

## Subcommands

| Subcommand | Purpose | Writes to |
|---|---|---|
| `shrink` | HEVC re-encode in place, name kept | original files (same inode), `shrink.db` |
| `estimate` | what shrinking could still free, by length and bit rate, and how long | data directory only (report, probe caches) |
| `progress` | which videos are recorded as done | data directory only |
| `triage` | review short clips, discard by closing the window | trash (or delete), kept list |
| `broken` | set damaged videos aside, review, repair or delete them | `<root>/_broken/`, `shrink.db`, optionally a downloader database |
| `flatten` | flat hard-link view per unit | `<unit>/_flat/` only |
| `sync` | backup preserving hard links, no deletions | target directory, reports |
| `snapshot` | versioned backups with rsnapshot | snapshot root on the backup disk |
| `config` | show or create the configuration file | data directory only |
| `rename-db` | rename shrink databases to the configured name | database files only |
| `db-check` | find shrink databases shared by several directories and rows of other directories; `--fix` repairs | database files only (with `--fix`) |
| `duplicates` | report videos stored more than once: identical files and likely copies; `--link` makes identical copies hard links | nothing (report and caches); with `--link` the names of identical copies |
| `gif` | animated GIFs become AV1 videos (`x.gif` -> `x.mp4`); report, `--convert`, `--commit` | nothing (report); `x.mp4` and the `gifs` table (`--convert`); removes the GIFs (`--commit`) |
| `savings` | freed space per session or per day, from the shrink logs | nothing |
| `gui` | monitor window with menus for every further command; runs the commands above | `state/gui.json`, optional menu entry |

Shared rules, implemented once in `mediatools.core`:

* `_flat`, `newShrinkedFiles`, `_broken` and hidden directories are never
  entered by a scan (`TreeWalker`, `MediaTypes.SKIP_DIRS`).
* Symbolic links are never followed or processed.
* Every run writes `logs/<command>_<timestamp>.log` into the state folder
  (default `~/.local/state/mediatools`; see [Data directory](#data-directory)).
* External programs are called with argument lists, never through a shell,
  so file names with spaces, quotes or `$` are safe.

# Installation

Everything except the system packages runs as a **normal user**.

## Prerequisites

~~~bash
sudo apt install ffmpeg vlc libglib2.0-bin rsync rsnapshot git python3-venv python3-tk
ffmpeg -hide_banner -encoders | grep libx265
~~~

`sudo` is needed because apt writes to `/usr` and the package database;
from the user context it is sufficient, a root shell is not required. Only
the packages of the subcommands in use are needed (README, table
"System packages"). The second command runs as normal user and must print a
line containing `libx265`.

## Option A: installer (recommended)

mediatools is installed from a **release tag** (`vX.Y.Z`) on GitHub, never
from the working files of a clone, so `mediatools --version` always shows
the installed release:

~~~bash
cd ~/Downloads && curl -fsSLO https://raw.githubusercontent.com/peddanet/mediatools/main/install.sh
bash install.sh
~/.local/bin/mediatools --version
~~~

* `cd ~/Downloads` -- downloads go there, never loose into the home
  folder.
* `curl -fsSLO URL` -- download the installer into the current directory
  (`-f` fail on HTTP errors, `-sS` quiet but show errors, `-L` follow
  redirects, `-O` keep the remote file name). A clone contains the same
  script; running it from there makes no difference, because it installs
  from GitHub, not from the clone.
* `bash install.sh` -- reads the release tags with `git ls-remote`, picks
  the newest `vX.Y.Z` (or the tag given as argument), installs it with pip
  into `~/.local/share/mediatools/venv`, checks that the program reports
  the tag's version and links `~/.local/bin/mediatools` to it. It replaces
  only a link it created itself or the launcher of version 1.1.0 and
  refuses any other file.
* `bash install.sh --list` -- list the releases; `bash install.sh v1.2.0`
  -- install a given release, also an older one.
* `BIN_DIR=<folder> bash install.sh` -- link the command elsewhere.

**From the layout before 1.14.0** (`~/scripts/mediatools.d/venv` and the
link `~/scripts/mediatools`) the installer moves on by itself, touching
only what an earlier `install.sh` created:

* the old venv is removed - unless a running process still uses it (a
  shrink started from it); then it stays, and the next run removes it,
* the old link first points to the new release, so the command keeps
  working until `~/.local/bin` is in `PATH` (Ubuntu adds it at login if
  the folder exists then, so a first installation needs one logout and
  login); a later run removes the old link once `~/.local/bin` is in
  `PATH` and neither the menu entry nor the systemd unit names it,
* the menu entry (`~/.local/share/applications/mediatools.desktop`) is
  pointed to the new link, so it does not start a program that is gone,
* the systemd user unit of the snapshot trigger is rewritten to the new
  link and the user units are reloaded.

A shrink that runs from the old venv keeps running, but cannot switch to
the new release with `mediatools reload` (it would restart its old
interpreter): stop it once after its current file and start it again.

Everything runs as normal user; the installer writes only below
`~/.local/share/mediatools` (or `$MEDIATOOLS_HOME`), `BIN_DIR`, the old
folder `~/scripts` and `~/.config/systemd/user`. It needs `git` and the
venv module (`sudo apt install git python3-venv`).

Update: `mediatools update` (step 1 installs the newest release; see
"Updating") or run `bash install.sh` again. Remove:
`rm -rf ~/.local/share/mediatools/venv ~/.local/bin/mediatools`.

## Option B: pipx

~~~bash
pipx ensurepath
pipx install git+https://github.com/peddanet/mediatools.git@v1.2.0
~~~

* `pipx ensurepath` -- adds `~/.local/bin` to `PATH` (once; open a new
  terminal afterwards).
* `pipx install git+URL@TAG` -- builds the given release into a virtual
  environment of its own; replace `v1.2.0` with the newest tag. Update with
  `pipx install --force git+URL@NEWTAG`, remove with
  `pipx uninstall mediatools`.

Ubuntu 24.04 and later block `pip install --user` for the system Python
(PEP 668); both options use a virtual environment instead.

## Updating

~~~bash
mediatools update --list         # only show: installed and newest release, patch archives
mediatools update                # install a newer release, then the patch archives
~~~

Both run as normal user. **Step 1** (everyone) compares the installed
release with the newest tag on GitHub (`git ls-remote`, no clone needed)
and installs a newer one - with `./install.sh` of the clone if there is one
(`~/Projects/mediatools` or `--repo DIR`), otherwise with pip into the
venv of the running program - and then sends `mediatools reload`, so a
running shrink switches after its current file. **Step 2** (developers)
looks for patch archives `mediatools-feature-<name>.tar.gz` or
`mediatools-hotfix-<name>.tar.gz` in `~/Downloads` (`--downloads DIR`),
asks once per archive and releases it with `tools/release.sh` of the
clone; users never have such archives. Browser copies (`... (1).tar.gz`)
and second downloads of an archive already applied are recognised by their
content and only removed. The question per archive is "Apply <branch>
and release it as <part>? [y/N]"; before it the terminal bell rings and,
in a desktop session with `notify-send` (package `libnotify-bin`), a
notice appears, so the question does not wait unnoticed in a background
window (`NO_NOTIFY=1` switches the notice off); `-y` answers the
questions with yes, and so does `[update] yes = yes` in the configuration
(since 1.24.0). A branch `feature/<name>` left over from an earlier run of
the same archive - its release failed, for example because a check on
GitHub could not install a package - is deleted before the archive is
applied again (asked once without `-y`), provided it holds exactly the
result tree of the archive; a branch of that name with other changes still
stops the run with the command to delete it. Since 1.26.0 an archive
usually names the release it is built for, in its file name
(`mediatools-feature-<name>-1.26.0.tar.gz`, a rebuild `...-1.26.0-r2`) and
as `version=` in its `patch.info`; if the newest tag plus the part of the
archive gives another release - another release came in between - the run
stops before anything changes. The
output has the common look of the developer tools (block titles, `✔ PASS`
/ `✘ FAIL` / `– SKIP` lines, colours in the terminal only; the log file
holds plain text). Details: `docs/developer.md`, "Applying delivered patch
archives".


Code imported from a clone (development venv `.venv` with
`pip install -e`) is marked by `--version`:

~~~text
mediatools 1.2.0 (source checkout /home/USER/Projects/mediatools, not an installed release)
~~~

The installed release is not affected by anything in the clone.

## Data directory

Since 1.5.0 mediatools follows the XDG Base Directory Specification
(freedesktop.org): configuration, runtime state and kept data each have
their own base folder, and below it a folder named `mediatools`. Absolute
values of `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME` and
`XDG_CACHE_HOME` replace the defaults.

| Kind | Default folder | Content |
|---|---|---|
| configuration | `~/.config/mediatools` | `mediatools.ini`, `privacy/denylist.txt`, `privacy/allowlist.txt` |
| runtime state | `~/.local/state/mediatools` | `logs/`, `state/`, `reports/`, `snapshot/` |
| kept data | `~/.local/share/mediatools` | `plans/` (flatten undo), `releases/` (applied patch archives), `venv/` (installed release, `install.sh`) |
| caches | `~/.cache/mediatools` | probed durations and codecs (`triage_durations.tsv`, `shrink_codecs.tsv`); may be deleted, they are rebuilt |

The caches lay in `state/` before 1.14.0; the first use moves an old file
into the cache folder (one message), and never overwrites an existing one.

`mediatools where` prints every place with its full path, the layout in
use and the size of the privacy lists, so no folder has to be remembered.
In the GUI the same is in *Maintenance > Settings... > Folders*.

`mediatools privacy` is a command for developers: it prints where the deny
and the allow list of the privacy scan lie (`privacy/denylist.txt`,
`privacy/allowlist.txt` in the configuration folder) and how many terms
each holds - never the terms. `mediatools privacy --edit deny` or
`--edit allow` opens that list in `$EDITOR` (`nano` if unset) and creates it
with an explanatory header if it is missing. The lists never leave the PC;
`tools/check.sh` reads them in its gate `privacy`.

**Moving the data of older releases.** Releases before 1.5.0 kept
everything in `~/scripts/mediatools.d`. While data is there, mediatools
keeps using that folder and `mediatools where` says so. The move is one
command; it refuses while any mediatools process runs (a running shrink
would keep writing into the old folder) and never overwrites an existing
target:

~~~bash
mediatools stop                  # only if a shrink runs; wait until it has stopped
mediatools where --migrate
mediatools where                 # check: "layout: XDG layout (since 1.5.0)"
~~~

Only data moves. The installed release (`venv/`) and unknown files stay;
a note `WHERE-IS-THE-DATA.txt` in the old folder names the new places and
marks the move as done: from then on the old folder is never used again,
even if an older tool recreates something in it.
Moved configuration files and privacy lists get mode 600.

**One folder instead.** With `MEDIATOOLS_HOME` set, everything is kept in
that folder with the old names (`mediatools.ini`, `privacy_denylist.txt`,
`privacy_allowlist.txt`, `logs/`, `plans/` ...). Set it in `~/.profile`
before installing:

~~~bash
echo 'export MEDIATOOLS_HOME="$HOME/mediatools-data"' >> ~/.profile
~~~

## First steps

Nothing in the first block changes a file:

~~~bash
mediatools config --set collection.root=~/Videos/collection
mediatools config
mediatools progress
mediatools triage --dry-run --max-seconds 30
mediatools flatten --dry-run
~~~

Judge the shrink quality on a copy (`--keep-copies` leaves the originals
untouched and records nothing; a smaller `--crf` means higher quality):

~~~bash
mkdir -p ~/shrinktest && cp ~/Videos/collection/projectA/some/video.mp4 ~/shrinktest/
mediatools shrink --keep-copies ~/shrinktest
~~~

Then back up and work; every step asks before it changes anything:

~~~bash
mediatools sync
mediatools triage --max-seconds 30
mediatools shrink
mediatools flatten
~~~

## Running the tests on the target machine

~~~bash
cd ~/Projects/mediatools
sudo apt install python3-pytest
python3 -m pytest -q
~~~

Expected: all tests pass. Tests that need ffmpeg, rsync or rsnapshot are
skipped when the tool is missing. `sudo` is needed only for the apt
installation; the tests run as normal user.

# Configuration

Everything that describes a concrete collection -- paths, the database
name, folder names worth abbreviating, the backup disk -- is kept in one
INI file outside the repository, so neither the code nor its history allows
conclusions about the data:

~~~text
~/.config/mediatools/mediatools.ini     ($MEDIATOOLS_HOME/mediatools.ini if set)
~~~

~~~bash
mediatools config --init        # write the commented template (never overwrites)
mediatools config --path        # print the file location
mediatools config               # print the effective values incl. defaults
~~~

| Section / key | Default | Used by |
|---|---|---|
| `[collection] root` | -- | every command called without a path |
| `[sync] source` | `[collection] root` | `sync` called without a source |
| `[shrink] db_name` | `shrink.db` | shrink, progress, rename-db, db-check |
| `[flatten] abbreviations` | `Videos=V, Images=I, Audios=U` | flatten, naming level 1 |
| `[snapshot] source`, `disk` | -- | snapshot (required) |
| `[snapshot] root` | `rsnapshot` | directory on the disk |
| `[snapshot] retain_*` | alpha 7, beta 4, gamma 12, delta 2 | snapshots per level; 0 disables a level |
| `[snapshot] exclude` | `newShrinkedFiles/` | rsync exclude patterns |
| `[snapshot] max_deletions` | 500 | abort threshold of a run |
| `[update] yes` | empty | `yes`: `mediatools update` asks nothing, the same as `--yes` |
| `[review] gif_viewer` | `xdg-open` | program of *Play GIF* in the review window; the path is added at the end (since 1.28.0) |
| `[review] video_player` | `vlc` | program of *Play video* in the review window (since 1.28.0) |

A missing or invalid value stops the command with a message that names the
key and the expected format.

**Which directory is used.** A path on the command line always wins; the
file only provides defaults. Different jobs usually start at different
levels -- for example the collection for `shrink`, `triage` and `flatten`,
but the whole home directory for `sync` and `snapshot` -- hence the separate
keys. Change a default without an editor:

~~~bash
mediatools config --set collection.root=~/Pictures/collection
mediatools config --set sync.source=~ --set snapshot.source=~
mediatools config                      # show the effective values
~~~

`--set SECTION.KEY=VALUE` replaces only that line and keeps all comments;
a missing file is created from the template first.

For `flatten`, `root` must be the **master level**: each direct
sub-directory is treated as one unit with its own `_flat`.

## Renaming existing databases

If the shrink databases of an existing collection carry another file name,
set `[shrink] db_name` and rename them in one pass. The old name is passed
on the command line only:

~~~bash
mediatools rename-db OLDNAME.db NEWNAME.db PATH --dry-run     # list, change nothing
mediatools rename-db OLDNAME.db NEWNAME.db PATH               # rename
~~~

`OLDNAME.db` and its backups `OLDNAME.db.bak_*` become `NEWNAME.db` and
`NEWNAME.db.bak_*`; there is no further question. Afterwards `NEWNAME.db` is
stored as `[shrink] db_name` (comments in the file are kept), so `shrink` and
`progress` find the renamed databases. `PATH` defaults to `[collection] root`
and may also follow the options. Renaming within a directory keeps the inode; content and
time stamps are unchanged. A directory that already contains the new name
is reported as a conflict and left alone -- nothing is overwritten.

## Shared databases (db-check)

Every directory has a database file of its own. If several directories
share **one** file - one file with several hard links, typically made by
a deduplication tool that replaces identical files by hard links (new,
almost empty databases are identical), or a database copied into another
folder - their rows mix. Because rows are matched by file name, a video
then counts as shrunk, failed or not smaller because a video of the same
name in *another* directory was; it is skipped and never shrunk. Counts of
failures over all databases are inflated, because every row appears once
per sharing directory. Videos are not affected: a hard-linked video is
shrunk once, in place, and all its names see the result.

Since 1.17.5 a shrink run repairs the database of every directory it
visits (see "Database"). `db-check` checks or repairs a whole tree at once:

~~~bash
mediatools db-check PATH            # report only, changes nothing; exit code 1 if something is to repair
mediatools db-check --fix PATH      # give every directory its own file, remove rows of other directories
~~~

The report counts the database files that several directories share (with
the number of directories each), the databases holding rows of other
directories, those rows (`done` and failure rows), and the videos that
counted as shrunk only because of another directory - the next shrink run
plans them. `--fix` writes a new file for every directory of a shared
file (a few KB each, the videos are not touched) and logs each repair as a
warning. Stop a running shrink first (*Stop after current file*), so that
no other process writes a database during the repair. `PATH` defaults to
`[collection] root`.

# Architecture

![Classes and dependencies (one class per module)](img/classes.png){height=19cm}

~~~text
src/mediatools/
  cli.py              Cli
  core/
    config.py         Config           local INI file (paths, names)
    datadir.py        DataDir          location of logs, state, plans, reports
    runlog.py         RunLog           logger to terminal and time-stamped file
    runcontrol.py     RunControl       PID/stop/status files, background mode
    runstatus.py      RunStatus        mediatools status: running release, advice, log
    attachview.py     AttachView       live view of a background run (attach)
    sleepinhibitor.py SleepInhibitor   systemd sleep/idle lock during a run
    progressbar.py    ProgressBar      progress lines, status file
    mediatypes.py     MediaTypes       extensions, reserved directory names
    probe.py          MediaProbe       ffprobe wrapper (duration, codec)
    decodecheck.py    DecodeCheck      trial decode: finds videos that cannot be decoded
    selfrestart.py    SelfRestart      switch a running job to the installed release
    walker.py         TreeWalker       sorted os.walk with skip rules
    prompt.py         Prompt           yes/no, choice and text questions, --yes, GUI announcement
    codeccache.py     CodecCache       cached video codecs for repeated scans
    datamigration.py  DataMigration    moves data of releases before 1.5.0 to the XDG places
    durationcache.py  DurationCache    cached video durations (--min-seconds, estimates)
    placesreport.py   PlacesReport     all places where mediatools keeps files (where)
    privacylists.py   PrivacyLists     The two local lists of the privacy scan
    progressbase.py   ProgressBase     work done for a job before this process
    statusfile.py     StatusFile       Location and last update of the progress status file
    versioninfo.py    VersionInfo      version: installed release or source checkout
  shrink/
    database.py       ShrinkDatabase   per-directory database, schema migration
    dbrenamer.py      DatabaseRenamer  one-time renaming of databases
    encoder.py        HevcEncoder      ffmpeg call and result validation
    shrinker.py       Shrinker         per-file decision, failures, summary
    planner.py        ShrinkPlanner    planning: DB, failures, durations, codecs, order
    journal.py        ReplaceJournal   crash-safe copy-back with marker file
    shrinkstate.py    ShrinkState      caches, throughput, result table of a run
    fileresult.py     FileResult       outcome of one video
    resulttable.py    ResultTable      framed result table, report file
    progress.py       ProgressReport   read-only done/todo lists
    dbcommand.py      DatabaseCommand  commands rename-db and db-check
    estimatecommand.py EstimateCommand command estimate
    jobchooser.py     JobChooser       choose an earlier job for a plain shrink
    jobregistry.py    JobRegistry      remembered shrink jobs with settings and progress
    jobspec.py        JobSpec          Which videos a shrink job covers: root and filters
    jobsuggester.py   JobSuggester     shrink jobs suggested from an estimate
    ledger.py         Ledger           append-only record of every finished video
    ledgerrow.py      LedgerRow        One entry of the ledger: a finished video
    logbackfill.py    LogBackfill      ledger entries rebuilt from old shrink logs
    options.py        ShrinkOptions    Settings of a shrink run
    potential.py      ShrinkPotential  space shrinking could still free
    queuecommand.py   QueueCommand     command queue: jobs one after the other
    recentspeed.py    RecentSpeed      encoding speed of the recent running time (ETA)
    savings.py        Savings          space saved in one session or day
    savingslog.py     SavingsLog       space saved per session and day
    shrinkqueue.py    ShrinkQueue      Shrink jobs waiting to run one after the other
    slottable.py      SlotTable        parallel encode slots of a run
    spacetally.py     SpaceTally       read, written and freed space
    throughput.py     ThroughputLog    Measured encoding speed, used for time estimates
    timemodel.py      TimeModel        encoding time from playing time and resolution
  triage/
    candidates.py     CandidateFinder  lazy search by duration
    player.py         PlayerSession    one process per clip, classification
    linkresolver.py   FlatLinkResolver _flat names of a file (by inode)
    remover.py        FileRemover      gio trash or permanent delete
    keptlist.py       KeptList         decisions across sessions
    triage.py         Triage           batch workflow
  broken/
    finder.py         BrokenFinder     BROKEN rows and report rows
    assessor.py       Assessor         full decode: decodes, still, errors
    assessment.py     Assessment       measurement and class
    quarantine.py     Quarantine       _broken folder, manifest, restore, recover, delete
    quarantineset.py  QuarantineSet    all _broken folders below a path
    assessmentstore.py AssessmentStore stored measurements (size, time, method)
    backup.py         BackupMirror     intact copies on the backup disk (same path, then by name)
    collector.py      BrokenCollector  find, measure, confirm, move, check the backup
    command.py        BrokenCommand    the command and its options
    repairer.py       RepairEncoder    error-tolerant HEVC repair
    downloaderdb.py   DownloaderDatabase  mark a deleted video for a new download
    review.py         BrokenReview     dialogue per video (terminal or GUI)
  update/
    updater.py        ReleaseUpdater   mediatools update (runs apply-release.sh)
    apply-release.sh  -                applies delivered patch archives
  flatten/
    namer.py          FlatNamer        names within the byte limit
    flatindex.py      FlatIndex        _flat/_index.tsv
    planentry.py      PlanEntry        one planned action
    plan.py           FlatPlan         actions, TSV persistence, undo input
    flattener.py      Flattener        analyse / apply / undo
  sync/
    fscheck.py        FsCheck          fs type, hard-link test, nesting
    target_picker.py  TargetPicker     interactive disk choice, remembered
    rsync_runner.py   RsyncRunner      rsync command, dry-run parsing
    target_report.py  TargetReport     target-only files, duplicate check
    syncer.py         Syncer           checks, dry run, transfer, report
  gifs/
    command.py        GifCommand       command gif: scan, report, convert, commit
    converter.py      GifConverter     encode one GIF to AV1, checks; adopt an existing x.mp4
    videomatch.py     VideoMatch       playing time and SSIM of GIF and video (since 1.32.0)
    records.py        GifRecords       table gifs in the folder's shrink database
    origin.py         OriginFinder     which downloader manages a folder
    shrinker.py       GifShrinker      GIFs as a media class of shrink (GifEncoder: the step)
    committer.py      GifCommitter     remove accepted GIFs or leave a link
    commitprogress.py CommitProgress   progress lines of accept
    rejecter.py       GifRejecter      reject: the video goes, the GIF stays
    reviewlist.py     ReviewList       converted GIFs waiting for accept, per folder
    reviewjobs.py     ReviewJobs       shrink jobs and their GIF results (read only)
  gui/
    app.py            MediaToolsApp    main window, menus
    launcher.py       GuiLauncher      checks requirements, starts the GUI
    appearance.py     Appearance       font size, colour scheme, ttk styles
    systemlook.py     SystemLook       scheme and accent colour of the desktop
    catalog.py        CommandCatalog   subcommands read from the argument parser
    commandspec.py    CommandSpec      one subcommand as the GUI shows it
    optionspec.py     OptionSpec       one argument as the GUI shows it
    commandform.py    CommandForm      form of a command: fields (scrolling), run, preview
    formstore.py      FormStore        last form values between sessions
    consoleview.py    ConsoleView      live output, answers, cancel
    choicedialog.py   ChoiceDialog     question of a running command
    jobrunner.py      JobRunner        runs one command, collects its output
    toolwindow.py     ToolWindow       window of its own for a form or panel
    jobdialog.py      JobDialog        shrink jobs and the form to add or change one
    joblist.py        JobList          shrink jobs so far, with progress
    queuelist.py      QueueList        the shrink queue in processing order
    shrinkpanel.py    ShrinkPanel      dashboard of the shrink run
    shrinkmonitor.py  ShrinkMonitor    state of the run: process, progress, log, space
    shrinkreading.py  ShrinkReading    one reading of the run
    logarea.py        LogArea          end of a log, read only
    reviewpanel.py    ReviewPanel      review of converted GIFs per job
    snapshotpanel.py  SnapshotPanel    states on the backup disk, run, restore
    savingspanel.py   SavingsPanel     space freed per session or day
    filespanel.py     FilesPanel       logs, reports, plans, state files
    configpanel.py    ConfigPanel      mediatools.ini as text
    settingsdialog.py SettingsDialog   Settings: sections instead of the INI text
    settingscatalog.py SettingsCatalog sections and fields of Settings
    settingfield.py   SettingField     one INI value as a field
    settingsmodel.py  SettingsModel    load, check, save the settings (no Tk)
    updatebar.py      UpdateBar        offers a restart after an update
    desktopentry.py   DesktopEntry     entry in the application menu
    mimeapps.py       MimeApps         programs declaring a file type
    opener.py         Opener           opens files with the default application
    copymenu.py       CopyMenu         copy text from any part of the window
  snapshot/
    command.py        SnapshotCommand  command snapshot and its subcommands
    settings.py       SnapshotSettings validated [snapshot] values
    rsnapconf.py      RsnapshotConf    generated rsnapshot.conf, configtest
    syncprobe.py      SyncProbe        rsync dry run: volume, removals
    schedule.py       LevelSchedule    which levels are due
    snapshotter.py    Snapshotter      check / adopt / init / run / status
    trigger.py        SystemdTrigger   user unit started by the disk mount
    entry.py          SnapshotEntry    one state of the source on the backup disk
    listing.py        SnapshotListing  the states on the backup disk
    restorer.py       SnapshotRestorer copy files back from a state
  dupes/
    command.py        DuplicatesCommand command duplicates and its options
    finder.py         DuplicateFinder  exact and likely duplicate videos of a tree
    hashcache.py      HashCache        SHA-256 cache by path, size and time
    linker.py         DuplicateLinker  identical copies become hard links
    nametokens.py     NameTokens       identifying parts of a name: IDs, hashes
~~~

Design principles:

* **One responsibility per class**, every public class and method has a
  docstring (shown with `python3 -m pydoc mediatools.flatten.namer`).
* **Dependency injection** -- logger, prompt, probe, player and remover are
  constructor arguments; the tests replace them with fakes.
* **Plan before action** where actions are irreversible or numerous
  (`flatten`, `sync`, `triage`): analysis, summary, confirmation, execution.

# shrink

## Invocation

~~~bash
mediatools shrink ~/Pictures/collection                       # largest first
mediatools shrink ~/Pictures/collection --min-seconds 60      # skip short clips
mediatools shrink ~/Pictures/collection --order path --keep-copies
mediatools shrink ~/Pictures/collection --crf 26 --threads 8 -y
mediatools shrink ~/Pictures/collection --foreground          # stay in this terminal
mediatools shrink ~/Pictures/collection --min-size 300M --newer-than 2026-11-01
mediatools shrink ~/Pictures/collection --jobs 2              # two encodes at the same time
mediatools shrink ~/Pictures --media gif                       # animated GIFs -> x.mp4 next to them (see gif)
mediatools shrink ~/Pictures --media gif --accept              # after review: remove the converted GIFs
mediatools shrink ~/Pictures/unit --media gif --accept         # only the GIFs of one folder tree
mediatools shrink ~/Pictures --media gif --accept-gif ~/Pictures/unit/x.gif   # accept only this GIF
mediatools shrink ~/Pictures --media gif --reject ~/Pictures/unit/x.gif   # keep this GIF, delete its video
mediatools shrink ~/Pictures --media gif --reject-all          # keep every converted GIF, delete the videos
mediatools shrink ~/Pictures --media gif --reject-still        # once: take back conversions of single images
mediatools shrink                                             # terminal: choose an earlier job
mediatools attach                                             # (alias: front) watch the background run
mediatools stop                                               # finish the current file, then end
mediatools reload                                             # switch a running shrink to the installed release
mediatools status                                             # running? release, current or not, log
~~~

| Option | Default | Meaning |
|---|---|---|
| `--order` | `largest` | `largest`, `smallest` or `path` (directory order) |
| `--min-seconds S` | 0 | leave out videos shorter than S seconds |
| `--min-size SIZE` | none | leave out videos smaller than SIZE (`300M`, `1.5G`; decimal units like the MB of the logs) |
| `--newer-than DATE` | none | leave out videos last modified before DATE (`YYYY-MM-DD`) |
| `--jobs N` | `[shrink] jobs`, else 1 | videos encoded at the same time |
| `--preset NAME` | `[shrink] preset`, else `medium` | libx265 preset: `faster` encodes quicker at nearly the same quality, `slow` compresses more |
| `--keep-copies` | off | do not touch originals; keep copies in `newShrinkedFiles/`; record nothing |
| `--retry-failed` | off | include videos that failed in an earlier run (`FAILED`/`BROKEN`/`LARGER`) |
| `--crf N` | 28 | libx265 constant rate factor (lower = better quality, larger) |
| `--threads N` | CPUs - 1 | decoder threads and size of the x265 thread pool |
| `--ext LIST` | `mp4` | extensions to process |
| `--media` | `video` | `video`: HEVC in place; `gif`: animated GIFs become `x.mp4` next to the GIF (see [gif](#gif)) |
| `--accept` | off | with `--media gif`: remove the converted GIFs below the given folder (asks first unless `-y`) |
| `--accept-gif GIF` | none | with `--media gif`: like `--accept`, but only this GIF; PATH is the job folder, a GIF outside it stops the command (exit code 2); repeatable (since 1.28.5) |
| `--reject GIF` | none | with `--media gif`: keep this converted GIF and delete its video; every name of its data below PATH (give the job folder) is handled; repeatable; asks first unless `-y` (since 1.28.0; a GIF outside PATH stops it since 1.28.4) |
| `--reject-still` | off | with `--media gif`, once for GIFs converted before 1.31.0: decodes every converted GIF below PATH (from `--min-size` on, waiting for accept) and takes back the conversion of each single image - its videos are deleted, the GIF stays with status `still`; accepted GIFs are gone and cannot be checked; asks first unless `-y` (since 1.31.0) |
| `--reject-all` | off | with `--media gif`: `--reject` for every converted GIF below PATH from `--min-size` on (GIFs in folders of a downloader with a `medias` table excluded); asks first unless `-y` (since 1.28.5) |
| `-y` | off | no confirmation question |
| `-v` | off | debug logging |

**GIFs as a shrink run (since 1.23.0).** `shrink --media gif` uses the
same machinery as for videos: it runs in the background, `attach`, `status`,
`stop`, `stop --now` and `reload` work, it joins the queue, holds the sleep
lock and writes the same progress line, result table and log. What happens to
each file is the step of the [gif](#gif) chapter: `x.mp4` next to the GIF,
the GIF stays; hard-linked names are encoded once; GIFs in folders of a
downloader with a `medias` table are left alone. `--min-size` defaults to
`1M` for GIFs, `--jobs` to `[shrink] gif_jobs`, else a quarter of the CPU
threads. Status in the result table: `gif` (converted; also an existing
`x.mp4` adopted, a broken one replaced, or a video under a free name
`x~2.mp4` next to an `x.mp4` of another size - the summary line counts these
three apart, since 1.32.0), `TRANSP`
(transparent, left alone), `STILL` (a single image, left alone, since
1.31.0), `SMALL` (below 64 x 64 pixels), `LARGER`,
`FAILED`, `TAKEN` (an `x.mp4` exists that is not this GIF's video: other
playing time or pictures, or not smaller; since 1.32.0). The GIFs go only with `shrink
--media gif --accept`, which is `gif --commit`. Options of the video kind
(`--crf`, `--preset`, `--threads`, `--ext`, `--min-seconds`,
`--newer-than`, `--order`, `--keep-copies`) have no effect on a GIF run.

## Jobs and the ledger

A **job** is what a run selects: the root and the filters (`--ext`,
`--min-seconds`, `--min-size`, `--newer-than`). CRF, order and `--jobs`
are settings of a run and may change between runs of the same job.

Every finished video is appended to the **ledger**
`~/.local/share/mediatools/ledger.tsv` (one tab-separated line: time,
session, status, source and result bytes, seconds, playing time,
modification time, path; mode 600). It is the source of three counts:

| Count | Covers | Shown in |
|---|---|---|
| job | finished videos below the root that pass the filters, from all runs | first progress line, job list |
| session | one log; `reload` continues it | space line, `savings` |
| total | everything since the first finished video | space line |

The ledger is only appended to. When it is missing it is filled in once
from the result tables of the shrink logs (sizes in MB, rounded;
modification time unknown, so such rows never count for a `--newer-than`
job). Resetting the total therefore needs deleting the ledger *and* the
logs on purpose.

Every planned job is remembered in `state/jobs.json` with its settings and
what is still to encode. `mediatools shrink` without any argument, on a
terminal and while no shrink runs, lists them:

~~~text
Shrink jobs so far (most recent first):
  1  2026-11-13 22:10  ███████░░░░░░░░░░░░░  37.2 %    412.0 GiB done,   695.0 GiB to go  crf 28  ~/Pictures/collection
  2  2026-11-12 18:03  ░░░░░░░░░░░░░░░░░░░░   0.0 %      0.0 GiB done,    40.0 GiB to go  crf 26  ~/Pictures/collection/2024  --min-size 300M
  n  new job with the defaults
  q  quit
Continue which job? [1]
~~~

The chosen job's arguments are used as if typed; a later `reload`
continues the same job. With any argument, or without a terminal, the
list is skipped.

In the GUI (since 1.13.1) the main window shows the **queue** in the order
of processing - the running job first, then the waiting jobs, each with
folder, options and progress. Next to it:

| Button | Effect |
|---|---|
| *Continue* | starts the selected waiting job (or the first) now, when no shrink runs |
| *Stop, then next* | the running job stops after its current file, then the selected waiting job (or the first) starts (since 1.14.0); the stopped job waits behind it, paused |
| *Add* | opens the job dialog for a new job |
| *Change* (or a double click) | opens the job dialog with the selected waiting job |
| *Remove* | takes the selected waiting jobs off the queue (asks first); also a paused job |
| *Up*, *Down* | change the order |

The **job dialog** lists every shrink job so far. Selecting one fills the
form below it (folder chooser and every option); *Add to queue* next to
the list puts the selected job into the queue as it is; *Remove* and
*Remove finished* clean the list (they ask first, never remove the running
job, and change only the list - databases, ledger and videos stay). The
form's *Add to queue* puts the job of the form into the queue, *Run*
starts it now; while a waiting job is changed, *Save changes* replaces it
in its place. Jobs started from the GUI are remembered like those of the
command line. Settings (CRF, preset, order, jobs, threads) update the same
job; other filters or another folder make a new job, because a job is
defined by its folder and filters.

Every part of the main window is separated from the next by a sash: drag it to give
the queue, the log or the console more room.

Jobs run before 1.6.0 are taken once from the shrink logs: every log
names its root and order (logs since 1.6.0 the whole job with filters,
CRF and preset). Their remainder is unknown (`not planned yet`, `to go:
?`) until the job runs again; filters of old runs (e.g. `--min-seconds`)
were not logged and are missing.

## Parallel encodes

`--jobs N` encodes N videos at the same time. libx265 alone does not use
all logical CPUs of a modern processor (lookahead and frame dependencies
limit its threads), so a second encode often raises the throughput. Only
ffmpeg runs in the worker threads; checks, replacement, databases, ledger,
table and display stay in the main thread. Two names of one file (hard
links) are never encoded together, and a work folder is removed only when
no encode in it runs. A stop or reload starts no further file and waits
for the running ones; a second Ctrl+C aborts all of them (originals stay
untouched). The ETA uses the speed of the recent running time, in which
parallel encodes count once, and so includes the gain. Compare the speed with `--jobs 1` and `--jobs 2` before making a
value the default in `[shrink] jobs`; memory use grows with N.

## Plan

Before anything is encoded, the whole tree is walked once:

1. Interrupted replacements are completed (see *Interruption*); remaining
   `newShrinkedFiles/` folders are noted as leftovers of aborted runs.
2. Every video is checked against the database of its directory; recorded
   files are counted as processed and left out. 0-byte placeholders are
   ignored. **Exception -- regrown:** a recorded video that is now at least
   1.2 times as large as every size recorded for its name, and whose video
   stream is not HEVC, is planned again. This is what happens when an
   original is copied back over its shrunk version, e.g. by a sync from the
   backup disk in the wrong direction; the plan summary reports the
   number (`recorded as shrunk, but larger again and not HEVC`). A video recorded as failed in an earlier run (`FAILED`,
   `BROKEN` or `LARGER`, table `failures`) is left out while its size is unchanged;
   the plan summary and the end of the run list it as `FAILED BEFORE`.
   `--retry-failed` includes these videos again; a successful retry
   deletes the failure row.
3. With `--min-seconds`, the durations of the remaining videos are read
   (cached in `~/.cache/mediatools/triage_durations.tsv`, shared with `triage`) and short
   ones are left out.
4. The codec of every remaining video is read (cached in
   `~/.cache/mediatools/shrink_codecs.tsv`); videos that are already HEVC are set aside.
   They are recorded after the start question without encoding and are not
   counted in volume, time estimate and progress.

   Both caches are keyed by path, size and modification time: a value is
   reused as long as the file is unchanged, so only new or changed videos
   are probed again. New values are written every 500 files, so an
   interrupted first check keeps its work. The messages show the share
   answered from the cache, e.g.
   `checking codecs: 1000 of 3076 (998 from cache)`.
5. The rest is sorted (`--order`), and the run reports, for example (numbers illustrative):

~~~text
already processed (database): 12000 | shorter than 60 s: 1500 | already HEVC,
recorded without encoding: 40 files, 85.0 GiB
to encode: 6500 files, 560.0 GiB, about 4 d 15 h at the measured 1.5 MB/s (at plan time)
expected afterwards: about 215.6 GiB, saving about 344.4 GiB (output 38 % of the
source, measured on 25 file(s))
leftover work folders of aborted runs: 18 folder(s), 3 file(s), 0.4 GiB - deleted
after confirmation
Start encoding and REPLACE the originals? [y/N]
~~~

The estimates use `state/shrink_throughput.json`: source bytes and encoding
seconds (speed) and, since 1.2.1, source and output bytes of the encoded
files (size ratio). Before the first measured file the line says "not yet
known". The time in the line "to encode" is computed once, when the plan
is made, and therefore marked "(at plan time)"; it does not change. During
the run the remaining time (ETA) of the progress display takes over: the
bytes still to go divided by the speed of the last three hours of running
time of the same job.
Leftover folders are listed one by one with `-v`; answering "no" keeps
them.

## Decision per file

![Decision logic of Shrinker](img/shrink_flow.png){width=70%}

1. **Database first.** A recorded file name means "already processed",
   regardless of the codec it was processed with; the file is skipped
   without probing.
2. **Codec.** If the first video stream is already HEVC, the file is
   recorded but not re-encoded (re-encoding HEVC costs quality for little
   gain).
3. **Encode and validate.** `HevcEncoder` runs

   ~~~text
   nice -n 19 ffmpeg -nostdin -y -hide_banner -nostats -progress pipe:1 \
          -threads N -i SRC -map 0 -c copy -c:V libx265 -fps_mode passthrough \
          -preset P -crf 28 -x265-params pools=N TMP
   ~~~

   **Only the picture is re-encoded** (since 1.12.0): `-map 0` takes every
   stream of the source, `-c copy` copies them unchanged - all audio
   tracks, subtitles, chapters, data streams, cover pictures - and
   `-c:V libx265` re-encodes only the video streams that are not cover
   pictures. Without `-map`, ffmpeg keeps one stream per type and
   re-encodes the audio (releases up to 1.11.1 did that: their output has
   one re-encoded audio track and no subtitles).

   `N` is the number of logical CPUs minus one (`--threads`). `-threads`
   before `-i` sets the decoder threads; libx265 runs its own thread pool,
   which ffmpeg's `-threads` does not limit and which would otherwise use
   every CPU, so `pools=N` caps it. One CPU stays free for the desktop.
   `nice -n 19` gives ffmpeg the lowest CPU priority: it still uses idle
   CPUs, but yields at once to interactive programs.

   **Frame timing is passed through** (since 1.17.3, needs ffmpeg 5.1 or
   newer): `-fps_mode passthrough` writes every source frame once with its
   own time stamp. Without it the MP4 muxer chooses a constant frame rate
   from the stream's `r_frame_rate`. Short clips from social-media apps
   often have a variable frame rate and a time base of 1/90000; ffmpeg then
   took 90000 frames/s and filled every 1/90000 s with a duplicate. A 21 s
   clip of 1522 frames became an encode of about 1.9 million frames: after
   60 s only 0.05 s of the clip were encoded (4440 duplicates), so the
   encode would have run for more than 8 hours. With passthrough the same
   clip took 52 s without a single duplicate.

   **Watchdogs** stop an encode that cannot finish in reasonable time; the
   original is kept and the reason is logged and stored in the failure row:

   | Check | Stops ffmpeg when | Reason in the log and database |
   |---|---|---|
   | no progress | the encoded position advanced by less than 1 s of video in 10 min | `no progress for 10 min (position P s)` |
   | duplicated frames | more than 1000 duplicated frames, and more than half of all frames written | `ffmpeg duplicated D of F frames (frame-rate fault of the source)` |

   ffmpeg gets SIGTERM, and SIGKILL if it still runs 10 s later.

   in its own process group and accepts the result only if the exit code
   is 0, the output is not empty and at least 2 % of the input's size, has
   a video stream, **at least as many streams of every type as the input**
   (otherwise the log says e.g. `output lost stream(s) (audio 2 -> 1)`),
   its duration equals the input within `max(1 s, 2 %)`,
   and **the whole output decodes without a single error line**
   (`ffmpeg -v error -i OUT -f null -` at `nice` 19; time limit
   `max(600 s, 2 × duration)`; a timeout or a missing ffmpeg counts as
   failure). Measured cost: a full decode takes about 5--10 % of the encode
   time of the same file. A tiny or undecodable output
   is typical of an input whose data the decoder could not use -- the
   encoder then writes little more than grey frames. ffmpeg's messages go
   to `TMP.ffmpeg.log`; on failure its last lines are logged and the
   complete file is kept as
   `logs/ffmpeg/<timestamp>_<name>.ffmpeg.log` in the data directory.
4. **Smaller or kept** (since 1.17.4). A validated output that is not
   smaller than the original (larger or of equal size) does not replace
   it: the output is deleted, the log says `output not smaller than the
   original (A MB -> B MB), original kept`, the result table shows status
   `LARGER` with both sizes, and the video is recorded as `LARGER` in the
   table `failures`. Later runs leave it out like a failed video
   (`--retry-failed` includes it). The run's exit code stays 0: nothing
   failed. Before 1.17.4 such an output replaced the original.
5. **Copy back in place.** `shutil.copyfile` writes into the existing
   inode. All hard links of the file -- `_flat` entries, deduplication
   links -- therefore show the shrunk content immediately, and no second
   encode happens via another name.

## Progress display

(numbers illustrative)

~~~text
job   [#############...........]  37.5 % | ETA 2d21h | since 2026-11-09: 210.0 GiB read (-> 33.6 GiB after shrinking), 350.0 GiB to go | 2500 files done, 4000 to go
file   63 % of 1.20 GiB (0.76 GiB encoded) | 8m left | clip.mp4
expect 350.0 GiB to go at 17 % output (measured) -> about 290.5 GiB more freed, about 1061.1 GiB freed in total
space  session since 2026-11-12 04:56: 210.0 GiB read -> 33.6 GiB written = 176.4 GiB freed | total since 2026-10-20: 912.0 GiB read -> 141.4 GiB written = 770.6 GiB freed
~~~

**Forecast** (line `expect`, since 1.9.0): the GiB still to go times one
minus the output share measured so far (all shrunk files) is the space
still to be freed by this job; added to the space freed in all sessions it
gives the expected total at its end. The share is an average - single
videos shrink to 13 % or to over 30 % - so the figure is a guide, not a
promise.

The first line covers the job (since 1.6.0; see *Jobs and the ledger*):
the source GiB of the job read by all runs so far, with their size after
shrinking in brackets, and the source GiB still to go in this run's plan;
the percentage is read / (read + to go), the ETA the GiB to go divided by
the speed of the recent **running time**: the source bytes of the newest
finished videos over the time in which they were encoded, taken back
until three hours of running time are covered (from the ledger). Only
videos of the running job count (its folder and filters; without a job, the
videos of this session): another job's material can be encoded at a very
different speed, and mixed in it made the ETA up to twice too long (all
variables, the measurement and a proposed model: `docs/eta.md`). Time in
which nothing was encoded - a stop, a crash, a suspended process
(Ctrl+Z), the planning phase - does not count, and the speed does not
start again after a `mediatools reload`. Earlier releases divided by
the average since the start of the process: pauses made it too long, it
followed a change of the material only slowly, and every reload made it
jump. Read and files done come from the ledger, so they do
not start at zero after a start or a `mediatools reload`, and a run on a
subtree or with other filters counts only its own job. Files shrunk
before the first shrink log (e.g. by older scripts) are not part of
`read`. With `--jobs 2` or more, one file line per running encode follows. The second line shows
the file being encoded:
its percentage, its size, the part already encoded and its remaining time
at the current speed. The third line (since 1.2.16) shows the disk space.
All lines are redrawn in place and cut to the terminal width (a long file
name is shortened in the middle), so a narrow window does not fill up with
lines.

**Read, written, freed.** The GiB of the first line are *source* bytes:
how much was read and encoded (every encoded file, also failures and kept
copies) and how much is still to go, not how much space became free. The space
line keeps the three quantities apart:

| Quantity | Meaning |
|---|---|
| read | source size of the replaced originals |
| written | size of their shrunk versions |
| freed | read minus written: the space returned to the file system |

`session` covers everything shrunk since `mediatools shrink` started this
session (the time is shown). A session is one log file; `mediatools
reload` continues the log, so the session survives a release switch,
while the progress counts of the first line start again after it. The
second view (`total`) adds all sessions and names the date of the first
shrunk file (`total since 2026-10-20`). Both views come from the ledger
(rows filled in from old logs: sizes in MB, rounded, exact to about 0.5 MB
per file) and are then counted on per replaced file. Copies kept with `--keep-copies` free no space
and are not counted. At the end of a run both views are written to the log,
with the output share in percent of the source.

`mediatools savings` lists the freed space per session or per day
(read-only):

~~~bash
mediatools savings              # one row per session
mediatools savings --by day     # one row per calendar day
~~~

~~~text
session                     from    to  files  read GiB written GiB  freed GiB  output
2026-11-12 04:56           04:56 11:38     38      38.9         6.3       32.6   16.1%
total since 2026-10-20                    412     ...
~~~

The GUI shows the same table in its *savings* tab.

Percentage, volume and remaining time are measured in source bytes,
because the encoding time grows with the file size, not with the number of
files. Files that need no encoding -- HEVC by now, e.g. a second hard link
of a file shrunk earlier in the run -- are removed from the totals instead
of being counted as done, so they do not inflate progress and speed. The
lines are drawn only on a terminal; the log file receives the normal
messages.

## Result table

Each finished video adds one row to a framed table: row number, time of
completion, size before and after, ratio, playing time, wall-clock time
spent, status (`shrunk`, `copy`, `HEVC`, `FAILED`, `BROKEN`, `LARGER`) and the path relative to
the shrink root. The figures have fixed columns; the path takes the rest of
the width and wraps inside its cell, after a `/` or a space, so a long name
makes the row taller instead of breaking the frame:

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

| Copy | Width | Where |
|---|---|---|
| terminal (and log file) | terminal width, at least 90 columns | rows printed as files finish |
| report | 160 columns | `reports/shrink_results_<ts>.txt`, written and flushed per row |

The report is complete up to the last finished file, even after a crash.
The details behind a row (ffmpeg command, validation, database record)
are written to the log file only; `--verbose` also shows them on the
terminal. Errors (e.g. the last lines of a failed ffmpeg run) stay visible.

## Sleep and idle lock

`shrink` takes a systemd inhibitor lock for its whole run, the same as
wrapping it in `systemd-inhibit --what=sleep:idle`:

~~~bash
systemd-inhibit --list     # lists: mediatools ... mediatools shrink  sleep:idle  block
~~~

The lock is held by a helper process
(`systemd-inhibit ... tail --pid=<shrink pid> -f /dev/null`) in its own
session: Ctrl+C in the terminal does not reach it, and it ends at the
latest when the shrink process ends, even after `kill -9`, so no lock is
left behind. No root rights are needed in a local session: the polkit
defaults of systemd allow `org.freedesktop.login1.inhibit-block-sleep` for
active and inactive local sessions and `-idle` for everyone (see
`/usr/share/polkit-1/actions/org.freedesktop.login1.policy`). If
the lock is refused or `systemd-inhibit` is missing, shrink logs a warning
and runs anyway. `gif --convert` and `gif --commit` take the same lock
(reason `mediatools gif`) since 1.21.0.

## Database

~~~sql
CREATE TABLE files (path text NOT NULL PRIMARY KEY,
                    size integer, modified text);
CREATE TABLE failures (name text NOT NULL PRIMARY KEY, size integer,
                       status text, reason text, at text);
CREATE TABLE meta (key text NOT NULL PRIMARY KEY, value text);   -- since 1.17.5
~~~

* One database per directory with videos; file name `[shrink] db_name`
  (default `shrink.db`).
* **Matching uses the file name**, not the stored absolute path: a database
  describes the files of its own directory, and the stored path still
  points to wherever the collection was when the row was written. A row
  whose size differs from the file today is reported by `progress` as
  "size changed since" and still counts as processed -- nothing is encoded
  twice. Only a file that is at least 1.2 times as large as recorded
  (**regrown**) and not HEVC is encoded again.
* `path` and `modified` (mtime after shrinking, `YYYY-MM-DD HH:MM:SS`) are
  still written for compatibility and traceability.
* `failures` holds videos that could not be shrunk (`FAILED`, `BROKEN`, `LARGER`)
  with their size, status, cause and time. It is kept apart from `files`,
  so `files` still means "processed" for every tool that reads it; older
  versions ignore the extra table. A row applies only while the file has
  the recorded size. Review mode (`--keep-copies`) writes no rows.
* Databases of the first script generation (no `PRIMARY KEY`) are backed up
  next to the original (suffix `.bak_` plus timestamp) and migrated in one
  transaction.
* **One file per directory** (since 1.17.5). `meta` holds the directory the
  file belongs to (`key = 'directory'`). When a shrink run first uses a
  database whose file has more than one hard link, or whose `meta` names
  another directory or none, it repairs it: a shared file is left to the
  other directories, and this directory gets a new file with its own rows
  (written next to it and renamed over this directory's name); a single
  file is cleaned in place. Rows of other directories are those `files`
  rows whose stored path lies in another directory that **exists** (a row
  whose directory no longer exists is kept - the collection may have been
  moved) and those `failures` rows without a file of that name here. Each
  repair is logged as a warning with the numbers. Afterwards the check
  costs one `stat` and one query. Review mode (`--keep-copies`) changes no
  database; `mediatools db-check` repairs a whole tree.

Inspection (normal user, read-only):

~~~bash
sqlite3 -readonly -header -column ~/Pictures/collection/A/Videos/shrink.db \
  "SELECT size, modified, path FROM files ORDER BY modified;"
sqlite3 -readonly -header -column ~/Pictures/collection/A/Videos/shrink.db \
  "SELECT at, status, reason, size, name FROM failures ORDER BY at;"
~~~

## Interruption and failures

| Event | Behaviour |
|---|---|
| `mediatools stop` in any terminal | the current file is finished, validated, copied and recorded; then the run stops |
| `mediatools stop --now`, GUI *Abort now* | the same as SIGTERM: ffmpeg is stopped at once, its partial output is deleted, the original stays untouched; the time spent on that file is lost |
| terminal closed (background mode, the default) | nothing - the run has its own session and continues |
| Ctrl+C (or Ctrl+Z) once, `--foreground` | the same as `mediatools stop` |
| Ctrl+C a second time, SIGTERM, SIGHUP (terminal of a `--foreground` run closed) | ffmpeg is stopped at once; its partial output is deleted; the original stays untouched |
| power failure, kill -9 | see the replacement journal below |
| ffmpeg cannot encode a file, or the output fails validation | logged as `FAILED`, failure row written, ffmpeg messages kept, run continues, exit code 2 |
| the output is not smaller than the original | output deleted, original kept, logged as `LARGER`, failure row written, run continues, exit code unchanged |
| ffmpeg makes no progress for 10 min or duplicates most frames | ffmpeg stopped, logged as `FAILED` with the watchdog's reason, failure row written, ffmpeg messages kept, run continues, exit code 2 |
| video data cannot be decoded (still encrypted, scrambled) | set aside as `BROKEN` before encoding: not encoded, original untouched, failure row written; exit code unchanged |
| a video failed in an earlier run, size unchanged | left out, listed as `FAILED BEFORE`; `--retry-failed` includes it |
| `mediatools shrink` while another shrink runs | refused at once with the PID and the hints `attach` / `stop`, exit code 3 |

**Background mode.** Planning and the confirmation happen in the
terminal. Then (`RunControl.begin_work`) the process forks: the parent
prints how to follow and stop the run and exits, the prompt returns. The
child calls `setsid()` - a new session without controlling terminal, so
closing the window sends it no SIGHUP - reads from `/dev/null`, writes its
terminal output (normally empty; e.g. a Python traceback after a crash) to
`state/shrink.console` and registers its PID in `state/shrink.pid`
together with the log file path. Only then does it take the sleep lock,
so the lock belongs to the process that does the work.

~~~text
shrink continues in the background (pid 12345); the terminal may be closed.
  watch: mediatools attach   (Ctrl+C leaves the view)
  stop:  mediatools stop     (after the current file)
  log:   /home/user/.local/state/mediatools/logs/shrink_2026-11-09_11-30-00.log
~~~

`mediatools attach` (alias `front`) prints the last 30 log lines, then
every new line, and redraws the progress lines, which the run writes
to `state/shrink.status` once per second. Ctrl+C leaves the view; the run
continues. The view ends by itself when the run ends. `--foreground`
keeps the previous behaviour (run bound to the terminal, Ctrl+C stops).

`time mediatools shrink` measures only the part until the run moves into
the background; the log file has the times of the whole run.

**Stopping.** `mediatools stop` works from any terminal and does not
depend on keyboard focus:

~~~bash
mediatools stop
# stop requested: shrink (pid 12345) finishes its current file and ends
~~~

`mediatools stop --now` aborts the current file instead (SIGTERM to the
run): its partial output is deleted, the original stays untouched, a
replacement that has already begun is completed first. The GUI button
*Abort now* does the same after a question. A job from the queue stays in
the queue either way (see "Paused jobs" below).

The command checks that a shrink run is alive (PID file
`state/shrink.pid` in the data directory), creates `state/shrink.stop` and
returns at once. The run checks for this file every 2 seconds, shows
`STOPPING after this file` at the start of its first progress line, completes the
current file and ends with exit code 1. If no run is active, the command
prints `no shrink run is active - nothing to stop`, returns 1 and leaves no
file behind, so a later run is not stopped by mistake. A stop file left by
a crash is removed when the next run starts.

**Only one run.** While a shrink run is alive, a second `mediatools shrink`
is refused before it plans anything:

~~~text
shrink is already running (pid 12345) - watch it with 'mediatools attach', stop it with 'mediatools stop'
~~~

A PID file left by a crashed run does not block: only a living process
counts.

**New release during a run.** `mediatools update` installs a new release
and then calls `mediatools reload`; the command can also be given by hand
after any installation. The running shrink finishes its current file and
then switches, without ending the run:

1. Between two files -- never during an encode or a replacement -- it finds
   the request file `state/shrink.restart`.
2. It starts the installed release once with `--version`. If that fails, or
   the version is the one already running, the request is dropped, a line
   is logged and the run continues unchanged.
3. Otherwise it closes its result table, logs its summary and the line
   `switching from mediatools A to B now`, and replaces itself
   (`os.execv`) by `python -m mediatools shrink` of the same installation
   with the same options plus `--foreground -y`. The process keeps its PID,
   session and console file; `mediatools attach` and `mediatools stop` keep
   working, the log file is continued.
4. The new release plans again. Every file finished so far is in the
   databases, durations and codecs come from the caches, so planning takes
   seconds and the run continues with the files left. It asks no question
   (the run was confirmed) and starts a new result table.

The first switch is possible from a running 1.2.10 on: a run of an older
release does not know the request and simply finishes with its own code
-- nothing is mixed, because mediatools loads all its modules at start.
![Release switch of a running shrink](img/seq_reload.png){width=100%}

**The answer of the job (since 1.7.1).** The job answers every request in
`state/shrink.restart.answer`: `accepted: switching from A to B as soon as
the running file(s) are done`, or `rejected:` with the reason (the
installed release does not start - with the exit code and the last line of
its error output -, or it is the release already running). `mediatools
reload` waits up to 10 seconds for this answer and prints it (exit code 1
for a rejection); `mediatools status` shows it in the line `reload:`. With
`--jobs` above 1 the job checks for a request about every half second, so
the answer comes at once; with one job it comes after the current file.

`mediatools reload` without a running shrink prints `no shrink run is
active - nothing to reload` and returns 1.

**Which release is running?** `mediatools status` answers it in one
command (normal user, reads only):

~~~text
shrink: running (pid 459729)
running:   1.2.12  (started 2026-11-10 03:21:47)
installed: 1.2.15
status:    'mediatools reload' switches to the installed release after the current file
log:       /home/<user>/.local/state/mediatools/logs/shrink_2026-11-10_03-21-47.log
pending:   reload requested, takes effect after the current file
~~~

The running release is the last line `mediatools X (pid N)` in the log
of the running job, the one the PID file names; a switch appends such a
line to the same log. Older log files keep the release of their own run
and say nothing about the current one. The status line says what to do:
`up to date`, `'mediatools reload' ...` (running release 1.2.10 or newer),
or `X cannot switch releases: 'mediatools stop', ...` (older than 1.2.10).
Exit code 0 while a shrink runs, 1 otherwise. `mediatools update` prints
this report at its end.

Because ffmpeg runs in its own process group, a Ctrl+C in the terminal
reaches only mediatools, which decides what happens. The signal handler only
sets flags and never raises an exception, so a replacement in progress
always completes.

**Replacement journal.** Overwriting an original is the only moment in
which data could be lost. The sequence is:

1. flush the validated output to disk (`fsync`),
2. write the marker `newShrinkedFiles/<name>.replace` and flush it,
3. flush the directory `newShrinkedFiles/`, so that the marker's directory
   entry is on disk as well,
4. copy the output into the original (same inode),
5. flush the original,
6. record it in the database,
7. delete the output, delete the marker.

Steps 1-3 guarantee that a marker found after a power failure always comes
with a complete output; without them the file system could have written
the first part of the copy (step 4) while the marker or the output was
still only in memory. If the machine fails anywhere between steps 4 and 7,
the next run finds the marker next to the output and repeats the copy
before it plans anything else; repeating it is harmless. Without a marker,
the original was never touched.

Exit codes: 0 done, 1 stopped by the user, 2 at least one file failed,
3 another shrink run is active.

## Running commands at the same time

| Combination | Possible | Why |
|---|---|---|
| two `shrink` processes | **no** (exit code 3) | one job per machine: both would plan the same files, write the same databases and replace the same originals. More throughput comes from `--jobs N` inside one job: each slot encodes its own file, hard links of one inode never together. |
| `shrink` and `estimate` | yes | `estimate` changes no video and no database; both save the duration and codec caches without losing each other's entries (since 1.9.1) |
| `shrink` and `broken` | yes, with care | `broken --collect` leaves videos alone whose output is in the work folder; stop shrink before a real `--collect` with new candidates (an encode may start on a video while it is measured) |
| `shrink` and `update` | yes | the job switches to the new release after its running files (`reload`) |
| `shrink` and `gif --convert`/`--commit` | **no** (exit code 3) | both write the shrink databases and need the CPU; `gif` without options (report) is possible |
| `broken` inside | one video after the other | every measurement and backup check is one ffmpeg decode, which itself uses several threads; `broken` starts no parallel decodes |

**More parallel encodes.** `--jobs` and `--threads` are fixed for a job;
to change them, stop it (`mediatools stop`, it ends after its running
files) and start it again, e.g. `--jobs 3 --threads 8`. Whether that is
faster depends on whether the CPU is already busy: compare the MB/s of the
plan line (`at the measured ... MB/s`) after an hour.

## Faster planning

Durations and codecs that are not in the caches yet are probed with
`probe_jobs` ffprobe processes at the same time (default 8) and saved
every 500 files; the check that follows reads them from the cache. A
first plan of a large tree is about that many times faster.

# estimate

What shrinking could still free, and how long it would take - without
changing anything (no database, no video; it may run while a shrink job is
active). It runs only when you call it; `shrink` never starts it.

~~~bash
mediatools estimate                            # [collection] root
mediatools estimate ~/Pictures/collection      # another folder
mediatools estimate --up 2                     # [collection] root and 2 parent folders
mediatools estimate --up-to ~                  # every parent folder up to the home folder
~~~

| Option | Meaning |
|---|---|
| `PATH` | the folder `L1` (default `[collection] root`) |
| `--up N` | also its `N` parent folders as `L2`, `L3` ... |
| `--up-to DIR` | also every parent folder up to `DIR` (must contain `L1`) |
| `--overhead SECONDS` | fixed time per video instead of the value fitted from the ledger |
| `--probe-jobs N` | ffprobe processes at the same time (default: CPU threads, at most 16) |
| `--ext` | video extensions (default `mp4`) |

It plans exactly like `shrink` without `--min-seconds`: videos recorded in a
shrink database, recorded as failed or already HEVC are left out, and a
video with several hard-linked names counts once. The rest is grouped by
**level**, **playing time** (the bands of `--min-seconds`) and **bit rate**
(size x 8 / playing time, a rough measure of quality: a high bit rate has
the most to lose).

**Levels.** `L1` is the given folder, `L2` its parent and so on. Each
level counts only what it *adds* to the level inside it: the `L2` rows are
the videos in the parent folder that are not in `L1`. So the output answers
"what does going one level up bring, and at which `--min-seconds`". All
levels are planned in one walk of the outermost folder. The console names
only `L1`, `L2` ...; the folders are listed at the start of the report file.

For each group it estimates from what was measured so far:

| Value | Source |
|---|---|
| output share | ledger: output / source bytes of the shrunk videos of the same bit-rate class (at least 20 measured, else the overall share) |
| time | ledger: the time of each video fitted as `a + b x playing time` with one `b` per bit-rate class (least squares); `a` is what every video costs regardless of its length - start, trial decode, validation, flushing; scaled to the measured wall-clock speed of shrinking (parallel encodes included) |

The time grows with the **playing time**, not with the size: the encoder
works frame by frame, so a small video with a low bit rate is not fast.

The fixed part `a` matters for many short videos. It is only **measured**
when the ledger holds at least 20 videos shorter than 5 min; before that
it is extrapolated from long videos and may be far off. The output then
says `extrapolated`, shows the fixed part as `0 to N s` and every time as a
range from the optimistic (0 s) to the cautious value (`N s`); the groups
are ranked by the cautious time. Shrinking some short videos first (e.g.
`shrink --order smallest` for a few hours) makes it measured.
`--overhead SECONDS` sets the fixed part by hand.

**Speed of the estimate itself.** The first run over a large tree spends
its time in ffprobe. A video missing in the caches is probed once for both
duration and codec, `--probe-jobs` at a time, and the results are kept in
the caches of shrink; a second run reads them from there. The settings
`--jobs` and `--threads` of `shrink` concern the encoder and do not apply.

Output (numbers illustrative):

~~~text
estimate for L1 and 2 level(s) above (nothing is changed; the paths are in the report)
planned in 6 min (one walk, ffprobe 16 at a time)
left out: already processed (database) 2752 | failed before 3 | already HEVC 410 | further hard-link names 12
basis: output 17 % of the source and 2.4 MB/s (measured on 2752 video(s)); per bit rate ...
fixed time per video: 0 to 52.4 s (extrapolated from 3345 video(s), only 0 of them shorter than 5 min - ...)
levels: L1 = the given folder, L2 = its parent ... - each row counts only what a level adds to the level inside it
34174 video(s) not shrunk yet - best groups first (most GiB freed per hour), first 20:
  level length     bit rate      files      GiB  freed GiB   hours  h min  GiB/h  sum freed sum hours
  L1    2-5 min    >= 8 Mbit/s     900    180.0      151.0    20.1   12.5    7.5      151.0      20.1
  L1    1-2 min    4-8 Mbit/s     1200     70.0       58.0     8.9    4.0    6.5      209.0      29.0
  ...
what each --min-seconds would take in - L1 only:
  --min-seconds 300         2 files      0.6 GiB -> about     0.5 GiB freed in 5 min
  --min-seconds 120      1748 files    264.2 GiB -> about   219.7 GiB freed in 1 d 7 h to 1 d 22 h
  ...
what each --min-seconds would take in - L2 only:
  ...
report: <state>/reports/shrink_estimate_<time>.tsv
~~~

The first rows are the best next step; *sum freed* and *sum hours* tell
what taking the groups down to that row yields and costs (cautious);
*h min* is the optimistic time and appears only while the fixed part is
extrapolated. The console
shows the first 20 groups; the report file has all of them with a `level`
column, and the folders of the levels as comment lines (`# L1 <folder>`).

## Proposed jobs

~~~bash
mediatools estimate --up 2 --suggest 5             # propose up to 5 shrink jobs
mediatools estimate --up 2 --suggest 5 --queue     # ... and put them into the queue
~~~

`shrink` selects by folder and playing time, not by bit rate, so a
proposed job is "folder of level `Lk` with `--min-seconds s`": it takes
every group of that level and the levels inside it whose length band
starts at `s` or later. Of all such combinations the one that frees the
most per hour (cautious time) comes first; its groups are taken, the rest
is ranked again. Run in this order, each job finds the earlier ones done.
A job that would free less than 1 GiB is not proposed.

~~~text
proposed shrink jobs, the most space per hour first:
  1. shrink L1 --min-seconds 120   1641 files    207.1 GiB freed in 1 d 9 h  (6.3 GiB/h; total 207.1 GiB in 1 d 9 h)
  2. shrink L3 --min-seconds 1800    87 files     45.4 GiB freed in 15 h ...
~~~

With `--queue` the jobs go into the shrink queue (see `queue`) with the
settings of the most recently active shrink job (CRF, preset, `--jobs`,
`--threads`); `--retry-failed` and `--keep-copies` are not taken over.

# queue

Shrink jobs that run one after the other, in list order.

~~~bash
mediatools queue                                           # list
mediatools queue --add "~/Videos --min-seconds 120 --jobs 2 --threads 11"
mediatools queue --add "~/Videos --min-seconds 0" --note "short ones" --first
mediatools queue --move 3 --to 1                           # job 3 becomes the next
mediatools queue --remove 2
mediatools queue --clear
mediatools queue --run                                     # start the first job now
~~~

| Option | Meaning |
|---|---|
| `--add "ARGS"` | arguments of `mediatools shrink` as one text, folder first; checked like a `shrink` command line, the folder is stored as an absolute path |
| `--note TEXT`, `--first` | with `--add`: a note in the list; put the job first |
| `--remove N`, `--move N --to M`, `--clear` | change the list (positions start at 1) |
| `--run` | start the first job when no shrink runs; if one runs, the job stays first |

**How it runs.** When a shrink job ends normally - done, or done with
failed files - it takes the first queued job and continues with it in the
same background process (watch it with `attach`, as before). A declined
start does not continue the queue. `mediatools stop` ends the current job
and **pauses** the queue: nothing starts by itself until `queue --run` or
another shrink job ends normally. `mediatools status` shows how many jobs
wait. The queue is `<state>/shrink_queue.json` (mode 600).

**Paused jobs.** A job that does not end normally is not lost: stopped
(`mediatools stop`, with or without `--now`, GUI *Stop after current file*
or *Abort now*) or ended by an error, it goes back to the queue as first
entry, marked *paused* (list: `1. mediatools shrink ...   (paused
2026-11-24 20:15)`, GUI: `1 paused`). After *Stop, then next* it waits
behind the job that starts. You decide what happens to it: *Continue*
(`queue --run`) goes on where it stopped - the shrink databases skip every
finished video, and the new plan also takes videos added since - and
*Remove* (`queue --remove 1`) drops it. While a job runs it is kept in
`<state>/shrink_queue.json.current` with the process ID; if a crash left
that record behind, the next `mediatools queue` or the GUI puts the job
back as paused entry - but only while no shrink runs: the job moves into
the background with a new process ID, so the ID in the record belongs to
the ended starter (up to 1.15.3 the GUI therefore showed a job started
with *Continue* a second time, as `1 paused`).

Jobs whose folders overlap are no problem: a later job skips every video
an earlier one has shrunk (shrink databases), so the order of the queue is
the order in which the work is done. The job list counts a video for every
remembered job that includes it, so the progress of a sub-folder job grows
while a job on its parent folder shrinks its videos.

# progress

~~~bash
mediatools progress ~/Pictures/collection
~~~

(numbers illustrative)

~~~text
videos: 20000 | processed: 12000 (of which size changed since: 12) |
regrown: 40 | todo: 7960 | to encode: 640.0 GiB
databases: 900 | rows without a matching file: 40
estimated encoding time at the measured 1.5 MB/s: about 5 d 7 h
~~~

* **processed** -- the file name is recorded in the database of its
  directory; **size changed since** -- recorded, but the file has another
  size today (still counted as processed);
* **regrown** -- recorded, but now at least 1.2 times as large (an
  original restored over its shrunk version); `shrink` encodes it again
  unless it is already HEVC;
* **todo** -- not recorded; **to encode** is the volume of todo and
  regrown together;
* **rows without a matching file** -- the file was deleted or renamed
  after it was recorded.

The four lists go to `reports/progress_{done,changed,regrown,todo}_<ts>.txt`. The
command creates no database and changes nothing.

# triage

## Workflow

~~~bash
mediatools triage ~/Pictures/collection --dry-run
mediatools triage ~/Pictures/collection/A --batch 3
mediatools triage ~/Pictures/collection --min-seconds 10 --max-seconds 30
~~~

1. **Count first.** `CandidateFinder` collects all clips within the
   duration range that are not on the kept list; empty placeholders are
   skipped. Durations come from `~/.cache/mediatools/triage_durations.tsv` when size and
   modification time are unchanged, otherwise from ffprobe. The session then
   reports, for example (numbers illustrative):

~~~text
412 of 18230 videos match: 42 batch(es) of up to 10, total clip length 196 min,
estimated review time about 75 min
CLOSE a window = REMOVE that video (an empty placeholder keeps its name);
leave it OPEN = KEEP it.
Start the review? [Y/n]
~~~

   The estimate assumes that each batch is watched once through its longest
   clip plus 15 s for the decision. `--dry-run` prints the list and this
   report and stops; `-y` skips only this start question.
2. `PlayerSession` starts one player process per clip (VLC muted and
   looping by default), then waits 3 s and flags processes that already
   ended.
3. **Close the window of every video to remove; leave the windows of the
   videos to keep open.** Then press Enter (`s` skips the batch, `q` quits).
4. Classification and summary, then confirmation -- always, also with `-y`:

| Process state | Meaning | Action after `y` |
|---|---|---|
| running (window still open) | keep | close window, add to kept list |
| ended with 0 after the start window (window closed) | remove | remove file and its `_flat` links, leave placeholder |
| ended within 3 s or with code ≠ 0 | player error | keep, not added to kept list |

## Placeholders

A removed video is replaced by an empty file (0 bytes) with the same name.
Download tools that skip files whose name already exists therefore do not
fetch it again. Details:

* The original goes to the trash (or is deleted with `--delete`); the
  placeholder is created right afterwards and never overwrites a file.
* `shrink`, `progress`, `flatten` and `triage` ignore 0-byte files.
* `sync` passes `--min-size=1` to rsync: the placeholder is not copied over
  the full file on the backup, and because the placeholder is newer, `-u`
  prevents a reverse sync from restoring the old file over it.
* `snapshot` treats the placeholder like any change: the newest snapshot
  holds the empty file, older snapshots keep the video.
* Every removal is appended to `state/triage_discarded.tsv`
  (`time<TAB>size<TAB>path`).
* `--no-placeholder` removes the name completely.

Whether a particular downloader treats a 0-byte file as "already present" or
as an incomplete download is a property of that downloader; test it with a
single file before a large session.

## Why `_flat` links are removed too

A hard link keeps the data alive. Removing only the original name of a clip
while its `_flat` link still exists frees no space.
`FlatLinkResolver` finds, by inode, all names of the file in the `_flat`
directories of its ancestors; they are removed together. Hard links outside
`_flat` (e.g. from a deduplication tool in another unit) are not touched;
the summary shows `[!N further hard link(s) elsewhere: space not freed]`.

## Recovering

~~~bash
gio trash --list
gio trash --restore "trash:///x.mp4"
~~~

Trashed files occupy space until the trash is emptied (`gio trash --empty`).

| Option | Default | Meaning |
|---|---|---|
| `--max-seconds` / `--min-seconds` | 60 / 0 | duration range |
| `--batch` | 10 | windows per batch |
| `--player` | `vlc` | e.g. `mpv`, `"flatpak run org.videolan.VLC"` |
| `--audio` | off | play with sound |
| `--delete` | off | permanent deletion instead of trash |
| `--no-placeholder` | off | do not leave an empty file under the removed name |
| `-y` | off | skip the start question; batches are still confirmed |
| `--include-kept` | off | show kept clips again |
| `--dry-run` | off | list candidates only |

# broken

## Purpose

A video whose data cannot be decoded - cut off by an interrupted download,
or scrambled - fails every encode, wastes space and spoils a playlist.
`shrink` notices such files before encoding (trial decode of the first
seconds) and records them as `BROKEN`, but leaves them in place.
`broken` sets them aside per shrink root, measures how much of each is
still usable and lets the user decide about every one: play, repair, keep
or delete.

~~~bash
mediatools broken ~/Pictures/collection --collect --dry-run   # measure and list only
mediatools broken ~/Pictures/collection --collect             # measure, ask, move
mediatools broken ~/Pictures/collection --backup-check        # look for intact copies
mediatools broken ~/Pictures/collection --review              # decide video by video
mediatools broken ~/Pictures/collection                       # list what is set aside
~~~

## Step by step

The usual order, with the backup disk plugged in and unlocked:

| Step | Command | What happens | What does not happen |
|---|---|---|---|
| 1 | `mediatools stop` | shrink ends after its running files | - |
| 2 | `broken PATH --collect --dry-run --report FILE` | measure (or take stored measurements), list, preview of the backup check | nothing is moved or stored |
| 3 | `broken PATH --collect --report FILE` | false alarms back to shrink, damaged videos into `_broken`, backup check | nothing is repaired or deleted |
| 4 | `broken PATH --review` | decide per video: recover, repair, keep, delete | repair and delete only after a backup check without an intact copy |
| 5 | `mediatools shrink ...` | shrink continues | videos in `_broken` are never touched |

`PATH` may be a parent folder: all `_broken` folders below it are read
(see *Several _broken folders*). `--recheck` measures and checks again
although results exist.

## Several _broken folders

Every path on which `broken` runs keeps its own `_broken` folder, just as
every directory keeps its own `shrink.db`. A run on a parent folder reads
all `_broken` folders below it first (`QuarantineSet`) and names them at the
start:

~~~text
_broken folder _broken: 0 video(s) set aside
_broken folder sub/_broken: 2 video(s) set aside
backup: /mnt/backup/USER available
~~~

A video set aside in any of them is not collected again; listing, backup
check, re-measuring and review cover all of them. New finds go into the
`_broken` folder of the given path.

## Stored measurements

A measurement decodes the whole video. It is kept in
`<state>/state/assessments.json` (mode 600) with the size and modification
time of the file and used again as long as both and the measuring method
are unchanged (log: `stored measurement of ... used`). A changed file, an
unreadable entry or `--recheck` lead to a new measurement. The same rule
holds for the backup check: a video with a result is checked again only
with `--recheck` or when the backup copy changed after the check.

## Collecting

Sources (`BrokenFinder`):

* every video recorded as `BROKEN` in a shrink database whose size is
  unchanged, except videos a user kept after a review;
* with `--report FILE`: the videos of a tab-separated report with a column
  `path`; if it has a column `check`, only rows whose check names an error
  or a broken file (e.g. `E decode-ERROR`, `D broken`).

Videos recorded as `FAILED` are not collected: there only the encode
failed, the source may be intact. Videos whose output lies in shrink's work
folder (`newShrinkedFiles/<name>`) stay in place, because an encode is
running or an interrupted replacement waits for its recovery.

Each video is decoded once completely (`Assessor`, lowest CPU priority).
One ffmpeg run decodes the first video stream to nothing and passes it
through the filters `freezedetect` (picture does not change, e.g. grey
frames) and `blackdetect`; the progress output tells how far decoding got,
and the log flag `level` marks every error line. Measured are:

| Value | Meaning |
|---|---|
| duration | container duration |
| decodes | share of the duration that decoded |
| usable | share of the duration that decoded and shows a moving picture |
| decoder errors | number of error lines |

Classification (`Assessment`):

| Class | Rule | Folder |
|---|---|---|
| hopeless | does not open, or < 10 % decodes, or > 90 % of the decoded part is still or black | `_broken/hoffnungslos/` |
| promising | every other video | `_broken/aussichtsreich/` |

Flicker and block artefacts cannot be recognised reliably by a filter;
such videos are classified promising and shown to the user. The plan is
listed (class, measurement, reason, path) and confirmed (`-y` skips the
question, `--dry-run` stops after the list).

## Setting aside

`Quarantine` moves each video with `rename` (same file system: no copy,
instant) to `_broken/<folder>/<path relative to the root>`. The first
folder below the class folder is therefore still the unit, and every
folder of the origin is kept. **All hard link names of the video inside the
root move with it**, including its `_flat` names; otherwise the damaged
data would stay visible under another name. Names outside the root cannot
be found; their number is recorded and reported. A taken target name gets
`.1`, `.2`, ... before the extension.

`_broken/manifest.jsonl` (mode 600, one JSON object per line) records per
video: number, class, every `[original, quarantined]` name pair, the
measurement, the reason, the state (`open`, `restored`, `repaired`,
`deleted`), the time and the number of names outside the root. Restore and
repair rely on it.

## False alarms and re-measuring

The trial decode of shrink counts error lines of ffmpeg. Before 1.7.1 it
also counted the lines of the `null` muxer at the end of its pipeline
(`non monotonically increasing dts`): irregular time stamps that players
ignore. Such videos were recorded as `BROKEN` although they play normally.
Since 1.7.1 these lines are not counted (`DecodeCheck.relevant`), and the
measurement decodes the sound as well.

A video that opens, decodes to at least 99 % without a single decoder error
and shows a moving picture counts as **not damaged**:

* `--collect` does not move it; its `BROKEN` entry is removed, so the next
  shrink run encodes it (log: `false alarm, not damaged`).
* Videos already in `_broken` measured by 1.7.0 (manifest without
  `method`) are measured again by `--collect` and at the start of the
  review. Those not damaged go back for shrink (state `released`).
  Since 1.8.0 every result is reported, damaged or not
  (`re-measured 1/5: damaged, hopeless (...)`).

## Backup check

**Nothing is repaired or deleted before the backup was checked.** The
backup disk holds a copy of the home directory under the same relative
paths:

~~~bash
mediatools config --set broken.backup=/mnt/backup/USER   # backup copy of the home
mediatools config --set broken.backup_of=                # directory it mirrors (empty: home)
~~~

`BackupMirror` checks in two passes:

1. **Same path:** `<home>/a/b.mp4` is looked for as `<backup>/a/b.mp4`, for
   every hard link name of the video.
2. **Search:** videos without an intact copy there are noted and searched
   for afterwards by file name in the *whole* backup (one walk for all).

A copy counts as **intact** only if it decodes completely without a
decoder error (all streams, lowest CPU priority): a cut-off download may
have reached the backup in the same state. Of several copies the largest
intact one wins. Result per video in the manifest: `intact`, `damaged`
(copies exist, none clean) or `missing`. The backup is only read.

Before the check `broken` makes sure the disk is really there: the backup
directory exists, it lies on another file system than the collection (an
empty mount point belongs to the system disk) and it holds the mirror of the
shrink root (a locked encrypted folder shows only scrambled names). If not,
it says why - e.g. `backup disk not mounted` - and nothing is decided.

The check runs automatically after `--collect`, with `--backup-check` for
the set-aside videos that have no result yet (`--recheck`: all), and with
`c` in the review. A dry run (`--collect --dry-run`) shows the result for
the videos not moved yet *and* for set-aside videos without a result, but
stores nothing; `--review` and `--backup-check` are not carried out in a
dry run (the log says so).

~~~bash
mediatools broken --backup-check            # check all set-aside videos now
~~~

## Review

`--review` runs in a terminal or in the GUI (tab *broken*, option
*--review*): there every question appears as a dialog with one button per
answer. The player starts with sound at `[broken] volume` percent (default
30; VLC `--gain`, mpv `--volume`); `--mute` plays without sound.

Videos measured by an older method are measured again first. Then the
promising videos come, the most usable first, each on its own. The answers
offered depend on the measurement and the backup check:

| Key | Action | Offered |
|---|---|---|
| `p` | play the damaged video; close the question when done | always |
| `c` | check the backup for this video | until checked |
| `b` | recover: copy the intact backup version into place under all names, remove the damaged copies, clear the failure entry (shrink encodes it again) | intact copy found |
| `r` | repair (see below) | checked, no intact copy |
| `k` | keep: every name goes back; a video that is not damaged goes back to shrink, a damaged one is recorded as `BROKEN` with the reason `kept after review` | always |
| `d` | delete every name (trash; `--delete`: permanently), forget the failure entry, mark it for a new download (below) | checked, no intact copy |
| `s` / `q` | skip / end the review | always |

The default answer follows the state: keep for a video that is not damaged,
recover with an intact copy, check while unchecked, otherwise repair from
50 % usable content on, else play.

Then the hopeless videos as a group: `v` shows up to three of them, `c`
checks the backup for all unchecked ones, `b` recovers all with an intact
copy, `a` deletes all checked ones *without* an intact copy after one
confirmation, `o` goes through them one by one.

## Repair

`RepairEncoder` reads the damaged video with error tolerance
(`-err_detect ignore_err -fflags +discardcorrupt`: damaged packets are
dropped, decoding goes on as far as the data reaches) and encodes it with
the settings of shrink (libx265, CRF 28, `[shrink] preset`, lowest CPU
priority) into `repaired-<name>` next to the damaged copy; the extension
and with it the container stay the same. The result is accepted only if
it has a video stream and decodes completely without a single error line.
Its length is shown in relation to the original. After playing it
(`p`), `a` accepts it: it takes the first original name, every further name
becomes a hard link to it again, the damaged copies are removed, and it is
recorded as shrunk in the databases of its directories. `x` discards it.

## New download

A downloader that keeps a database of fetched media skips a medium marked
as downloaded there - also when its file was cut off. If
`[broken] downloader_db` names such a database relative to a unit folder,
a deleted video is marked there as not downloaded:

~~~bash
mediatools config --set broken.downloader_db=Metadata/media.db
~~~

`DownloaderDatabase` looks for the file in the video's folder and every
folder above it up to the root. Expected is an SQLite table `medias` with
the columns `directory`, `filename` and `downloaded`. The row is chosen by
file name; if the name occurs more than once, the row whose directory ends
with the video's folder relative to the unit is taken. Without a unique row
nothing changes and the log says why.

## Options

| Option | Default | Meaning |
|---|---|---|
| `PATH` | `[collection] root` | shrink root; `_broken` is created there |
| `--collect` | off | find, measure, list, ask, move |
| `--report TSV` | none | further videos from a report |
| `--dry-run` | off | with `--collect`: measure and list only |
| `-y` | off | with `--collect`: move without asking |
| `--backup-check` | off | check every set-aside video against the backup |
| `--review` | off | decide video by video (terminal or GUI) |
| `--player` | `vlc` | as in triage |
| `--mute` | off | play without sound (default: `[broken] volume` %) |
| `--delete` | off | permanent deletion instead of trash |

`--dry-run` without `--collect` is an error. Without `--collect`,
`--backup-check` and `--review` the set-aside videos are listed with their
backup state and a hint how to go on.

# flatten

## Concept

![flatten workflow](img/flatten_flow.png){width=95%}

The start directory is the **master level**; each direct sub-directory is a
**unit**. Every media file below a unit (videos, images, audio; no
databases) gets a hard link in `<unit>/_flat/`. Files lying directly in the
unit are linked with their unchanged name, so `_flat` is complete.

~~~bash
mediatools flatten ~/Pictures/collection --dry-run
mediatools flatten ~/Pictures/collection
mediatools flatten ~/Pictures/collection --prune
mediatools flatten ~/Pictures/collection --no-abbrev
mediatools flatten --undo \
  ~/.local/share/mediatools/plans/flatten_2026-11-03_13-12-52.tsv
~~~

`--no-abbrev` never shortens a folder name: the abbreviations of
`[flatten] abbreviations` are not used at naming level 1 (see *Naming*); a
name that is too long is then cut at level 2 or 3 at once.

## Naming

The limit is read at run time with `os.statvfs(unit).f_namemax` and counted
in **bytes** (UTF-8). eCryptfs with encrypted file names reports 143 bytes
on a lower file system with 255; ext4 and fscrypt report 255.

| Level | Rule |
|---|---|
| 0 | path components joined with `__`, original file name unchanged |
| 1 | folder names from `[flatten] abbreviations` shortened (default `Videos` V, `Images` I, `Audios` U), `<id> <date> <time>` folders compacted to `<id>-<YYYYMMDD>T<hhmmss>` |
| 2 | level 1, then the front of the file stem is cut; the tail (usually an id) is kept; `~` marks the cut |
| 3 | directory part replaced by an 8-digit SHA-1 prefix, stem cut |

Example of level 2 (limit 80 bytes, `abbreviations = footage=f, sessions=s,
Videos=V`):

~~~text
f__s__987654321-20240501T100000__V__~h_extended_commentary_and_extras_a1b2c3.mp4
~~~

In a simulation over a real collection of more than 100,000 media files
with a limit of 143 bytes, more than 99.9 % of the names fitted at level 0;
the rest needed level 1 or 2, none was impossible and no collision
occurred. If two sources would get the same name, the second gets
`~<6-digit hash>` before the extension.

The separator `__` was chosen because it hardly ever occurs in real folder
and file names; `_` alone occurs almost everywhere.

## Traceability

* `<unit>/_flat/_index.tsv` -- one line `link name<TAB>source path relative
  to the unit`, written atomically.
* By inode, independent of any file:

~~~bash
find ~/Pictures/collection/A -samefile "$HOME/Pictures/collection/A/_flat/LINKNAME"
~~~

## Re-runs, replaced sources, pruning, undo

| Situation | Action |
|---|---|
| source inode already present in `_flat` (any name) | `ok`, nothing done |
| new source | `link` |
| same source path, new inode (file was replaced, e.g. re-downloaded) | `relink` (atomic: temporary link + rename) |
| source gone, link still in `_flat` | `prune` -- only with `--prune` |
| name impossible within the limit | `skip`, listed in the plan |

Each run saves `plans/flatten_<ts>.tsv`. `--undo PLAN` removes exactly the
links of that plan that are still identical to their source.

# duplicates

Reports videos that are stored more than once. Without `--link` **it
changes nothing**; `--link` replaces identical copies by hard links (see
below).

~~~bash
mediatools duplicates PATH                   # identical files and likely copies
mediatools duplicates PATH --exact-only      # identical files only, no ffprobe
mediatools duplicates PATH --min-size 50     # leave out files smaller than 50 MB (default 1 MB)
~~~

Every file (inode) is looked at once: several names of one hard-linked
file share their data and are **no** duplicates; the console reports how
many such names there are.

| Stage | Criterion | Certainty |
|---|---|---|
| exact | same size, then the same SHA-256 over size, first and last MiB, then the same SHA-256 of the whole file | identical content |
| likely | a shared identifying part of the name and the same playing time (difference at most 1 s or 1 % of the longer one) | a candidate for review |

An **identifying part of the name** is a recording time stamp
(`YYYYMMDD` and `HHMMSS`, with or without a separator) or a run of at least
8 letters and digits with at least 3 digits - IDs and hash fragments.
Bare dates, words with a year (`party2023`), plain words and numbers with
fewer than 10 digits do not count. A part shared by more than 20 files is
too common and ignored. Typical finds: a copy renamed with a prefix, or a
copy that was shrunk while the other one was not - their content differs,
so only the second stage finds them.

The console shows counts and sizes only: per stage the number of groups and
files, and the space that would be freed if only the **smallest** file of
each group stayed, then the ten largest groups as sizes. The report
`<state>/reports/duplicates_<time>.tsv` (mode 600) lists every file of
every group: stage, group, size in bytes, playing time, number of hard
links, SHA-256 (exact stage), path. Digests are cached in
`~/.cache/mediatools/duplicates_sha256.tsv` (by path, size and mtime) and
playing times in the cache shared with triage and estimate, so a second
run reads only new or changed files in full.

Reading every file of the same size in full takes time on a large
collection; progress is logged every 30 s with the amount read so far.

## Replacing identical copies by hard links

~~~bash
mediatools duplicates PATH --link                      # plan, show, ask, then link
mediatools duplicates PATH --link --yes                # without the question
mediatools duplicates --undo ~/.local/state/mediatools/plans/duplicates_<time>.json
~~~

Since 1.19.0. Only **exact** duplicates (the same SHA-256 of the whole
file) are linked; likely duplicates are never touched. Per group one file
stays, the **keeper**: the one with most hard links, then the oldest, then
the shortest path. Every name of every other file of the group becomes a
hard link to the keeper, so all names show the same data and the space of
the other files is freed - except for a file that also has a name outside
the searched tree: its data stays there (the plan counts such files).
Groups whose files lie on different file systems are left out (a hard
link cannot cross them).

The plan is stored in `<state>/plans/duplicates_<time>.json` (mode 600)
before anything changes, and the numbers are shown before the question
`Replace N name(s) by hard links? [y/N]`. Each replacement checks first
that the name is still the planned file (device, inode, size, time stamp)
and the keeper still the planned one; changed files are left alone and
counted. The link is created under a hidden temporary name in the same
folder and renamed over the old name, so a name is never missing. A
linked name shows the keeper's time stamp and permissions (one file).

`--undo PLAN` gives every replaced file a copy of its own again with its
old time stamp and permissions, as long as the name is still a link to
the keeper; names that shared one file before share the restored copy
again. It needs the space of the copies. Both `--link` and `--undo`
refuse to run while a shrink job runs (exit code 3), because the job may
be encoding one of the files.

**Backups.** `mediatools sync` copies with `rsync -aH`: names that are hard
links of one file in the source become hard links in the target as well,
also where the target already holds separate copies (checked with rsync
3.2.7: the existing copy is replaced by a link, itemised as `hf`). The
backup therefore frees the same space at its next `sync`. Older snapshots
of `mediatools snapshot` keep their separate copies until they are rotated
out.

# gif

Turns animated GIFs into videos and, in a second step, removes the GIFs.
Since 1.20.0. Since 1.23.0 the recommended way is `mediatools shrink
--media gif` (conversion as a shrink run in the background, with `attach`,
`stop` and the shrink monitor) and `mediatools shrink --media gif --accept`
(= `gif --commit`); the command `gif` below works as before and also gives
the report.

~~~bash
mediatools gif PATH                      # report only: counts, sizes, estimate - changes nothing
mediatools gif PATH --convert            # write x.mp4 next to every x.gif; the GIFs stay
mediatools gif PATH --convert --jobs 4   # four GIFs at a time (default: a quarter of the CPU threads)
mediatools gif PATH --commit             # remove the converted GIFs (plan, question)
mediatools gif PATH --min-size 5         # only GIFs of at least 5 MB (default 1 MB)
~~~

**Why.** A GIF stores every frame with at most 256 colours and a weak
compression; an AV1 video of the same animation needs a fraction of the
space and plays with less CPU. The settings - SVT-AV1, 4:2:0, CRF 30,
preset 6 - were chosen in November 2026 by encoding samples of the
collection in several codecs and quality steps and looking at them side by
side: the video took 2-9 % of the GIF size (6.6 % on average for GIFs of
40-50 MB) and was judged at least as good, because AV1 smooths the dither
noise of the GIFs. By the SSIM measure the video differs from the GIF; the
decision was made by eye. Every frame keeps its display time
(`-fps_mode passthrough`); an odd width or height is padded by one pixel.

**Steps.**

![gif flow](img/gif_flow.png){width=95%}

| Step | What happens | Changes |
|---|---|---|
| report (no option) | counts GIFs per origin and status, estimates the space | nothing |
| `--convert` | per GIF: transparency check, single-image check (since 1.31.0), an existing `x.mp4` checked (see below), encode to a hidden temporary name, decode the video completely and compare the frame count, compare the sizes, rename to `x.mp4` (or a free name), record | `x.mp4`, table `gifs` |
| review | GUI *Jobs > Review GIF results...* (since 1.28.0): play GIF and video, *Reject* what is not good; or play some videos by hand | rejected: `x.mp4` deleted, status `rejected` |
| `--commit` | check every GIF again (size and SHA-256 as recorded, video present), plan, question, remove | the GIFs, `_flat` names |

A video that mediatools encodes is kept only if it decodes, has exactly as
many frames as the GIF and is **smaller** (an existing `x.mp4` is judged by
size, playing time and pictures instead, see below). GIFs with transparent pixels are not converted - MP4
video has no transparency (status `transparent`). A GIF that shows a single
image is not converted either (status `still`, since 1.31.0): it has exactly
one frame, or every frame decodes to the same pixels (`ffmpeg -f framemd5`,
whatever the display times). The check is exact, without a threshold: a
GIF whose frames differ in a few pixels - for example by the dithering of
the GIF encoder - counts as moving and is converted. An existing `x.mp4` is
checked (since 1.30.0; rules of 1.32.0):

| The existing `x.mp4` ... | Result |
|---|---|
| decodes completely, has the GIF's width and height (or those padded to even numbers, as the encoder does), is smaller, plays as long as the GIF (at most one mean GIF frame time apart) and shows its pictures (mean SSIM of all frames at least 0.90) | adopted as the conversion: status `converted`, reason `adopted: ...`; the GIF waits for accept like any other |
| does not decode | broken: the GIF is converted and the video **replaces** it under every `.mp4` name of the GIF (reason `replaced: ...`); if the conversion fails, the broken file stays as it is |
| has another width or height (e.g. a smaller copy) | stays untouched; the GIF is converted to the first free name `x~2.mp4`, `x~3.mp4` ... (reason `own name: ...`); review, reject and accept use that name |
| plays longer or shorter, shows other pictures, is not smaller | `taken` with a reason `taken: checked, ...` that names the check; the video is not touched |

The frame count is **not** compared (it was in 1.30.0 and 1.31.0): a
video made with a fixed frame rate repeats GIF frames until each frame's
display time is filled - 64 GIF frames of 0.08 s become 153 frames at
30/s. For the picture check the GIF is resampled to the video's frame rate
and both are compared frame by frame with SSIM (structural similarity,
0 to 1; 1 = equal). Comparing a few seek points instead is not reliable:
seeking lands on neighbouring GIF frames. Measured: a fixed-rate copy of a
GIF 0.92-0.99, other animations of the same size 0.33-0.46.

A `taken` GIF is checked again when its size changes, its `x.mp4` is gone,
or with `--retry-failed`. GIFs recorded `taken` by a release before 1.30.0
(reason `taken: a file with the video's name exists already`), and those
refused by the frame-count, size or decoding rule of 1.30.0/1.31.0, are
checked once by the next run.
Results are stored per folder in the table `gifs` of the shrink database
(`[shrink] db_name`): name, size, SHA-256, video name and size, status
(`converted`, `committed`, `small`, `still`, `transparent`, `larger`, `failed`,
`taken`, `rejected`),
reason, time. A GIF whose last attempt failed is tried again only when its
size changed.

**Hard links.** Several names of one GIF file (hard links, e.g. a second
folder tree that shares the data) are one entry: the report counts the file
once and names the number of further names, `--convert` encodes it once and
gives every name its `.mp4` name as a hard link of the one video (if that
name is another file, the first free one of `x~2.mp4`, `x~3.mp4` ...;
since 1.32.0), and
`--commit` removes all names together - each by the rule of its own folder
(see below). Removing only some names would free nothing. If one name lies
in a folder of the downloader with a `medias` table, the whole file is left
alone. If the `.mp4` names of several names are different files, or one
is a symbolic link, the file is not converted (status `taken`, reason
`taken: checked, ...`); if they are one video, it is checked as above and
every name without its `.mp4` name gets a hard link of it.

**Origin of a folder.** Downloaders decide by their own records whether a
file is already there; a GIF that disappears must not make them fetch it
again. `mediatools gif` therefore looks at the folder and every parent up to
the root for a downloader database (in the folder itself and in its direct
subfolders, hidden ones included):

| Origin | Recognised by | What `--commit` does |
|---|---|---|
| downloader with a `medias` table | table `medias` with the columns `filename` and `downloaded` | nothing - these GIFs are left alone (the downloader keeps track by its database, and there are only a few GIFs) |
| downloader with `campaign` tables | tables `campaign` and `post_tier` | the GIF becomes a symbolic link `x.gif -> x.mp4` (to the recorded video name, e.g. `x~2.mp4`, since 1.32.0): a check whether `x.gif` exists still succeeds; the link takes no space |
| none | - | the GIF is deleted |

**Removing the GIFs.** `--commit` stores its plan in
`<state>/plans/gif-commit_<time>.json` (mode 600), shows the numbers and
asks `Remove N GIF(s)? [y/N]` (`--yes` skips the question). Then it
names how many GB it reads and logs a progress line every 5 s (since
1.28.3): `[done/all] X of Y GB checked, Z GB freed, R MB/s, about
H:MM:SS left - now: <GIF>`; the GIFs are removed one after the other
while it runs, not at the end. A GIF whose
data has further names (hard links, e.g. made by `flatten` in `_flat`, or a
name with another extension such as `x.webp`) gets each of them replaced by
a hard link to the video with `.mp4` instead of its extension; otherwise
removing the GIF would free nothing. If that `.mp4` name belongs to another
file, the further name becomes `<name>.mp4` (`x.webp.mp4`), then
`<name>~2.mp4` and so on (since 1.28.5; before, the GIF stayed with a line
`kept:`); each such case is logged with the new name, and the plan counts
them before the question. mediatools cannot restore removed
GIFs - only a backup can (`mediatools sync` never deletes on the target,
so the GIFs stay there until they are removed by hand).

**What is not done, and why (since 1.28.5).** Before the question the plan
lists every GIF of the job that accept will **not** remove, counted by
reason; after the run a block `RESULT` gives the accepted GIFs and the
freed space, and a block `NOT DONE` the GIFs that stayed, again by reason.
The report `<state>/reports/accept-not-done_<time>.txt` (mode 600) names
each of them, one line `reason<TAB>GIF`.

| Reason | Meaning | What to do |
|---|---|---|
| `rejected` | rejected in the review | nothing - it stays a GIF |
| `rejected under another name of the same data - finish it with Reject` | a reject did not reach every name | *Reject* it again |
| `left alone by design: folder of a downloader with a medias table` | see "Origin of a folder" | nothing |
| `not converted (taken)` | an `x.mp4` exists that is not this GIF's video: other playing time or pictures, or not smaller (checked since 1.30.0, rules of 1.32.0; the report and the database name the failed check) | look at the two files; if the `x.mp4` can go, delete it - the next run converts the GIF |
| `not converted (still)` | a single image (since 1.31.0) | nothing - it stays a GIF |
| `not converted (transparent)`, `(small)`, `(larger)`, `(failed)` | the conversion did not make a video | see the status in `--convert` |
| `not a GIF of this job (gone, or smaller than the job's --min-size)` | a GIF named with `--accept-gif` is not in the job's set | check the path |
| `GIF gone`, `video missing`, `a name of the GIF or its .mp4 name is gone` | a file was removed after the conversion | *Reject* keeps the GIF; a later `shrink --media gif` does not convert a GIF with a `converted` row again by itself |
| `GIF changed since conversion (size)` / `(content)` | the GIF is not the file that was converted | as above |
| `a name of the GIF is no longer the same file`, `an .mp4 name is no longer the converted video` | a name was replaced by another file | look at the folder |
| `error: ...` | the file system refused (e.g. no permission) | fix the cause, accept again |

**Review (since 1.28.0; by job since 1.28.1).** The GUI window *Jobs >
Review GIF results...* starts from the shrink jobs. The list on the left
holds every remembered job (the same as in the job dialog), the most
recently active first, with the number of GIFs waiting for accept (status
`converted`). Video jobs, jobs without waiting GIFs and jobs whose folder
is gone are grey; the newest job with waiting GIFs is chosen at first.
Below the lists a text says what the chosen job does - its command line
and its effect - and what it did so far: its GIF names by status
(converted and waiting, accepted, rejected, not converted because of an
`x.mp4` that is not the GIF's video,
single image, transparent, too small, not smaller, failed) and the GIFs
left alone in
downloader folders. A grey job can be chosen to read this text (since
1.28.5; before, it could not be chosen and its state was not shown); a
video job says that its results are final at once and that there is
nothing to accept or reject. The right side shows the waiting GIFs of the chosen job -
the GIFs of its set: below its root folder and at least its `--min-size` -
grouped by folder, with the sizes of GIF and video and what accept does
there (`delete` or `link`); the job folder itself is shown by its name with
`(job folder)`. A click on a column heading sorts the folders. The results
of a job are found in the folder databases by that set: each GIF has one
row there, whichever run converted it, so jobs whose sets overlap (a folder
and a subfolder of it) show the same GIF in both. The button *Review N
GIFs...* next to *New job...* appears while GIFs wait in any job. The jobs
are read in the background; nothing is changed by reading them. A folder
database that cannot be read is skipped: the summary line names how many,
and the report `<state>/reports/review-unreadable_<time>.txt` (mode 600)
lists their folders (since 1.28.2). Every column keeps the width it is
dragged to; a wide content scrolls sideways.

| Button | What it does |
|---|---|
| *Play GIF*, *Play video*, *Play both* | open the selected GIFs or their videos with the programs of `[review]` (`gif_viewer`, default `xdg-open`; `video_player`, default `vlc`; *Maintenance > Settings... > Review* lists the programs that declare `image/gif` or `video/mp4`) |
| *Open folder* | the folder of the selection in the file manager |
| *Accept selected* | `--accept-gif GIF ...` for the selected GIFs and every GIF of a selected folder row (since 1.28.5) |
| *Accept folder* | `--accept-gif GIF ...` for the GIFs of the folder row of the selection - that folder only, its subfolders are rows of their own (since 1.28.5; before, `--accept` with the folder as PATH, subfolders included) |
| *Accept job...* | `--accept` for every GIF of the job |
| *Reject selected* | `--reject GIF ...` for the selected GIFs and every GIF of a selected folder row (before 1.28.5: *Reject*, file rows only) |
| *Reject folder* | `--reject GIF ...` for the GIFs of the folder row of the selection (since 1.28.5) |
| *Reject job...* | `--reject-all` for every GIF of the job (since 1.28.5) |

Every button runs `mediatools shrink <job folder> --media gif` with the
job's `--min-size` and the option named; the job folder as PATH makes sure
that every name of a GIF's data inside the job is found.

![The review window: the shrink jobs on the left (a video job and a job without waiting GIFs grey), the waiting GIFs of the chosen job per folder on the right, below them what the chosen job does and did; Play GIF, Play video, Play both, Open folder, Reload; Accept selected, Accept folder, Accept job...; Reject selected, Reject folder, Reject job...; output pane of the commands](img/gui_review.png){width=100%}

The commands run in the output pane of the window: they show their plan -
including every GIF that will not be removed and why - and ask before
anything is deleted, refuse while a shrink job runs, and the jobs are read
again afterwards. The result block `NOT DONE` and its report file name
every GIF that stayed (see "What is not done, and why"). Not every image
viewer plays animated GIFs; choose one that does.

**Reject.** `--reject` keeps the GIF and deletes its video - for every name
of the data (hard links) below the given folder; the review passes the job
folder (since 1.28.4; before, it searched only below `[collection] root`,
and names outside it stayed `converted`). A GIF outside the searched
folder stops the command (exit code 2, nothing changed). If a name of the
data is already `rejected` while another is still `converted`, the review
lists it as "rejected - finish with Reject" without counting it, and a
repeated reject finishes it. The rows become
`rejected` with the reason `rejected in the review`; `--accept` leaves such
a GIF alone, and a later `shrink --media gif` does not convert it again
while it is unchanged (a GIF of another size is a new GIF). A `.mp4` that
is not the recorded video (another size, not a regular file) is not
deleted; the GIF then stays `converted` and the command ends with exit
code 1. A path that is not a waiting GIF is reported, exit code 1.

**Accept below a folder.** `--accept` (and `gif --commit`) with a folder
inside the collection removes only the GIFs below that folder, but looks
for further names of their data (hard links, e.g. in `_flat`) in the whole
collection, so those get their `.mp4` name as well (since 1.28.0; before,
such a name outside the folder stayed a GIF and the space was not freed).

**Downloaded again.** If a downloader fetches a removed GIF again, the next
run finds a file with the recorded SHA-256 next to its video. It is not
encoded a second time: the row goes back to `converted` with the reason
`downloaded again after commit`, the run reports the number, and the next
`--commit` removes the file again. A different file with the same name is
treated as a new GIF.

**Stopping and resuming.** `--convert` follows the same rules as `shrink`:
the first Ctrl+C stops after the GIFs in work (no new one starts), the
second Ctrl+C - or SIGTERM, SIGHUP - aborts them at once. An aborted GIF
leaves nothing behind (its temporary file is removed) and is not recorded,
so the next `--convert` converts it. ffmpeg runs in a session of its own and
does not see the terminal's Ctrl+C. A run stopped this way ends with exit
code 130 and names how many GIFs are left. The next run starts with
`resuming: N GIF file(s), X GB, converted in earlier runs`. Every finished
GIF is logged with its old and new size; the progress line (every 30 s)
names the GIFs in work.

**Failed GIFs** are skipped by later runs and counted at the start;
`--retry-failed` tries them again. GIFs below 64 x 64 pixels get the status
`small` (SVT-AV1 needs at least 64 pixels in each direction) and are left
alone. The frame check compares the video with the decoded GIF frames.

**Sleep.** `--convert` and `--commit` hold a systemd inhibitor lock
against sleep and idle for their whole run, like `shrink` (see [Sleep and
idle lock](#sleep-and-idle-lock)); wrapping them in `systemd-inhibit` is not
needed. The report without options takes no lock.

Symbolic links are skipped by every mediatools scan, so the links in the
folders of the `campaign` downloader are neither shrunk nor flattened nor counted as duplicates.
`--convert` and `--commit` refuse to run while a shrink job runs (exit code
3): both use the same databases and the CPU. Exit codes: 0 done, 130 stopped by Ctrl+C or a signal, 1 a GIF
failed (convert) or could not be removed (commit), 2 `--convert` and
`--commit` together, 3 shrink job running.

The wording "deleted when accepted" in the report means `--commit` or
`shrink --media gif --accept`.

# sync

## Workflow

![sync sequence](img/sync_flow.png){width=88%}

~~~bash
mediatools sync ~/Pictures/collection
mediatools sync ~/Pictures/collection /media/USER/backup/collection
mediatools sync ~/Pictures/collection --reverse
mediatools sync ~/Pictures/collection --report-only --find-duplicates
~~~

Without a target, mounted file systems below `/media`, `/run/media` and
`/mnt` are listed with type and free space; the choice is stored in
`state/sync_targets.json` and offered next time.

## rsync options

~~~text
rsync -aHu --no-inc-recursive --min-size=1 \
      --exclude=newShrinkedFiles/ --exclude=*.part \
      --exclude=.Trash-*/ --exclude=.mediatools-hl-* SOURCE/ TARGET/
~~~

| Option | Reason |
|---|---|
| `-a` | archive mode: recursion, times, permissions, symlinks |
| `-H` | hard links stay hard links -- `_flat` costs no space on the target |
| `-u` | a newer file on the receiver is never overwritten (protects shrunk files when copying back) |
| `--no-inc-recursive` | complete file list first; recommended by the rsync manual with `-H` |
| `--min-size=1` | empty triage placeholders never replace the full file on the target |
| no `--delete` | files that exist only in the target are kept and reported |

rsync detects hard links only inside the transfer set; therefore the unit
directories and their `_flat` must be in the same run, which is the case
when the master directory is synchronised as a whole.

## Checks before the transfer

1. rsync installed, source is a directory.
2. Source and target do not contain each other.
3. File-system type of the target; exFAT, FAT, NTFS are refused.
4. Practical test: a temporary file is created and hard-linked in the
   target.
5. Dry run with `--itemize-changes`; summary of new files, updates, hard
   links, new directories; confirmation.

## Target-only report

`reports/sync_target_only_<ts>.tsv`:

| Status | Meaning |
|---|---|
| `unique` | only copy anywhere -- keep unless known obsolete |
| `duplicate` | identical content elsewhere on the target (different inode) |
| `hardlinked` | another name of the same inode exists on the target |

`--no-report` skips this report: the copy runs, the target is not searched
for files that exist only there.

Content identity: equal size, then SHA-256 of first and last MiB, then full
SHA-256. With `--find-duplicates` all groups of identical files in different
inodes on the target are listed -- space that hard-link deduplication could
reclaim.

## Both directions

`sync A B` copies A to B; `sync A --reverse` (or `sync B A`) copies back.
Since nothing is deleted, copying back restores files that were removed on
purpose (e.g. by `triage`); the dry-run summary shows how many files would
be created -- decline if that is not intended.

## When to use sync and when snapshot

`sync` keeps one mirror and never deletes -- safe, but deletions in the
source accumulate on the disk. `snapshot` (next chapter) propagates
deletions to the newest snapshot while older snapshots keep the files, so a
mistaken deletion stays recoverable. On a disk that is used for snapshots,
`sync` should no longer write into the snapshot root.

# snapshot

## Principle

[rsnapshot](https://rsnapshot.org/) stores every snapshot as a complete
directory tree. Unchanged files are hard links to the previous snapshot, so
a snapshot costs only the changed files plus directory metadata. mediatools
generates the rsnapshot configuration from the INI file
(`snapshot/rsnapshot.conf` in the data directory) and adds what rsnapshot
does not do by itself: checks, a dry-run probe before every change, a
deletion limit, adoption of an existing copy and a schedule for a disk that
is not always attached.

![snapshot run](img/snapshot_flow.png){height=20cm}

Fixed rsnapshot settings and why:

| Setting | Reason |
|---|---|
| `no_create_root 1` | if the disk is not mounted, rsnapshot stops instead of filling the empty mount point on the system disk |
| `sync_first 1` | `rsnapshot sync` copies into `.sync`; the level commands only rotate |
| `link_dest 1` | unchanged files become hard links to the newest snapshot |
| `-aH --no-inc-recursive` | `_flat` hard links stay hard links within each snapshot |
| `--delete --delete-excluded` | only the newest snapshot follows deletions; older ones keep the files |
| `--relative`, destination `localhost/` | snapshot path is `<level>.<n>/localhost/<absolute source path>` |

## Commands

~~~bash
mediatools snapshot check              # read-only: config, disk, tools, probe
mediatools snapshot base DIR_ON_DISK   # once: existing copy = permanent base, untouched
mediatools snapshot adopt DIR_ON_DISK  # or: existing copy renamed into the first snapshot
mediatools snapshot init               # or: empty start, first run copies all
mediatools snapshot run --dry-run      # probe only, removals listed in reports/
mediatools snapshot run                # probe, confirm, sync, rotate
mediatools snapshot run -y             # no questions; aborts instead of asking
mediatools snapshot status             # snapshots, free space, last rotations
mediatools snapshot list               # the states, one tab-separated line each
mediatools snapshot restore STATE [PATH] [--target DIR] [--update] [--delete] [--dry-run]
mediatools snapshot ask                # for ~/.bashrc: offer a run if the disk is there
mediatools snapshot install-trigger    # systemd user unit, started on mount
~~~

All commands run as normal user. rsnapshot is usually started as root by
cron; with its own configuration file it can run as any user (rsnapshot
manual). A normal user is sufficient as long as all files of the source
belong to that user and the snapshot root on the disk is writable for him.

## Taking over an existing copy (adopt)

If the disk already holds a copy of the source made with `sync`, that copy
becomes the first snapshot without copying any data:

1. **Checks** -- disk mounted, ext4/btrfs/XFS, directory on the same file
   system as the disk, snapshot root empty or missing.
2. **Probe** -- `rsync -aHn --delete --stats` from the source to the given
   directory. If more than 25 % of the source volume would have to be
   transferred, the directory is not a copy of the source (wrong path or
   wrong level); the command stops and shows the top-level entries of both
   so the path can be corrected. The list of files that the first run would
   remove from the newest snapshot is written to `reports/`.
3. **Rename** -- after confirmation the directory is renamed to
   `.sync/localhost/<source path>` (`rename(2)` within one file system: no
   data is moved, no space needed).
4. **Rotate** -- `rsnapshot alpha` turns `.sync` into `alpha.0`.
5. **stand0** -- `cp -al alpha.0 stand0` creates a hard-link copy that is
   never rotated away, so the files that the first runs remove stay
   available permanently. Omit with `--no-stand0`.

`stand0` must be a copy, not a renamed `alpha.0`: the next run links
against `alpha.0`; without it, rsync would copy the whole source again.

## Keeping an existing copy untouched as base (base)

`base` is the alternative to `adopt` when the existing copy must not be
touched at all - for example because it holds the originals of files that
were shrunk since. Nothing on the disk is renamed, moved or copied, and
mediatools never writes into the base:

1. **Checks** -- disk mounted and of a suitable type, the folder on the same
   file system as the disk, not inside the snapshot root, not overlapping
   the source. The snapshot root may lie inside the base: on an encrypted
   folder (fscrypt) hard links work only within one folder tree, so both
   live in it.
2. **Probe** -- `rsync -aHn --delete --stats` from the source to the base,
   read-only. It prints how much the first run will write and writes the
   list of files that are only in the base to `reports/`.
3. **Question** -- up to 25 % of difference: `Use it as permanent base?
   [Y/n]`. Above 25 %: a warning (expected when the source was changed on
   purpose, e.g. shrunk files; otherwise a wrong folder) and `Use it as base
   anyway? [y/N]`. With `-y` such a base is refused unless
   `--accept-divergence` is given.
4. **Stored** -- `[snapshot] base = FOLDER` in the INI file; the snapshot
   root is created if missing.

From then on every run gives rsync the base as second `--link-dest`
(through the symbolic link `<root>/.base/localhost/<source path>`): a file
unchanged since the base becomes a hard link to it, a changed file is
written new. The first run on a base skips the deletion limit - files that
exist only in the base are not removed anywhere, they stay in the base.
`snapshot status`, `list`, `restore` and the window list the base as state
`base`, after all snapshots.

~~~bash
mediatools config --set snapshot.source=~ --set snapshot.disk=/media/USER/BACKUP --set snapshot.root=home/rsnapshot
mediatools snapshot base /media/USER/BACKUP/home
mediatools snapshot run
~~~

## Restoring files (restore)

`restore STATE [PATH]` copies a state - `base`, `alpha.0`, `stand0`, ... (see
`snapshot list`) - or one file or folder of it back with `rsync -aH`; hard
links stay hard links, the disk is only read. `PATH` is relative to the
source; without it the whole source is restored.

| Option | Effect |
|---|---|
| `--target DIR` | the files go below `DIR` instead of the source (same relative paths) |
| `--update` | files that are newer in the target are kept |
| `--dry-run` | only lists what would be copied |
| `--delete` | removes in the target what the state does not contain - asked first (`-y` answers yes); for the whole source the exclude patterns protect excluded files such as caches |

~~~bash
mediatools snapshot restore alpha.0 Documents --dry-run
mediatools snapshot restore base Pictures/2025 --target ~/Downloads/restored --update
~~~

## Question at the start of a shell (ask)

~~~bash
echo 'mediatools snapshot ask' >> ~/.bashrc
~~~

`snapshot ask` prints one line and ends when the disk is not attached, no
snapshot root exists yet or a run is in progress (rsnapshot's lock file).
Otherwise it shows the time of the newest snapshot and asks `Start a
snapshot run? [y/N]`; yes runs `snapshot run` without a second question.
Without a terminal (scripts, `ssh host cmd`) or without `[snapshot]`
settings it prints nothing; it writes a log file only when a run starts.

## The snapshot window

![The snapshot window: the states with kind and time, Run snapshot with dry run, Check, Set base..., Open; the restore form; output pane](img/gui_snapshot.png){width=100%}

*Jobs > snapshot...* lists the states read from the disk (newest first, the
base last); it reads them again when the window opens, on *Refresh* and
after every command. *Run snapshot* (with *dry run*: probe only), *Check*
and *Set base...* (a folder chosen on the disk) start the command lines
above in the output pane; their questions appear as dialogs. *Open* (or a
double click) shows the selected state in the file manager. The restore
form builds `snapshot restore` from the selected state: path inside the
source (*Choose...* picks a folder in the state), *dry run* and *keep newer
files* are on by default, *remove what the state lacks* asks before it
removes anything, *to another folder* (default `~/Downloads/restored/<state>`)
restores next to the source instead of over it.

## Runs and levels

`snapshot run` does, in this order: checks; probe against the newest
snapshot; refusal if the data to write exceed 95 % of the free space;
warning and question (with `-y`: abort) if more than `max_deletions` files
would leave the newest snapshot; `rsnapshot sync`; rotation of the due
levels; `rsnapshot alpha`.

| Level | Rotated | Kept (default) |
|---|---|---|
| `alpha` | every run | 7 |
| `beta` | 7 days after its last rotation | 4 |
| `gamma` | 30 days after its last rotation | 12 |
| `delta` | 365 days after its last rotation | 2 |

Because the disk is attached irregularly, the periods are measured from the
last successful rotation (`state/snapshot_levels.json`), not from calendar
dates. A higher level takes the oldest snapshot of the level below, so the
first `beta` appears only once `alpha` has reached its retain count.

## Starting automatically when the disk is mounted

~~~bash
mediatools snapshot install-trigger
systemctl --user daemon-reload
systemctl --user enable mediatools-snapshot.service
~~~

The command first asks the user's systemd instance whether the mount unit
of `[snapshot] disk` is active (the disk must be mounted) and then writes
`~/.config/systemd/user/mediatools-snapshot.service` with
`WantedBy=<mount unit>`. The service runs `mediatools snapshot run -y` with
idle I/O priority. Check afterwards:

~~~bash
systemctl --user status mediatools-snapshot.service
journalctl --user -u mediatools-snapshot.service -n 50
~~~

# gui

## Purpose and layout

`mediatools gui` opens one window: the monitor of the shrink run and its
queue (since 1.25.0; before, a row of tabs with one tab per command). It
adds no function of its own: every action is a command of the command
line, run as a child process, or a request file that the command line uses
as well (stop, reload). Command line and window therefore always behave
the same.

![The main window: New job..., the menus Jobs, Reports, Maintenance; state of the run, progress and space; Stop after current file, Abort now, Reload, Refresh, Open log; the queue in the order of processing with Continue, Stop then next, Add, Change, Remove, Up, Down; log end; output pane - each part resizable](img/gui_shrink.png){width=100%}

| Part | Content |
|---|---|
| main window | state of the running shrink (`status`), progress lines and bar, space of the session and in total, *Stop after current file*, *Abort now*, *Reload*, *Open log*; the queue in the order of processing (running job first) with *Continue*, *Stop, then next*, *Add*, *Change*, *Remove*, *Up*, *Down*; log end; output pane - every part resizable. A run started in a terminal is shown as well |
| *New job...*, menu *Jobs* > *Shrink videos...* (Ctrl+N), *Shrink GIFs...* | the job dialog: all jobs so far and the shrink form, `--media` set to videos or GIFs; *Add*/*Change* of the queue open it as well |
| menu *Jobs* | *Review GIF results...* (by job; see [gif](#gif); also the button *Review N GIFs...* next to *New job...* while GIFs wait, since 1.28.0); triage, broken, flatten, sync, duplicates, gif - each a form in a window of its own; snapshot - a window with the states on the disk, runs and restore (since 1.29.0, see [snapshot](#snapshot)) |
| menu *Reports* | progress, estimate (forms), savings (freed space per session or per day, newest first, and the total) |
| menu *Maintenance* | *Settings...* (Ctrl+,; see below), *Check databases...* (db-check), *Rename databases...* (rename-db), *Log and report files...* (`logs/`, `reports/`, `plans/`, `state/`, newest first; viewer; undo plan for flatten), *Update...*, *Add to application menu*, *Remove from application menu* (both in the menu *mediatools* before 1.27.0) |

A form window has every option, the command line, *Run*, *Preview* and an
output pane. The options scroll (scroll bar or mouse wheel, since 1.32.1;
before, options below the window's edge could not be reached); the command
line and the buttons stay visible below them. *Close* (or the close button
of the window) only hides it: a
command running in it goes on, and the window shows its output again when
it is opened from the menu once more. A command added to the command line
later appears in *Jobs* without a change of the GUI.

**Settings** (since 1.27.0; before: the windows config, where and an
editor started from the terminal for the privacy lists). The list on the
left names the sections, the right side shows a field per key of
`mediatools.ini`:

| Section | Keys |
|---|---|
| Collection | `[collection] root`, `[sync] source` |
| Shrink: videos | `[shrink] jobs`, `preset`; `db_name` is only shown: *Rename databases...* changes it together with the existing databases |
| Shrink: GIFs | `[shrink] gif_jobs` |
| Broken and backup | `[broken] backup`, `backup_of`, `downloader_db`, `volume` |
| Flatten | `[flatten] abbreviations` |
| Snapshot | `[snapshot] source`, `disk`, `root`, `retain_alpha` ... `retain_delta`, `exclude`, `max_deletions` |
| Appearance | `[gui] scale`, `theme`, `desktop_entry` |
| Review | `[review] gif_viewer`, `video_player` (since 1.28.0): a field to type a command or choose `xdg-open` or a program whose menu entry declares `image/gif` or `video/mp4`; the names of those programs are listed below the field |
| Update | `[update] yes` |
| Privacy | paths and number of entries of the deny and allow list; *Edit deny list*, *Edit allow list* open them with the desktop's text editor (`xdg-open`; a missing list is created with mode 600) |
| Folders | what `mediatools where` prints; *Open configuration folder*, *Open logs folder*, *Move old data* (= `where --migrate`, after a question) |

Every value is checked the way the command that reads it checks it (a
whole number of at least 1, one of the presets, `Name=Abbreviation` ...);
a value that is not allowed is marked next to its field and *Save* writes
nothing. A folder that does not exist is only noted. *Save* writes only
the changed keys, line by line, so the comments of the file stay; text
size and colour scheme take effect at once, every other value when a
command starts (a running shrink at its next start or reload). *Cancel*
drops the entries; *Edit file...* opens the file as text (comments, keys
added later). If the file cannot be read, the dialog says so and only
*Edit file...* helps. The dialog reads the file again each time it opens.

![The Settings dialog, section Shrink: videos: a refused value is marked next to its field; the database name is changed only through Rename databases...](img/gui_settings.png){width=100%}

![The job dialog (Add, Change): every shrink job so far above, the shrink form with folder chooser and all options below (they scroll); here changing waiting job 2](img/gui_jobs.png){width=100%}

**Close of the job dialog** (since 1.32.1). The form keeps what it holds
while the dialog is hidden, but only *Run*, *Add to queue* and *Save
changes* use it. If the form holds changes none of them has used yet,
*Close* asks: *Yes* adds the job to the queue (when a waiting job is being
changed: saves it), *No* drops the changes, *Cancel* keeps the window
open. If the job cannot be queued (e.g. no folder), the window stays open
and the status line says why. Without changes *Close* hides the window at
once.

**Division of the main window.** When the window opens, and after a change
of the text size, status, queue and output pane get the height they need -
all buttons visible - and the log the rest. The status part grows with it
when a run starts. Every sash can be moved with the mouse. The window opens
at nine tenths of the screen (at least 1280 x 900, at most 1600 x 1200).

**Log area.** Long lines are not wrapped: the area scrolls in both
directions. While it shows the end it follows new lines; scrolled up, it
stays at the line at its upper edge, and the horizontal position stays as
well. Scrolling back to the end makes it follow again.

**Copying text.** Every text of the window can be copied (since 1.16.0):
a right click on a status line, a list (queue, jobs, files) or a text area
(log, output, results) opens a menu with *Copy* and *Copy all*. In a text
area *Copy* takes the marked text (mark with the mouse, also where the area
is read-only; Ctrl+C works as well); in a list it takes the selected rows,
one line per row with the columns separated by tabs (Ctrl+C as well); on a
status line both take its text. Nothing marked: *Copy* takes everything.
The text goes to the clipboard of the desktop.

`status`, `stop` and `reload` are buttons of the main window; `attach` is
replaced by the main window itself; `config --init/--path/--set` are
covered by the editor.

![A form window (Jobs > sync...): one field per option, the command line, Run and Preview; Close hides it](img/gui_sync.png){width=100%}

## How a command runs

1. The form is built from the argument parser of `mediatools`
   (`CommandCatalog`): a check box per on/off option, a list for fixed
   values, an entry for text and numbers with a browse button for files and
   folders, a text box for options that may be repeated (`--set`).
2. The command line of the current values is shown; *Copy command* copies
   it, e.g. to run it later in a terminal.
3. *Run* checks required fields and numbers. If the command may change
   files (all except `progress`, `status` and the previews `--dry-run`,
   `--list`, `--report-only`), a dialog shows the command line and asks.
4. The command starts as `python -m mediatools ...` with the interpreter of
   the GUI, i.e. the same release, in its own process group
   (`JobRunner`). Its output appears live, including questions without a
   line end (`Continue? [y/N]:`); the *Answer* line sends the reply.
5. *Cancel* sends SIGINT (like Ctrl+C: the command finishes its current
   step cleanly); a second click sends SIGTERM.
6. The exit code is shown at the end; the values are kept in
   `state/gui.json` for the next start.

`--yes` is an ordinary check box. Without it, the questions of a command
appear in the output pane and wait for an answer - the GUI never answers
them by itself.

A shrink started from the GUI moves into the background like on the
command line (unless `--foreground` is ticked); closing the window does not
stop it. Commands still running in a form window are interrupted when the
main window is closed, after a question.

## Appearance and updates

Menu *View*: *Larger text* (Ctrl++), *Smaller text* (Ctrl+-), *Normal
size* (Ctrl+0) and the scheme: *Scheme of the desktop*, *Light scheme*,
*Dark scheme*. The change applies at once and is saved in `[gui] scale`
(0.8 to 2.5; 1.0 = 10 pt; default and *Normal size* 1.1 = 11 pt) and `[gui] theme` (`auto`, `light`, `dark`) of
`mediatools.ini`.

`auto` (default since 1.6.1) follows the desktop: every 3 s the window
reads the preferred scheme and accent colour from the XDG settings portal
(namespace `org.freedesktop.appearance`, keys `color-scheme` and
`accent-color`) with `gdbus`. Without a portal or preference it is dark.
To see what the desktop reports (normal user; the portal lives on the
user's session bus):

~~~bash
gdbus call --session --dest org.freedesktop.portal.Desktop \
  --object-path /org/freedesktop/portal/desktop \
  --method org.freedesktop.portal.Settings.ReadOne org.freedesktop.appearance color-scheme
~~~

`(<uint32 1>,)` means dark, `2` light, `0` no preference. The style is built on Tk's `clam`
theme: flat surfaces, one accent colour for the selected tab, progress
bars and the *Run* and *Continue* buttons; no extra package is needed.

The window title is just "mediatools"; the running version stands in a
line on the right below the monitor (and in *Help > About*). Launcher, dock and
window search show the title of an open window next to the menu entry
"mediatools", so a version there would look like a second application.

Every minute the window asks the installed release for its version (in
the background). After `mediatools update` a bar above the monitor says which
release is installed and offers *Restart now*: the window closes (asking
first if commands of its form windows still run) and opens again with the new
release. A shrink in the background is not affected.

## Requirements

| Requirement | Why | Remedy shown by `mediatools gui` |
|---|---|---|
| graphical session (`DISPLAY` or `WAYLAND_DISPLAY`) | a window needs a display | start it in a terminal of the desktop, not over SSH |
| Tk for Python | Debian/Ubuntu ship `tkinter` separately | `sudo apt install python3-tk` |

`sudo` is needed for the package only (apt writes to `/usr`); the GUI runs
as normal user.

## Application menu

~~~bash
mediatools gui --install-desktop
mediatools gui --remove-desktop
~~~

The entry is `~/.local/share/applications/mediatools.desktop`, the place
where desktops following the freedesktop.org Desktop Entry Specification
look for user applications; it starts `~/.local/bin/mediatools gui`. The icon
is copied to `~/.local/share/icons/hicolor/scalable/apps/mediatools.svg`
and `.../256x256/apps/mediatools.png` (Icon Theme Specification).
`StartupWMClass=Mediatools` is the window class of the GUI, so the dock or
panel groups the open window with the entry. The same can be done in the
GUI: menu *Maintenance > Add to application menu* (in the menu
*mediatools* before 1.27.0). Both commands run as
normal user and touch only these three files. A desktop may need a new
login, or a moment, before it shows a new entry.

Since 1.6.0 the wish is remembered (`[gui] desktop_entry = yes`; the
remove command sets `no`). The GUI start and `mediatools update` then put
back the entry and its icons when they are missing or outdated, e.g.
after a clean-up of `~/.local/share/applications` or a restore of the
home folder without it. An entry that exists is kept current also without
that setting: an outdated one would start a program that may be gone (a
menu entry that does nothing); a missing entry is only created when
wanted. `mediatools where` shows the state:

~~~text
application menu entry: ~/.local/share/applications/mediatools.desktop: ok
~~~

# Testing

~~~bash
cd ~/Projects/mediatools && \
    tools/check.sh
~~~

`tools/check.sh` runs the tests on a virtual display (Xvfb); a plain
`python3 -m pytest` drops the real display, so the GUI tests fail there
instead of opening windows on the desktop.

| File | Covers |
|---|---|
| `test_core.py` | media types, data directory, walker skip rules, prompt |
| `test_shrink.py` | database lookup, schema migration, full shrink cycle (HEVC skip, broken file, in-place inode, `_flat` skipped, DB precedence), keep-copies, duration validation, read-only progress |
| `test_triage.py` | kept list, player options, closed/open/early-exit classification with a stand-in player, `_flat` link resolution, removal of original plus link, no removal without confirmation |
| `test_flatten.py` | naming levels and byte limit, idempotency, relink, prune, undo, originals untouched |
| `test_sync.py` | hard-link test, rsync command without delete, itemize parsing, hard links preserved on the target, nothing deleted, duplicate classification, `-u` protection |
| `test_cli.py` | end-to-end runs of flatten, progress, sync and reverse sync |
| `test_config.py` | defaults, values and error messages of the INI file, commands without path, database renaming with conflicts |
| `test_snapshot.py` | settings validation, probe parsing, level schedule, generated rsnapshot.conf, systemd unit, refusal of a wrong directory, adoption without copying, deletion limit, removed files kept in `stand0`, hard links shared between snapshots, rotation of `beta` |
| `test_shrink_run.py` | run loop: two-stage Ctrl+C, SIGHUP, journal order, leftovers, forecast, HEVC set-aside, codec cache, cache checkpoints |
| `test_runcontrol.py` | PID and stop files, `mediatools stop` during a run and without a run |
| `test_results_inhibit.py` | result table layout and wrapping, report file of a run, sleep lock held/refused/missing |
| `test_apply_release.py` | `mediatools update` / `apply-release.sh`: newer release installed first, patch archives with `patch.info` (newest copy, copies by content and branch, applied before, released, old copy, refused old format), hash guards, a patch that does not apply, chain of merge-only archives up to a release, release through `tools/release.sh`, a left-over branch of the same archive (deleted) or with other changes (stop), `[update] yes` |
| `test_release_tools.py` | copy of the dev-conventions bundle v21 (skipped while `tools/bundle.sha256` matches): `tools/release.sh` (GitHub variant, fake `gh`) and `tools/same-code.sh`: feature, merge-only, release with one check run and direct push, fallback when pushes are refused, parallel work, hotfix, conflicts, red checks, failed tag check, refusals |
| `test_release_1140.py` | `install.sh` move to the XDG layout (old link, old venv in use, unit rewrite), cache folder, privacy refusal, menu entry, venv activation of `check.sh`, *Stop, then next* |
| `test_copy_menu.py` | right-click menu and Ctrl+C: marked text or everything of a text area, selected or all rows of a list, text of a label |
| `test_review.py` | `tools/review.sh` (bundle): two refs as real copies with named sides, fake Beyond Compare |
| `test_examples.py` | samples in `examples/` equal the built-in template and hold terms; icons, entry and unit templates are package files; social preview 1280x640 |
| `test_recent_speed.py` | ETA speed from the ledger: pauses do not count, parallel encodes once, three-hour window, too few files: no speed |
| `test_menu_entry_current.py` | `install.sh` points the menu entry to the new link and keeps the old link while entry or unit name it; the GUI start keeps an existing entry current |
| `test_check_cache.py` | `check.sh` checks a tree in full once; `CHECK_FULL=1`, CI or a change run in full; no cache without `.git` |
| `test_queue_pause.py` | stopped, aborted, failed or crashed queue job back as paused entry; *Stop, then next* order; `stop --now` (SIGTERM) |
| `test_release_1213.py` | workflow triggers and Python matrix |
| `test_release_1310.py` | single-image check (one frame, equal frames, motion, unreadable file); an existing `x.mp4` of a single image is neither adopted nor touched; a run leaves single images as GIFs and does not try them again; `--reject-still` takes back the conversions of single images and every name of their data, leaves moving GIFs, reports progress; option conflicts; not in the job form |
| `test_docs_current.py` | the documentation belongs to the code: API reference and class diagrams equal the generator's output, every module, class, command and option is named, every PNG and PDF was built from the committed sources, no release number in a title; the checks themselves on an invented repository |
| `test_release_1321.py` | the form scrolls by wheel only while it is taller than the view, a list box keeps the wheel; *Close* of the job dialog hides at once without changes, asks with changes: queue, save the waiting job, drop, stay open, stay open when the job cannot be queued |
| `test_release_1320.py` | fixed-rate copy matches (time, SSIM), other animation and broken files do not; old frame-count rows checked again and adopted; an `x.mp4` of another size stays and the GIF gets `x~2.mp4` (reject deletes only that, accept keeps it); a broken `x.mp4` replaced under every name; `gif --convert` the same |
| `test_release_1300.py` | an existing `x.mp4` checked: every reason (decoding, size, playing time, pictures, padded size, not smaller, refusal, abort; rules of 1.32.0); candidates (one regular file for all names, not a link, not the GIF itself); old `taken` rows planned once, checked ones only when changed or the video is gone; `gif --convert` and `shrink --media gif` adopt, link further names, record the reason, never touch a foreign video; accept removes an adopted GIF |
| `test_release_1285.py` | accept: free `.mp4` name for a further name (`x.webp.mp4`, `~2`), every reason a GIF stays, error reason, plan and result blocks with the report, `--accept-gif` (only the named GIFs, explained misses, outside the tree refused); `--reject-all`; job description and counts by status; review buttons for selection, folder row and job; argument length limit; new options not in the job form |
| `test_release_1284.py` | review decides like accept (a rejected name of the same data), reject with the job folder finds names outside `[collection] root`, a partial reject finished, a GIF outside the tree refused; a further name with a taken `.mp4` name (since 1.28.5: replaced as `<name>.mp4`) |
| `test_release_1283.py` | progress line of the accept step (interval, figures, time left, GIF in work) and the heartbeat of the search for further names |
| `test_release_1282.py` | read-only databases in folders with `%`, `#`, `?` in the path (rows read, downloader recognised, no file created at a cut-off path), an unreadable database reported, columns without stretch |
| `test_release_1281.py` | review by job: every job listed, results of its own set (root, `--min-size`), video jobs and missing folders grey, choosing, sorting, the job folder by name, accept with the job's filter, the count of the button |
| `test_release_1280.py` | review: list per folder (hard links once, stale rows and `medias` folders left out), reject of every name, a foreign video left alone, accept below a folder with a further name in `_flat`, `--reject` not in the shrink form, programs from `.desktop` entries, opener commands, review window and its button |
| `test_release_1270.py` | Settings dialog: every template key has one field, checks per kind, only changed keys written with comments kept, unreadable file, flags, privacy lists via `xdg-open`, folders and move of old data; menu *Maintenance* |
| `test_release_1215.py` | `mediatools status`: advice per version pair, last version line counts, pending reload/stop, missing log, source checkout, exit codes |
| `test_background.py` | background mode (fork, new session, console file), status file, `mediatools attach` and its Ctrl+C |

The CI workflow (`.github/workflows/tests.yml`) runs all quality
gates (`tools/check.sh`: privacy, shell, format, lint, types, security, tests) on Python
3.12 and 3.14 for pull requests into `main` and `develop` (one run per
release: `tools/release.sh` pushes exactly the checked commit); a release
tag only gets the tag check (`release-check`). Which run checks what is shown in
`docs/developer.md`, section "CI runs"; the background is in
`docs/ci-guide.md`.
Architecture, UML diagrams and the API reference are in
`docs/developer.md`.

# Troubleshooting

| Symptom | Cause | Action |
|---|---|---|
| `required tool(s) not found` | ffmpeg, rsync, gio or player missing | install the package named in the message |
| shrink: `FAILED … ffmpeg exit code` | input damaged or unsupported | `ffprobe -v error FILE` |
| shrink: `FAILED … no progress for 10 min` or `… duplicated D of F frames` | ffmpeg hangs, or a frame-rate fault of the source | kept ffmpeg log in `logs/ffmpeg/`; `ffprobe -v error -select_streams v:0 -show_entries stream=r_frame_rate,avg_frame_rate,time_base FILE` |
| shrink: `BROKEN`, `video data cannot be decoded` | sample data still encrypted (encryption boxes stripped) or scrambled; container and duration look normal | `ffmpeg -v error -t 10 -i FILE -f null -` shows the decoder errors; the file cannot be repaired without the original data |
| sync refuses target: `cannot store hard links` | target is exFAT/FAT/NTFS | use ext4, btrfs or XFS |
| sync: `not writable` | target directory owned by root | see the command below |
| flatten: `other file system, skipped` | file on a different mount | hard links cannot cross file systems |
| triage: every clip `player error` | player exits immediately | start the player manually with one file |
| `no path given and [collection] root is not set` | no configuration | `mediatools config --init`, set the value |
| snapshot: `not a mount point` | disk not attached or wrong `disk` value | `lsblk -f` shows mount points |
| snapshot adopt: `does not look like a copy` | wrong directory or level | compare the two top-level listings in the message |
| snapshot run: `aborted because of the deletion limit` | many removals (or wrong `source`) | read the list in `reports/`, then run without `-y` |

~~~bash
sudo install -d -o "$USER" -g "$USER" "/media/$USER/DISK/collection"
~~~

`install -d -o USER -g GROUP DIR` creates the directory with the given
owner; it needs `sudo` because the mount point of a disk formatted as ext4
belongs to root. Afterwards everything runs as normal user.

# Glossary

**SHA-256** -- cryptographic hash function; two files with the same
SHA-256 digest have, for all practical purposes, the same content.
[FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final)

**CRF** -- constant rate factor; quality-based rate control of x264/x265.
[FFmpeg H.265 guide](https://trac.ffmpeg.org/wiki/Encode/H.265)

**eCryptfs** -- stacked encrypting file system; with encrypted names the
limit is 143 bytes.
[Kernel commit "eCryptfs: Improve statfs reporting"](https://git.osmocom.org/dect/linux-2.6/commit/4a26620df451ad46151ad21d711ed43e963c004e)

**ffprobe** -- FFmpeg tool that reports stream data.
[ffprobe documentation](https://www.ffmpeg.org/ffprobe.html)

**blackdetect** -- ffmpeg filter that reports intervals with an (almost)
black picture. [blackdetect source](https://ffmpeg.org/doxygen/trunk/vf__blackdetect_8c_source.html)

**discardcorrupt / err_detect** -- ffmpeg input options: drop corrupted
packets, set how strictly errors are detected.
[ffmpeg-formats(1)](https://mankier.com/1/ffmpeg-formats)

**freezedetect** -- ffmpeg filter that reports intervals in which the
picture does not change (e.g. grey frames).
[ffmpeg-filters: freezedetect](https://ayosec.github.io/ffmpeg-filters-docs/4.3/Filters/Video/freezedetect.html)

**Hard link** -- additional directory entry for the same inode; data exist
once. [link(1)](https://www.man7.org/linux/man-pages/man1/link.1.html)

**HEVC / H.265** -- video coding standard, about half the bit rate of H.264
at comparable quality.
[ITU-T H.265](https://www.itu.int/rec/T-REC-H.265-202601-I)

**Inode** -- file-system object holding data and metadata; names point to it.

**Itemize changes** -- rsync output describing each change with a code such
as `>f+++++++++` or `hf`. [rsync manual](https://download.samba.org/pub/rsync/rsync.1)

**libx265** -- open-source HEVC encoder used by ffmpeg.
[x265 CLI documentation](https://x265.readthedocs.io/en/stable/cli.html)

**mtime** -- last-modification time of a file.

**rsync -H** -- preserve hard links within the transfer set.
[rsync manual: --hard-links](https://download.samba.org/pub/rsync/rsync.1)

**statvfs / f_namemax** -- system call reporting file-system limits,
including the maximum name length.

**Trash (FreeDesktop)** -- recoverable deletion area used by `gio trash`.
[Trash specification 1.0](https://specifications.freedesktop.org/trash-spec/trashspec-1.0.html)

**INI file** -- text file of `[section]` headers and `key = value` lines,
`#` starts a comment; `mediatools.ini` is read with Python's `configparser`.
[configparser: supported INI file structure](https://docs.python.org/3/library/configparser.html)

**SQLite URI filename** -- `file:` address of a database with options such
as `?mode=ro` (read only); in its path `?`, `#` and `%` must be written
as `%3f`, `%23` and `%25`, otherwise SQLite reads another path.
[SQLite: URI filenames](https://www.sqlite.org/uri.html)

**xdg-open** -- opens a file or folder with the application the desktop
has chosen for its type (text editor, file manager).
[xdg-open manual](https://portland.freedesktop.org/doc/xdg-open.html)

**UPSERT** -- `INSERT … ON CONFLICT … DO UPDATE` in SQLite; needs a unique
key. [SQLite UPSERT](https://sqlite.org/lang_upsert.html)

**PEP 668** -- marks the system Python of a distribution as "externally
managed", so `pip install --user` is refused there.
[PEP 668](https://peps.python.org/pep-0668/)

**pipx** -- installs Python command-line applications, each into a virtual
environment of its own, as a normal user. [pipx](https://pipx.pypa.io/stable/)

**Manifest** -- `_broken/manifest.jsonl`, the record of every video set
aside by `broken` with all its names; JSON Lines format.
[JSON Lines](https://jsonlines.org/)

**Placeholder** -- empty file (0 bytes) left by `triage` under the name of
a discarded clip, so a download tool that skips existing names does not
fetch it again.

**Release tag** -- annotated git tag `vX.Y.Z` on `main` that marks a
released state; the installer installs only such tags.
[git-tag(1)](https://git-scm.com/docs/git-tag)

**rsnapshot** -- snapshot tool based on rsync and hard links.
[rsnapshot](https://rsnapshot.org/)

**Snapshot level** -- rsnapshot retention class (`alpha`, `beta`, …); each
level keeps a fixed number of snapshots.

**Source checkout** -- code run directly from a clone (launcher or
`pip install -e`) instead of an installed release; `--version` names it.

**systemd user unit** -- service managed by the user's own systemd
instance, without root.

**Virtual environment (venv)** -- self-contained Python installation
directory with its own packages, created by `python3 -m venv`.
[venv documentation](https://docs.python.org/3/library/venv.html)

**Unit** -- direct sub-directory of the master directory (e.g. one project).

# Sources

Link check of 2026-11-03. "verified" = page content retrieved on that date.

| Source | Status |
|---|---|
| [rsync manual source, `--hard-links` and incremental recursion text](https://mattmccutchen.net/rsync/rsync.git/blobdiff/643b018cfbe464525d57842394f60e5234e65ff6..f96bac8468f483d99cd150d22f235e2e8dc5ed92:/rsync.yo) | verified |
| [rsync manual (samba.org)](https://download.samba.org/pub/rsync/rsync.1) | official reference, not retrieved in this session |
| [eCryptfs statfs patch, `ENC_NAME_MAX_BLOCKLEN_8_OR_16 143`](https://git.osmocom.org/dect/linux-2.6/commit/4a26620df451ad46151ad21d711ed43e963c004e) | verified |
| [SQLite UPSERT](https://sqlite.org/lang_upsert.html) | verified |
| [FFmpeg H.265 guide](https://trac.ffmpeg.org/wiki/Encode/H.265) | verified via search index (site uses bot protection) |
| [ffprobe documentation](https://www.ffmpeg.org/ffprobe.html) | verified |
| [x265 CLI documentation](https://x265.readthedocs.io/en/stable/cli.html) | verified |
| [ITU-T H.265 (01/26)](https://www.itu.int/rec/T-REC-H.265-202601-I) | verified |
| [FreeDesktop Trash specification 1.0](https://specifications.freedesktop.org/trash-spec/trashspec-1.0.html) | verified |
| [VLC command-line help](https://wiki.videolan.org/VLC_command-line_help) | verified |
| [link(1), man7.org](https://www.man7.org/linux/man-pages/man1/link.1.html) | verified |
| `gio help trash` (libglib2.0-bin 2.80, Ubuntu 24.04) | checked locally |
| rsync 3.2.7 behaviour (`-H`, `-u`, itemize codes) | checked by automated tests |
| [rsnapshot manual page (mankier.com)](https://www.mankier.com/1/rsnapshot) | found via search; `sync_first`, `link_dest`, retain levels |
| [rsnapshot](https://rsnapshot.org/) | project home page, not retrieved in this session |
| [rsnapshot(1), FreeBSD manual pages](https://man.freebsd.org/cgi/man.cgi?manpath=FreeBSD+Ports+15.1.quarterly&query=rsnapshot&sektion=1) | found via search; running as a normal user with an own configuration file |
| [pipx documentation](https://pipx.pypa.io/stable/) | found via search; `pipx install git+URL` and `pipx reinstall` checked locally with pipx 1.4.3 |
| [PEP 668](https://peps.python.org/pep-0668/) | found via search |
| [git-tag(1)](https://git-scm.com/docs/git-tag), [venv documentation](https://docs.python.org/3/library/venv.html) | standard references, not retrieved in this session; `install.sh` behaviour checked by automated tests and an end-to-end installation from a local repository |
| rsnapshot 1.4.5 behaviour (adopt, rotation, link sharing) | checked end to end on ext4 and by automated tests |
| [ffmpeg-filters: freezedetect (mirror of the 4.3 documentation)](https://ayosec.github.io/ffmpeg-filters-docs/4.3/Filters/Video/freezedetect.html) | found via search 2026-11-17; a freeze lasting to the end is reported with its start only (checked locally with ffmpeg 6.1.1) |
| [blackdetect source, `black_start/black_end/black_duration`](https://ffmpeg.org/doxygen/trunk/vf__blackdetect_8c_source.html) | found via search 2026-11-17 |
| [ffplay-all(1), Ubuntu 24.04: log flag `level`](https://manpages.ubuntu.com/manpages/noble/man1/ffplay-all.1.html) | found via search 2026-11-17 |
| [ffmpeg-formats(1): `fflags discardcorrupt`, `err_detect`](https://mankier.com/1/ffmpeg-formats) | found via search 2026-11-17; repair of a cut-off file checked locally with ffmpeg 6.1.1 |
| [JSON Lines](https://jsonlines.org/) | standard reference, not retrieved in this session |
| [Python configparser](https://docs.python.org/3/library/configparser.html) | retrieved 2026-11-30: section "Supported INI File Structure" |
| [xdg-open manual](https://portland.freedesktop.org/doc/xdg-open.html) | retrieved 2026-11-30 |
| [SQLite: URI filenames](https://www.sqlite.org/uri.html) | retrieved 2026-11-30: escaping of `?`, `#` and `%HH` in the path |
