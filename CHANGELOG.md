# Changelog

All notable changes are documented here. Versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.32.3] - 2026-12-27

### Fixed
- The documentation can no longer fall behind the code: the new test
  `tests/test_docs_current.py` (gate `tests`, so also pre-push hook,
  `tools/release.sh` and CI) fails while the API reference or a class
  diagram differs from the generator's output, a module, class, command or
  option is not named in the handbook or the developer documentation, a
  diagram was not rendered from its present source
  (`docs/img/sources.sha256`), a PDF was not built from the committed
  Markdown and images (SHA-256 in the subject field of the PDF), or a title
  names a release. `tools/build_docs.sh` brings everything up to date with
  one command and touches only what changed; `tools/docs_state.py` lists
  what is outdated.
- `tools/gen_docs.py` writes the same files with every supported Python
  version and for every release (generated methods in a fixed order,
  members only newer interpreters add left out, a default that equals the
  package version written as `__version__` - the API reference showed
  `1.15.4`).
- Found by the new check and added: classes `Item`, `StepName` and
  `_Progress` in the developer documentation; `flatten --no-abbrev`,
  `sync --no-report` and the command `mediatools privacy` in the handbook;
  the class diagram of `gui` rendered from the present code (it was
  outdated; seven further diagrams rendered again). Handbook and developer
  documentation no longer carry release 1.2.12 and its date in their
  title; the developer documentation names seven quality gates, not five.
  `docs/eta.md` names its fonts itself, so its PDF needs no extra options.

## [1.32.2] - 2026-12-27

### Fixed
- Documentation brought up to the state of 1.32.1: result table and
  summary of `shrink --media gif` (adopted, replaced, free-name videos;
  what `TAKEN` means now), the frame-count rule only for videos
  mediatools encodes, free `.mp4` names of hard-linked GIFs and their
  links, the GIF results text of the review, the module overview with the
  packages `gifs` and `gui`, and the GUI section of the README (scrolling
  forms, *Close* of the job dialog).

## [1.32.1] - 2026-12-26

### Fixed
- The options of a form scroll (scroll bar and mouse wheel); the command
  line and the buttons stay visible below them. Before, options below the
  window's edge could not be reached, e.g. in the job dialog.
- *Close* of the job dialog no longer drops changes silently: if the form
  holds changes that were not run, queued or saved, it asks whether to
  queue the job (or save the waiting job being changed), drop the changes
  or keep the window open.

## [1.32.0] - 2026-12-20

### Changed
- An existing `x.mp4` next to a GIF is judged by width and height, playing
  time (at most one mean GIF frame time apart) and pictures (mean SSIM of
  all frames, GIF resampled to the video's frame rate, at least 0.90)
  instead of the frame count. Videos made with a fixed frame rate repeat GIF
  frames (e.g. 153 frames at 30/s for 64 GIF frames) and were refused as
  `taken` before. Rows refused by the frame-count, size or decoding rule of
  1.30.0/1.31.0 are checked once by the next run.
- An `x.mp4` that does not decode is replaced by the GIF's conversion,
  under every `.mp4` name of the GIF (reason `replaced: ...`); it stays if
  the conversion fails.
- An `x.mp4` of another width or height stays untouched; the GIF is
  converted to the first free name `x~2.mp4`, `x~3.mp4` ... (reason
  `own name: ...`). Review, reject and accept use the recorded video name,
  so a reject never deletes the other video.
- The run summary counts replaced videos and those under a free name.

## [1.31.0] - 2026-12-19

### Added
- GIFs that show a single image are no longer converted: a GIF with
  exactly one frame, or whose decoded frames are all equal (compared
  exactly with `ffmpeg -f framemd5`, display times ignored), stays a GIF
  with status `still`. This holds for a new conversion and for an existing
  `x.mp4` next to such a GIF (it is neither adopted nor touched). The run
  summary counts them (`single image (stays a GIF)`), the review window
  explains the status.
- `shrink --media gif --reject-still`: once, for GIFs converted before
  this release - decodes every converted GIF below PATH that waits for
  accept and takes back the conversion of each single image (its videos
  are deleted, the GIF stays, status `still`), with a progress line every
  5 s. Accepted GIFs are gone and cannot be checked.

## [1.30.0] - 2026-12-19

### Fixed
- The tests no longer read the user's or the system's git configuration
  (`GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`). With a global
  `tag.gpgsign = true` every `git tag` of a test asked for a tag message,
  failed without a terminal, and stopped the release in the test gate.
- *Settings*: cancelling the folder chooser no longer hands an empty tuple
  to the field (Tk may answer *Cancel* with `()`); it gives an empty text.
  Found by mypy 2.5.0, whose type information declares that answer.

### Changed
- `shrink --media gif` (and `gif --convert`) no longer skips a GIF whose
  `x.mp4` exists already. The existing video is checked like a new
  conversion: it must decode completely, have as many frames as the
  decoded GIF, the GIF's width and height (or those padded to even
  numbers) and be smaller than the GIF; small and transparent GIFs are
  refused as before. A video that passes is adopted as the conversion
  (status `converted`, reason `adopted: ...`; further names of the GIF get
  hard links of it) and the GIF waits for accept and the review like any
  other. A video that fails stays untouched and the GIF stays `taken` with
  the failed check as reason (`taken: checked, ...`); it is checked again
  only when the GIF's size changes, the video is gone, or with
  `--retry-failed`. GIFs recorded `taken` before this release are checked
  once by the next run. The summary counts adopted videos
  (`converted: N (of them M existing x.mp4 adopted)`), and each adoption is
  logged.

## [1.29.0] - 2026-12-02

### Added
- `snapshot base FOLDER`: names an existing copy of the source on the disk
  as permanent base (`[snapshot] base`). The base is never written,
  renamed, moved or copied: every run gives rsync a second `--link-dest`
  to it, so files unchanged since the base are hard links to it, from the
  first run on. A read-only probe compares it with the source first; up to
  a quarter of difference the default answer is yes, above it the numbers
  are shown and the default is no (with `-y` only together with
  `--accept-divergence`). The snapshot root may lie inside the base (one
  encrypted folder holds both); the first run on a base skips the deletion
  limit, because nothing is removed anywhere.
- `snapshot restore STATE [PATH]`: copies a state (`base`, `alpha.0`,
  `stand0` ...) or a file or folder of it back with `rsync -aH`, hard
  links kept; `--target FOLDER` instead of the source, `--update` keeps
  newer files, `--dry-run` only shows, `--delete` asks before it removes
  what the state lacks (excluded files of the target stay).
- `snapshot ask` for `~/.bashrc`: one line when the disk is not attached,
  no snapshot root exists or a run is in progress; otherwise
  `Start a snapshot run? [y/N]`. Silent without a terminal or without
  `[snapshot]` settings; no log file unless a run starts.
- `snapshot list`: the states, one tab-separated line each (name, kind,
  time, folder).
- GUI *Jobs > snapshot...* is a window of its own: the states with kind
  and time (base last), *Run snapshot* (dry run), *Check*, *Set base...*,
  *Open* (file manager) and a restore form (path inside the source, dry
  run, keep newer files, remove what the state lacks, to another folder);
  every action is a command line in its output pane.

### Changed
- `snapshot status` lists only the states of the source (and the base)
  instead of every entry of the snapshot root.
- Settings > Snapshot shows `[snapshot] base` read-only.

## [1.28.5] - 2026-12-01

### Fixed
- Accept no longer keeps a GIF because a further name of its data (a hard
  link, also one with another extension such as `x.webp`) cannot get its
  `.mp4` name: that name now becomes `<name>.mp4` (`x.webp.mp4`, then
  `<name>~2.mp4` ...) when the plain `.mp4` name belongs to another file.
  The plan counts these names before the question, and each one is logged
  with its new name.
- Accept explains everything it does not do. Before the question the plan
  lists every GIF of the job that will not be removed, counted by reason
  (rejected, rejected in part, left alone in a `medias` downloader folder,
  not converted with its status, not a GIF of the job). After the run a
  block `RESULT` (GIFs accepted, space freed, names deleted, linked and
  replaced) and a block `NOT DONE` (GIFs that stayed, by reason: GIF gone,
  video missing, GIF changed in size or content, a name replaced by another
  file, file-system error) follow; the report
  `<state>/reports/accept-not-done_<time>.txt` (mode 600) names every such
  GIF with its reason. Before, one result line counted "skipped (changed)"
  and "kept" without naming the cause.
- GUI review: *Accept folder* takes the GIFs of the selected folder row
  only. Before, it passed the folder as PATH, so the GIFs of its
  subfolders, which are rows of their own, were accepted with it.
- GUI review: a grey job (video job, no waiting GIFs, folder missing) can be
  chosen; a text below the lists says what the chosen job does (its command
  line and effect) and what it did so far (its GIF names by status: waiting,
  accepted, rejected, `.mp4` name taken, transparent, too small, not
  smaller, failed; GIFs left alone in downloader folders).

### Added
- `shrink --media gif --accept-gif GIF` (repeatable): accept only the named
  GIFs of the job given as PATH; a GIF outside PATH stops the command
  (exit code 2), a named GIF that is not waiting is reported with its
  reason (exit code 1).
- `shrink --media gif --reject-all`: reject every converted GIF below PATH
  from `--min-size` on (GIFs in `medias` downloader folders excluded, as in
  the review).
- GUI review: accept and reject each for the selection (selected GIFs and
  every GIF of a selected folder row), the folder row of the selection, and
  the whole job: *Accept selected*, *Accept folder*, *Accept job...*,
  *Reject selected* (before: *Reject*), *Reject folder*, *Reject job...*.

## [1.28.4] - 2026-12-01

### Fixed
- GUI review: *Reject* passes the job folder, so every name of the GIF's
  data in the whole job is found. Before, the search ran below
  `[collection] root` only: names outside it kept their `.mp4` name and
  stayed `converted`. `shrink --media gif --reject` stops (exit code 2,
  nothing changed) if a GIF lies outside the searched tree; a repeated
  reject finishes such a partial reject.
- GUI review: a GIF counts as waiting only if accept would take it - if
  any name of its data is `rejected`, it is listed with "rejected - finish
  with Reject" and not counted. Before, the review showed it while
  accept left it alone.
- Accept: a GIF that is kept because a further name of its data cannot
  get its `.mp4` name is counted as "kept" in the result line, no longer
  as "skipped (changed)".

## [1.28.3] - 2026-11-30

### Fixed
- The accept step (`shrink --media gif --accept`, `gif --commit`, the
  review's *Accept folder* and *Accept job...*) printed nothing between its
  question and its result, although it reads every GIF once more
  (SHA-256) - hundreds of GB for a large job. It now says how much it will
  read and logs a progress line every 5 s: GIFs done of all, GB checked of
  all, GB freed, the reading rate, the time left and the GIF in work; the
  search for further names of the GIFs' data logs a heartbeat.

## [1.28.2] - 2026-11-30

### Fixed
- Databases opened read-only (the GIF rows of a folder, the downloader
  databases that decide what `--accept` does) are addressed by a
  percent-encoded URI. Before, a folder path with `%` failed with "unable
  to open database file", and a path with `#` or `?` made SQLite open -
  and possibly create empty - another file at the cut-off path: the rows
  read as empty and a downloader folder below such a path was not
  recognised, so `--accept` would have deleted its GIFs instead of leaving
  them alone or linking them.
- GUI review: a folder database that cannot be read no longer ends the
  whole load; the summary names the number and a report in
  `<state>/reports/` lists the folders.
- GUI review: no column stretches any more - each keeps the width it is
  dragged to, and both lists scroll sideways; before, the first column
  could not be narrowed and squeezed the others.

## [1.28.1] - 2026-11-30

### Fixed
- GUI review: the window started from `[collection] root` and missed the
  results of a GIF job whose root lay elsewhere. It now lists every
  remembered shrink job with its number of waiting GIFs (video jobs, jobs
  without waiting GIFs and jobs whose folder is gone are grey and cannot
  be chosen) and shows the waiting GIFs of the chosen job - its root and
  its `--min-size`. *Accept all...* became *Accept job...* (the job's root
  and `--min-size`); *Accept folder* passes the job's `--min-size` too.
  The job folder is shown by its name instead of ".", and *Accept folder*
  on it says that it takes the whole job. A click on a column heading
  sorts the folders.

## [1.28.0] - 2026-11-30

### Added
- GUI: *Jobs > Review GIF results...* lists the converted GIFs that wait
  for accept, per folder, with the sizes of GIF and video and what accept
  does there (delete or link). The list is read from the folder databases
  in the background. *Play GIF*, *Play video* and *Play both* open them with
  the programs of the new section `[review]` (`gif_viewer`, default
  `xdg-open`; `video_player`, default `vlc`); *Open folder*; *Reject*,
  *Accept folder* and *Accept all...* run the command line in the window's
  output pane. The button *Review N GIFs...* next to *New job...* appears
  while GIFs wait.
- `mediatools shrink --media gif --reject GIF` (repeatable): keeps the GIF,
  deletes its video for every name of the data and marks it `rejected`;
  accept leaves it alone and a later GIF run does not convert it again
  while it is unchanged.
- Settings: section *Review* with the two programs; the field offers
  `xdg-open` and the programs whose menu entry declares `image/gif` or
  `video/mp4`, or takes a command.

### Fixed
- `shrink --media gif --accept FOLDER` and `gif --commit FOLDER` with a
  folder inside the collection now look for further names of the GIFs'
  data (hard links, e.g. in `_flat`) in the whole collection; before, such
  a name outside the folder stayed a GIF and the space was not freed.

## [1.27.0] - 2026-11-30

### Added
- GUI: *Maintenance > Settings...* (Ctrl+,) edits `mediatools.ini` in
  sections (Collection, Shrink: videos, Shrink: GIFs, Broken and backup,
  Flatten, Snapshot, Appearance, Update) with a field per key. Every value
  is checked the way the command that reads it checks it; a refused value
  is marked and nothing is written. *Save* writes only the changed keys and
  keeps the comments of the file; text size and colour scheme take effect
  at once. `[shrink] db_name` is only shown: *Rename databases...* changes
  it together with the existing databases. *Edit file...* opens the file
  as text.
- GUI: the privacy lists are reachable in the GUI for the first time:
  *Settings > Privacy* shows paths and entries and opens the deny or allow
  list with the desktop's text editor (`xdg-open`; a missing list is
  created with mode 600).

### Changed
- GUI: the menu *Maintenance* holds *Settings...*, *Check databases...*,
  *Rename databases...*, *Log and report files...*, *Update...* and the two
  entries for the application menu, which moved there from the menu
  *mediatools*. The windows *config* and *where* are gone: the INI text
  editor opens from *Settings > Edit file...*, the folders of `where`
  (with *Move old data* = `where --migrate`) are *Settings > Folders*.
  The command line is unchanged.

## [1.26.0] - 2026-11-30

### Added
- `mediatools update` checks `version=` in `patch.info`: the release an
  archive is built for (also at the end of its file name,
  `mediatools-feature-<name>-1.26.0.tar.gz`) must equal the newest tag on
  `origin/main` plus the part of the archive; otherwise the run stops
  before anything changes. Archives without `version=` are applied as
  before.

## [1.25.0] - 2026-11-30

### Changed
- GUI: the main window is the monitor of the shrink run and its queue; the
  row of tabs is gone. *New job...* and the new menu *Jobs* (*Shrink
  videos...*, Ctrl+N, *Shrink GIFs...*) open the job dialog with `--media`
  set. Every further command and the panels savings, config and files open
  in a window of their own from the menus *Jobs*, *Reports* and
  *Maintenance*; *Close* only hides such a window, a command running in it
  goes on. Command line, job dialog and the behaviour of shrink are
  unchanged.

## [1.24.0] - 2026-11-30

### Added
- `mediatools update` deletes a branch `feature/<name>` left over from an
  earlier run of the same archive (release failed, e.g. on a GitHub check)
  before it applies the archive again: only if the branch holds exactly the
  result tree of the archive; asked once without `--yes`. A branch with
  other changes still stops the run.
- Setting `[update] yes`: `yes` makes `mediatools update` answer its
  questions like `--yes`.

### Changed
- `shrink --media gif` reports the progress of each GIF: 5 % after the
  checks of the GIF, up to 80 % while ffmpeg writes the frames, 90 % and
  100 % after the frame counts of GIF and video. Until now the file lines
  stayed at 0 % until the GIF was done. SVT-AV1 holds frames back before it
  writes the first, so the share may stay at 5 % for a while and then jump.

## [1.23.1] - 2026-11-30

### Fixed
- A remembered GIF job (`shrink --media gif`) is continued as a GIF run: the
  job chooser of `mediatools shrink`, the job list and *Change* of the GUI
  passed `--ext gif` without `--media gif` and would have started a video
  shrink on the GIFs. Job chooser, job list, queue and the `job:` line of the
  monitor name the GIF codec instead of `crf 28`.

## [1.23.0] - 2026-11-30

### Added
- `mediatools shrink --media gif` converts animated GIFs as a shrink run:
  background run, `attach`, `status`, `stop` (after the current files) and
  `stop --now`, `reload`, queue, sleep lock, progress line with the files in
  work and the time left, result table (status `gif`, `TRANSP`, `SMALL`,
  `LARGER`, `FAILED`, `TAKEN`), ledger and log file - the same as for
  videos. Each GIF becomes `x.mp4` next to it (AV1 4:2:0 CRF 30) with the
  checks of `gif --convert`; the GIF stays. `--min-size` takes the shrink
  form (`1M`, default 1 MB for GIFs), `--jobs` defaults to the new setting
  `[shrink] gif_jobs`, else a quarter of the CPU threads.
- `mediatools shrink --media gif --accept` removes the converted GIFs (the
  former `gif --commit`, unchanged). Without `--media gif` it is refused:
  reviewed video copies (`--keep-copies`) are not handled yet.
- Setting `[shrink] gif_jobs` (empty by default).

### Changed
- The GIF report says "deleted when accepted" / "free when accepted"
  instead of naming `--commit`. `mediatools gif` stays available; `shrink
  --media gif` is the recommended way.

## [1.22.0] - 2026-11-30

### Added
- `mediatools gif --convert --retry-failed` tries GIFs again whose
  conversion failed in an earlier run (as `shrink --retry-failed`); without
  it the run names how many failed GIFs it skips.
- `gif --convert` reports a resumed run ("resuming: N GIF file(s), X GB,
  converted in earlier runs"), logs every finished GIF with its sizes and
  names the GIFs in work in the progress line.

### Fixed
- `gif --convert` now follows the signal contract of `shrink`: the first
  Ctrl+C stops after the running GIFs and cancels the queued ones, a second
  Ctrl+C (or SIGTERM, SIGHUP) aborts the running ones; an aborted GIF is not
  recorded and is converted next time; the run ends with exit code 130.
  Before, Ctrl+C left the thread pool waiting for every queued GIF, killed
  the running ffmpeg processes, could record them as failed and ended in a
  traceback. ffmpeg and ffprobe now run in a session of their own, so a
  terminal Ctrl+C reaches only mediatools.
- The frame check compares the video with the **decoded** GIF frames
  instead of the GIF's packets.
- GIFs narrower or lower than 64 pixels are left out with the status
  `small` and a clear reason; SVT-AV1 refuses such sizes, which used to
  give an unexplained ffmpeg failure.
- `gif --jobs` has no default `0` any more (the GUI form showed "0"); an
  empty value means a quarter of the CPU threads.

## [1.21.0] - 2026-11-30

### Added
- `mediatools gif --convert` and `--commit` keep the computer from
  sleeping while they run (systemd inhibitor lock `sleep:idle`, as
  `shrink` does); a report without options takes no lock. If the lock is
  refused or `systemd-inhibit` is missing, a warning is logged and the run
  goes on.

## [1.20.1] - 2026-11-30

### Fixed
- `mediatools gif` counted, encoded and removed every name of a
  hard-linked GIF separately: the report showed such files several times
  (574 GB instead of about 260 GB), `--convert` would have written one
  video per name, and `--commit` would have kept the GIF because the other
  names' `.mp4` names were taken. Now all names of one file form one entry:
  it is counted and encoded once, every name gets its `.mp4` name as a hard
  link of the one video, and `--commit` removes all names together (each by
  the rule of its folder). A file with a name in a folder of the downloader
  with a `medias` table is left alone as a whole.

## [1.20.0] - 2026-11-30

### Added
- `mediatools gif [PATH]` turns animated GIFs into AV1 videos (SVT-AV1
  4:2:0 CRF 30, chosen by a visual comparison: 2-9 % of the GIF size).
  Without options it only reports counts per origin and status and an
  estimate. `--convert` writes `x.mp4` next to every `x.gif` and keeps it
  only if it decodes, has every frame and is smaller; GIFs with transparent
  pixels are left out. `--commit` checks every GIF once more (size and
  SHA-256), gives further hard-linked names (e.g. in `_flat`) a `.mp4`
  name on the video and removes the GIF - in folders of a downloader
  with `campaign` tables it becomes a symbolic link `x.gif -> x.mp4`, GIFs
  in folders of a downloader with a `medias` table are left alone. The
  origin is recognised by the downloader database above a folder. A GIF that is downloaded again after
  `--commit` is recognised by its digest and not converted twice. Results
  are kept per folder in the table `gifs` of the shrink database; a rebuild
  of a shared database (`db-check --fix`, shrink start) keeps it.

## [1.19.0] - 2026-11-29

### Added
- `mediatools duplicates --link` replaces identical copies (same SHA-256)
  by hard links to one file per group: the file with most links, then the
  oldest, stays. The plan is stored in `plans/duplicates_<time>.json` and
  shown before the question; each name is checked against the plan and
  replaced atomically (link to a temporary name, then rename). Files with
  a name outside the tree and groups across file systems are counted and
  left as they are. `--undo PLAN` restores copies of their own with their
  old time stamps and permissions. Both refuse while a shrink job runs.

## [1.18.0] - 2026-11-29

### Added
- `mediatools duplicates [PATH]` reports videos stored more than once and
  changes nothing: identical files (size, quick hash, full SHA-256, cached)
  and likely copies (a shared ID, hash fragment or recording time stamp in
  the name and the same playing time). Hard-linked names count as one
  file. The console shows counts and sizes only; every file is listed in
  `reports/duplicates_<time>.tsv`. Options `--exact-only`, `--min-size MB`.

### Changed
- Commands defined in their own class register a handler; `Cli` no longer
  needs a wrapper method for `rename-db` and `db-check`.

## [1.17.5] - 2026-11-29

### Fixed
- Every directory gets a shrink database of its own again. A database file
  that several directories share (one file with several hard links, e.g.
  made by a deduplication tool) mixed their rows; because rows are matched
  by file name, a video was skipped as already shrunk, failed or not
  smaller when a video of the same name in another directory was, and
  failure counts over all databases were inflated (one row appeared once
  per sharing directory). A shrink run now repairs each database it uses:
  a shared file is replaced, for this directory only, by a new file with
  its own rows; rows of other directories are removed; the new table
  `meta` remembers the directory. Videos are not touched.

### Added
- `mediatools db-check [PATH]` reports shared database files, rows of other
  directories and the videos they hid; `--fix` repairs the whole tree.
  `rename-db` and `db-check` live in the new class `DatabaseCommand`.

## [1.17.4] - 2026-11-28

### Fixed
- shrink keeps the original when the encoded output is not smaller (larger
  or of equal size): the output is deleted, the result table and the log
  show the status `LARGER` with both sizes, and the video is recorded as
  `LARGER` in the failures, so later runs leave it out until
  `--retry-failed`. Before, such an output replaced the original.

## [1.17.3] - 2026-11-28

### Fixed
- shrink writes the video with `-fps_mode passthrough` (needs ffmpeg 5.1 or
  newer): every source frame is written once with its own time stamp. For
  clips with a variable frame rate and a time base of 1/90000 the MP4
  muxer chose 90000 frames/s and ffmpeg filled the gaps with duplicates; a
  21 s clip would have taken more than 8 hours (measured: 0.05 s encoded
  in 60 s, 4440 duplicated frames) and blocked a requested reload for that
  long. With passthrough it took 52 s.

### Added
- Two watchdogs stop an encode that cannot finish: no progress (the
  encoded position advanced by less than 1 s of video in 10 min) and mass
  duplicated frames (more than 1000 and more than half of all frames).
  ffmpeg gets SIGTERM, SIGKILL after 10 s; the original is kept, ffmpeg's
  messages are kept, and the failure row names the reason instead of
  `encode or validation failed`.

## [1.17.2] - 2026-11-28

### Changed
- The privacy gate also checks images (PNG, JPEG, GIF, WebP, BMP, TIFF): an
  image rendered from a tracked text source of the same name (`.svg`,
  `.mmd`) is checked through that source; every other image - screenshots,
  icons - is read with the text recognition `tesseract`, so a screenshot
  cannot show a forbidden term unnoticed. The recognised text is cached by
  the image's content in `.git/privacy-ocr/`; only new or changed images are
  read again. An image tesseract cannot read is a finding.

### Fixed
- The privacy gate fails (exit code 2) when `pdftotext` or `tesseract` is
  missing, with the `apt` command to install it; before, a missing
  `pdftotext` only printed a warning that the check log hid, and the PDFs
  were not scanned although the gate passed.

## [1.17.1] - 2026-11-28

### Fixed
- The remaining time (ETA) of `mediatools shrink` counts only finished
  videos of the running job (its folder and filters; without a job, those
  of the session). The ledger also holds other jobs, whose material can be
  encoded at a very different speed; mixed into the three-hour window they
  made the ETA up to twice too long. Measured on 81 points of 9 earlier
  runs, the share of estimates within +-20 % of the real remaining time
  rises from 49 % to 74 %.

## [1.17.0] - 2026-11-28

### Added
- `mediatools update` rings the terminal bell and raises a desktop notice
  (`notify-send`, if installed) before its question, so it does not wait
  unnoticed in a background window; `NO_NOTIFY=1` switches the notice off.
- Parallel tests: `tools/check.sh` runs pytest on several workers
  (pytest-xdist, new dev dependency); in a terminal it asks how many free
  threads to use, `--yes` and the pre-push hook take the free threads, CI
  uses all threads of the runner; `CHECK_WORKERS=N` fixes the number.

### Changed
- Development tools follow dev-conventions bundle v21. `tools/release.sh`
  builds merges, release commit and tag locally, lets GitHub check exactly
  the commit to be published once and pushes it directly to `main` and
  `develop` with the tag: one CI run per release instead of three, and one
  full local gate run instead of two. It falls back to merging on GitHub
  when a branch rule demands pull requests, and publishes nothing when
  `main` or `develop` moved meanwhile. Every question of `release.sh` and
  `check.sh` rings the bell and raises a desktop notice.
- The tests of files copied unchanged from the bundle are skipped while
  `tools/bundle.sha256` matches (`tools/bundle_tests.py`);
  `CHECK_BUNDLE_TESTS=1` runs them.
- `tools/check.sh` output: the privacy gate reports its counts
  (`413 terms, 26 allowed, 0 findings`) instead of a line cut after 44
  characters; no lone `[100%]` of pytest after the progress bar; the
  coverage table only when the coverage is below 90 %. The progress bar
  names the module running now and the summary lists the three slowest
  modules.
- Documentation: release procedure, CI runs, branch protection (required
  checks from GitHub Actions, no pull request requirement) and lane
  diagrams describe the new flow.

### Fixed
- A GUI test left the window at 1280 x 200; a later test in the same
  process then crashed Tk 8.6 in `focus_force` (segmentation fault). It
  showed only with parallel tests, where the order of the modules changes;
  the test now restores the window size.

## [1.16.0] - 2026-11-27

### Added
- Copy text from anywhere in the window: right-click menu *Copy* / *Copy
  all* on status lines, lists (queue, jobs, files) and text areas (log,
  output, results); in text areas the marked text, in lists the selected
  rows (columns separated by tabs); Ctrl+C copies the marking or the
  selected rows.
- `tools/review.sh` of the dev-conventions bundle: four-eyes review of two
  refs in Beyond Compare.

### Changed
- Development tools follow dev-conventions bundle v20. `tools/check.sh`
  prints the gates in the common console look (numbered stages, one
  PASS/FAIL/SKIP line each, result block), shows a progress bar for the
  tests and the five slowest tests (`tools/pytest_progress.py`), and runs a
  single gate with `--only <gate>`. `tools/release.sh`, `tools/same-code.sh`
  and the new `tools/output.sh` come from the bundle with English dialogs
  (`[y/N]`); while it waits for GitHub, `tools/release.sh` shows every
  answer of `gh` and a progress line per CI job, works with gh 2.45 of
  Ubuntu 24.04 (no `gh pr checks --json`) and counts only the required
  checks.
- CI runs one step per gate (`gate: <name>`), so GitHub and the release
  script show which gate runs or failed; triggers unchanged.
- `mediatools update` prints in the same look (colours in the terminal, plain
  log) and asks in English: "Apply <branch> and release it as <part>?
  [y/N]".
- Line length 120 for pycodestyle and pylint (was 100).
- `tools/check.sh` no longer looks for the development venv in
  `~/.venvs/mediatools`; only `.venv` of the project.

## [1.15.4] - 2026-11-26

### Fixed
- A job started with *Continue* showed up twice in the GUI, as running and
  as "1 paused": the job moves into the background with a new process ID,
  and the refresh took the ID of the ended starter for a crash. The queue
  now leaves the record alone while a shrink runs, and the starter ends
  only after the background process has registered. The duplicate would
  have been started again after the run.
- Log area of the shrink tab: it scrolls sideways as well (no wrapping),
  follows new lines only while it shows the end, and otherwise stays at the
  line the user scrolled to. An area that was too small at the first fill
  stayed at the beginning for good.

### Changed
- Shrink tab: status (with all buttons), queue and output pane get the
  height they need, the log the rest; again after a change of the text
  size, and the status part grows when a run starts. The output pane of
  the tab shows 3 lines instead of 6; the window opens at nine tenths of
  the screen (1280 x 900 to 1600 x 1200).
- Default text size 1.1 (11 pt) instead of 1.0; *Normal size* (Ctrl+0)
  returns to it. A `scale` already saved in `mediatools.ini` stays.

## [1.15.3] - 2026-11-25

### Fixed
- `tools/release.sh` tries `gh pr create` and `gh pr merge` up to five
  times (`RELEASE_RETRY_PAUSE`, default 10 s, apart) and stops when no pull
  request number results. A passing GitHub server error went on with an
  empty number and stopped only at "required checks of pull request #
  failed"; GitHub also refuses a merge now and then right after green
  checks.
- `mediatools update` recognises copies of a patch archive by content and
  by the branch in its `patch.info`: a second download of an archive
  already applied ("... (1).tar.gz") is no longer offered and failed at
  the base guard, a browser copy "...1.tar.gz" is no longer refused for its
  name, and identical files are offered once. Such files are listed as
  *applied* or *old copy* and removed at the end.

### Changed
- The time in the plan line "to encode: ..." is marked "(at plan time)":
  it is computed once and does not follow the run, unlike the ETA of the
  progress display.

## [1.15.2] - 2026-11-25

### Fixed
- The remaining time (ETA) of a shrink uses the speed of the recent
  running time, read from the ledger (last three hours of encoding;
  parallel encodes count once). Before it was the average since the start
  of the process: a pause (stop, Ctrl+Z, planning) made it too long, it
  hardly went down while the material changed, and every `mediatools
  reload` made it jump.

### Changed
- The GUI window title is "mediatools" without the version; the running
  version stands in a line on the right below the tabs. Launcher, dock and
  window search showed the title "mediatools 1.x.y" next to the menu entry
  "mediatools" like a second application.

## [1.15.1] - 2026-11-25

### Added
- `tools/check.sh` checks each tree in full once: after a full green run
  the key (working-copy tree, Python version, installed packages) is kept
  in `.git/checked-trees`; a known tree runs only privacy and shell.
  `CHECK_FULL=1` forces a full run, CI always runs in full
  (dev-conventions `templates/check-cache.sh`).

### Fixed
- `install.sh` points the menu entry to the new link when it named the
  old one, and removes the old link only when neither the menu entry nor
  the systemd unit names it any more.
- The GUI start keeps an existing menu entry current also without
  `[gui] desktop_entry = yes`, so the entry never starts a program that is
  gone.

## [1.15.0] - 2026-11-24

### Added
- `mediatools stop --now` and the GUI button *Abort now* (after a
  question): abort the current file at once; its partial output is
  deleted, the original stays untouched.
- `examples/` with samples of every local file (`config.ini.sample`,
  `privacy/denylist.sample.txt`, `privacy/allowlist.sample.txt`), kept in
  step by tests; CONTRIBUTING.md: table "Local files of a developer" with
  the copy commands; GitHub social preview `docs/images/social-preview.png`
  with its SVG source (dev-conventions handover v7, repository
  completeness).

### Changed
- Icons, menu entry and systemd unit are real files of the package
  (`src/mediatools/data/`: `mediatools.svg`, PNGs, `mediatools.desktop.in`,
  `mediatools-snapshot.service.in`) instead of strings in the code; the
  written files are unchanged.
- Privacy gate: fails without local terms (exit 2; only CI skips it) and
  checks the identities - author, committer and tagger are searched for
  the terms, and every address must be a no-reply address or stand alone
  in the allow list; findings show the address masked (handover v8). A
  no-reply address and a name equal to its login are not searched for
  terms (they are the prescribed public identity).
- Tests never touch the real desktop: `tools/check.sh` always runs them on
  Xvfb, `conftest.py` sets its own runtime folder, Wayland name and data
  folders; every wait for a child process has a time limit.

### Fixed
- A stopped or aborted queue job no longer disappears: it goes back to the
  queue as first entry, marked *paused* (after *Stop, then next* behind the
  job that starts); *Continue* goes on with it, *Remove* drops it. A job
  ended by an error or left by a crash comes back the same way.

## [1.14.1] - 2026-11-21

### Changed
- `mediatools update`: archives no longer needed are shown as `released`
  (version already released) or `old copy` (older copy of the same
  archive) instead of `stale`, each with "(removed at the end)".

## [1.14.0] - 2026-11-21

Last release in the versioned patch format; from now on patches carry no
version and `tools/release.sh` sets it (dev-conventions handover v5).

### Changed
- Installation in the XDG layout: `install.sh` installs into
  `~/.local/share/mediatools/venv` and links `~/.local/bin/mediatools`.
  The old venv `~/scripts/mediatools.d/venv` is removed when no process
  runs from it any more; the old link `~/scripts/mediatools` first points
  to the new release and is removed by a later run once `~/.local/bin` is
  in `PATH`; the snapshot trigger unit is rewritten to the new link. Only
  what an earlier `install.sh` created is touched.
- `mediatools update` works in two steps: (1) a newer release on GitHub is
  installed (also without a clone), (2) patch archives
  `mediatools-feature-<name>.tar.gz` / `mediatools-hotfix-<name>.tar.gz`
  with `patch.info` are applied after one question, checked against the
  tree or blob hashes before and after `git am`, and released with
  `tools/release.sh` using the part and message from `patch.info`.
- Caches of probed durations and codecs moved to `~/.cache/mediatools`
  (moved once on first use, never overwritten).
- `tools/check.sh` activates the development venv by itself (`.venv` in
  the project, else `~/.venvs/mediatools`) when none is active; the
  activation ends with the script. `.venv/` is ignored by git.
- The menu entry starts `~/.local/bin/mediatools`.

### Added
- `tools/release.sh` (GitHub variant of the dev-conventions script):
  feature, develop and hotfix releases through pull requests with required
  checks, release branch `release/X.Y.Z`, tag, release check, merge back
  through `merge/vX.Y.Z`, bit-identity check, installation and
  `tools/after-install.sh` (reload of a running shrink); `--merge-only`.
- `tools/same-code.sh`: are branches and tags bit-identical (tree hashes)?
- Shrink tab: button *Stop, then next* - the running job stops after its
  current file and the selected waiting job starts.
- Quality gate `shell`: shellcheck for every shell script (CI installs it).

### Fixed
- The privacy gate refuses to run while privacy lists of the layout before
  1.5.0 still exist, instead of passing without terms.

## [1.13.1] - 2026-11-21

### Changed
- GUI, shrink tab: the queue replaces the list of earlier jobs - the
  running job first, then the waiting jobs in the order of processing,
  each with folder, options and progress; buttons *Continue* (start the
  selected waiting job now), *Add*, *Change*, *Remove*, *Up*, *Down*. The
  shrink form left the tab.
- New job dialog (*Add*, *Change*): every shrink job so far with *Add to
  queue*, *Remove* and *Remove finished*, and the shrink form with folder
  chooser and every option (*Run*, *Add to queue*, *Save changes* for a
  waiting job). The dialog of *Run* (`JobPicker`) is gone; the queue has
  no tab of its own any more.
- Every part of the shrink tab (state, queue, log, output) is separated
  by a sash and can be resized; the lists scroll and the arrow keys work
  once a list has the focus.

### Added
- `JobRegistry.remove`, `ShrinkQueue.replace`; `queue --add` drops
  `--foreground` and `-y`.

### Documentation
- Handbook: new screenshot of the shrink tab, new screenshot of the job
  dialog; text of the shrink tab and the job dialog.

## [1.13.0] - 2026-11-21

### Added
- `mediatools queue`: shrink jobs that run one after the other. `--add
  "FOLDER OPTIONS"` (checked with the parser of `shrink`, folder stored as
  an absolute path), `--first`, `--note`, `--remove N`, `--move N --to M`,
  `--clear`, `--run`; without options the list. A shrink job that ends
  normally (exit code 0 or 2, not declined) starts the next queued job in
  the same background process; `mediatools stop` pauses the queue.
  `mediatools status` names the number of waiting jobs.
- `estimate --suggest N`: proposes up to N concrete shrink jobs (level and
  `--min-seconds`), the most space per hour first, each with files, GiB
  freed, time and running totals (greedy: every job finds the earlier ones
  done). `--queue` puts them into the queue in that order, with CRF,
  preset, parallel jobs and threads of the most recently active job.

### Fixed
- The remainder of a remembered job is now also reduced when *another*
  job shrinks one of its videos, e.g. a job on the parent folder shrinking
  the rest of a sub-folder job; before, only the running job's remainder
  shrank and the sub-folder job kept the figure of its last plan.

## [1.12.0] - 2026-11-20

### Fixed
- `shrink` re-encodes **only the picture**: ffmpeg now runs with
  `-map 0 -c copy -c:V libx265`, so every audio track, subtitle, chapter,
  data stream and cover picture is copied unchanged. Up to 1.11.1 ffmpeg's
  automatic stream selection kept one stream per type and re-encoded the
  audio (e.g. AAC 130 kbit/s became 69 kbit/s; a second audio track and
  subtitles were dropped).
- Validation rejects an output that has fewer streams of any type than the
  source (`output lost stream(s) (audio 2 -> 1)`); the original is kept.
  A stream the container cannot take makes ffmpeg fail; the original is
  kept as well.
- `broken` repairs keep the former behaviour on purpose (one stream per
  type, audio re-encoded), because damaged audio packets cannot be copied
  into a clean file.

## [1.11.1] - 2026-11-20

### Fixed
- `estimate`: the time of a video is modelled from its **playing time**
  (`took = a + b_q x length`, one slope per bit-rate class, a shared fixed
  part `a`), not from its size; the encoder works frame by frame, so a
  small video with a low bit rate is not fast. New class `TimeModel`.
- The fixed part per video counts as *measured* only when the ledger holds
  at least 20 videos shorter than 5 min. Before that it is extrapolated from
  long videos (1.11.0 showed 52 s per video as if measured); the output then
  says so, shows the fixed part as `0 to N s` and every time as a range
  (optimistic to cautious); groups are ranked by the cautious time.
- Per bit-rate class the basis lines show the encoding speed as a multiple
  of real time; the report has the columns `seconds_low` and
  `playing_seconds`.

## [1.11.0] - 2026-11-20

### Added
- `estimate --up N` / `--up-to DIR`: estimates the given folder (`L1`) and
  its parent folders (`L2`, `L3` ...) in one run. Every level counts only
  what it adds to the level inside it, so the rows answer what going one
  level up brings; the thresholds of `--min-seconds` are shown per level.
- Fixed time per video: the ledger time of a video is fitted as
  `a + b x size`; `a` (start, checks, validation) is added once per video,
  so many short videos are no longer estimated too fast. `--overhead
  SECONDS` sets it by hand, e.g. to see the effect of 5 or 10 s.

### Changed
- `estimate` walks the tree once for all levels and probes a video missing
  in the caches with **one** ffprobe call for duration and codec (about
  half the time of a first check); the default of `--probe-jobs` is the
  number of CPU threads, at most 16 (was 8).
- `estimate` counts a video with several hard-linked names once (in the
  innermost level); the number of further names is shown.
- The console output of `estimate` names the levels only as `L1`, `L2` ...;
  the folders are in the report file, which also has a `level` column.

## [1.10.0] - 2026-11-19

### Changed
- Python 3.12 is the minimum (`requires-python = ">=3.12"`, `install.sh`,
  pylint `py-version`, mypy `python_version`); Python 3.10 reached its end
  of life on 2026-10-01. The CI matrix is 3.12 and 3.14; the required checks
  of the branch protection become `gates (3.12)` and `gates (3.14)` and must
  be changed before this release is applied (`docs/developer.md`, section
  "Branch protection").

## [1.9.1] - 2026-11-19

### Fixed
- Duration and codec caches, and the stored measurements of `broken`, can
  be saved by two processes at the same time (e.g. a shrink job and
  `estimate`): each process writes through its own temporary file and
  keeps the entries the other one saved meanwhile. Unreadable cache lines
  are skipped instead of stopping the run.

### Documentation
- Handbook: which commands may run at the same time, and how to get more
  parallel encodes (`--jobs`, `--threads`).

## [1.9.0] - 2026-11-19

### Added
- New command `mediatools estimate [PATH]` (also a GUI tab): plans like
  `shrink` without changing anything and groups the videos not shrunk yet
  by playing time and bit rate. For every group it estimates the space
  freed (output share measured per bit-rate class in the ledger) and the
  time (measured speed), ranks the groups by GiB freed per hour, and sums
  up what each `--min-seconds` value would take in. Report in
  `reports/shrink_estimate_<time>.tsv`.
- Progress display: new line `expect` - the GiB still to go times one minus
  the measured output share, and the expected total freed at the end of
  the job.
- Planning probes missing durations and codecs with several ffprobe
  processes at the same time (`probe_jobs`, default 8; `estimate
  --probe-jobs`).

## [1.8.0] - 2026-11-19

### Added
- `broken` reads every `_broken` folder below the given path
  (`QuarantineSet`): a video set aside in a sub-folder is not collected
  again by a run on the parent; listing, backup check, re-measuring and
  review cover all folders. The folders found and the state of the backup
  are named at the start of every run.
- Stored measurements (`AssessmentStore`, `<state>/state/assessments.json`,
  mode 600): a video is decoded again only when its size, modification
  time or the measuring method changed, the entry cannot be read, or with
  the new option `--recheck`.
- Shrink tab: the line `job:` shows root and options of the running job as
  it was started (from its log), not the values of the form.
- Job dialog: says in words what *Continue* and *Run as in the form* start
  and shows the command line *Continue* would run for the selected job.
- A remembered shrink job keeps `--retry-failed` and `--keep-copies`.
- `shrink --retry-failed` warns how many videos recorded as `BROKEN` it
  plans again.

### Changed
- Re-measuring reports every result, damaged or not.
- `--collect --dry-run` also previews the backup check of set-aside videos
  without a result (nothing stored); with `--review` or `--backup-check` it
  says that they are not carried out in a dry run.
- `--backup-check` checks only set-aside videos without a result, or whose
  backup copy changed after the check (`--recheck`: all).
- A real `--collect` without new finds still checks the backup of set-aside
  videos.
- The console of the GUI says "shrink runs in the background (pid N)"
  when a command hands its job to the background, instead of
  "finished, exit code 0".

## [1.7.1] - 2026-11-18

### Added
- `mediatools broken` checks the backup disk before anything is repaired
  or deleted. `[broken] backup` names the backup copy of the home
  directory (same relative paths; `[broken] backup_of` if it mirrors
  another directory). Every damaged video is looked for at the same path,
  then by file name in the whole backup; a copy counts only if it decodes
  completely without a decoder error. Results (`intact`, `damaged`,
  `missing`) are kept in the manifest. The disk must be mounted (exists,
  other file system than the collection, mirror of the shrink root
  present), otherwise `broken` says so and decides nothing. The check runs
  after `--collect` (also in a dry run), with the new option
  `--backup-check`, and with `c` in the review.
- Review: **recover** (`b`) copies the intact backup version into place
  under all names (written next to the original, flushed, size compared,
  renamed) and clears the failure entry, so shrink encodes it again.
  Repair and delete are offered only after a backup check without an
  intact copy; the hopeless group can check, recover all, and delete all
  only those without a copy.
- Review in the GUI: every question appears as a dialog with one button
  per answer (`ChoiceDialog`); commands started by the GUI announce their
  questions on a hidden line (`MEDIATOOLS_GUI=1`). Also the yes/no
  questions of the other commands get a dialog.
- The player of the review starts with sound at `[broken] volume` percent
  (default 30: VLC `--gain`, mpv `--volume`); `--mute` replaces `--audio`.
- `mediatools reload` waits up to 10 s for the answer of the running job
  and prints it; the job writes `accepted: ...` or `rejected: ...` with the
  reason (exit code and last error line of the installed release) to
  `state/shrink.restart.answer`; `status` shows it in the line `reload:`.

### Fixed
- False alarms of the trial decode: lines of the `null` muxer (irregular
  time stamps, "non monotonically increasing dts") were counted as decoder
  errors, so videos that play normally were recorded as `BROKEN`. They are
  no longer counted (`DecodeCheck.relevant`), in shrink as in `broken`.
  `--collect` removes the `BROKEN` entry of a video that decodes
  completely without errors instead of moving it; videos set aside by
  1.7.0 are measured again (also at the start of the review) and those not
  damaged go back for shrink. The measurement of `broken` now decodes the
  sound as well.
- A parallel shrink asked the installed release for its version every
  half second after it had accepted a reload; it asks once now.

### Changed
- `broken` without options says how to go on; `--dry-run` without
  `--collect` is an error. Repair progress is shown in steps of 5 %.
- `--review` runs in a terminal or in the GUI; at the end of input every
  question ends with its quit answer instead of repeating.
- The command `broken` lives in `mediatools.broken.command`.

## [1.7.0] - 2026-11-17

### Added
- `mediatools broken`: damaged videos of a shrink root are set aside in
  `<root>/_broken/` and reviewed there.
  - `--collect` takes every video recorded as `BROKEN` in the shrink
    databases (its data failed the trial decode) and, with `--report`, the
    videos of a report file (column `path`; with a column `check` only
    rows naming an error or a broken file). Videos recorded as `FAILED`
    (only the encode failed) are not taken. Each video is measured once
    (full trial decode at the lowest CPU priority: decodable share, frozen
    or black parts, decoder errors) and classified: *hopeless* if it does
    not open, if less than 10 % of it decodes or if more than 90 % of the
    decoded part is a still or black picture; otherwise *promising*.
  - The videos move with `rename` (no copy) into
    `_broken/aussichtsreich/` or `_broken/hoffnungslos/`, keeping their
    path relative to the root, so the unit and every folder of the origin
    stay visible. All hard link names inside the root move along (also
    `_flat`); `_broken/manifest.jsonl` (mode 600) records every name pair,
    the measurement and the reason. Videos whose output lies in shrink's
    work folder (running or interrupted encode) stay in place.
  - `--review` shows the promising videos first, the most usable first,
    each with play, repair, keep, delete, skip, quit; then the hopeless
    ones as a group (view samples, delete all, one by one).
  - Repair encodes the decodable part with error-tolerant input into a
    clean HEVC file (same quality settings as shrink), validated by a full
    decode without errors; after playing it, it can be accepted (it
    replaces the damaged video under all its names and is recorded as
    shrunk) or discarded. Advised from 50 % usable content on.
  - Keep puts the video back unchanged and records it as `BROKEN` with
    the reason "kept after review", so neither shrink nor `--collect`
    takes it again while its size is unchanged.
  - Delete removes all names (trash, or `--delete`) and, if
    `[broken] downloader_db` names a downloader database relative to a
    unit folder, marks the video there as not downloaded, so the
    downloader fetches it again.
  - Without `--collect` / `--review` the command lists what is set aside.
    `--review` needs a terminal.

### Changed
- `_broken` is a reserved directory like `_flat` and `newShrinkedFiles`:
  no scan of shrink, progress, triage or flatten enters it.
- The privacy scan no longer takes folders that mediatools creates itself
  (`_broken`, `_flat`, `newShrinkedFiles`) in the collection root as
  terms.
- New database helper `ShrinkDatabase.failure_reason()`.

## [1.6.3] - 2026-11-14

### Fixed
- Parallel shrink: every slot shows its own progress. The progress
  callback of a slot read the loop variable of the start loop when ffmpeg
  reported, so all reports went into the cell of the encode started last
  and the other slot stayed at 0 % (the encodes themselves were correct).
- File lines of a parallel run estimate their remaining time from the
  speed of the whole run, so a file that has just started no longer shows
  days left.
- GUI: the settings column of the job list is wide enough for
  "jobs x threads".
- GUI: the shrink panel shows every file line of a parallel run and the
  space line only once (it was cut after three lines and showed the space
  line twice when one encode was running).

### Changed
- `mediatools update` after an interruption (e.g. lost connection while
  waiting for CI): a hotfix or back-merge branch that the interrupted run
  already pushed with exactly the same content (Git tree) on the same
  parent commit(s) is taken over instead of rebuilt and pushed again; the
  local gates are not run a second time and the CI run already started
  for it is reused. Any difference in content or base leads to the full
  path as before; merges still need the required checks green.

## [1.6.2] - 2026-11-14

### Added
- GUI: *Run* in the shrink tab first opens a dialog with the shrink jobs
  so far (from the command line and the GUI), with progress and settings:
  *Continue* or a double click runs the selected job, *Run as in the form*
  the form values, *Cancel* nothing. Without any job the form runs at once.
- Jobs run before 1.6.0 are taken once from the shrink logs (root and
  order; logs since 1.6.0 give the whole job). Their remainder shows as
  `not planned yet` until the job runs again.
- An explicit `--threads` is remembered with the job (list, dialog,
  form and the arguments of a continued job).

### Fixed
- GUI: the log of the shrink tab and the command output no longer jump
  back while new lines arrive; the view follows the end only while the
  end is shown.

## [1.6.1] - 2026-11-13

### Added
- GUI scheme `auto` (new default of `[gui] theme`): follows the light or
  dark preference and the accent colour of the desktop, read from the XDG
  settings portal (`org.freedesktop.appearance`, via `gdbus`) and checked
  every 3 s, so a switch of the desktop takes effect at once. Without a
  portal or preference the window is dark. Menu *View*: *Scheme of the
  desktop*, *Light scheme*, *Dark scheme*.
- `mediatools shrink --preset NAME` (default `[shrink] preset`, else
  `medium`): libx265 preset; `faster` measured 1.57 times as fast at
  nearly the same SSIM on a test excerpt. The preset is a setting of the
  job list and the GUI form.

### Fixed
- Tests: Tk variables left over by GUI tests are detached in the main
  thread, so a later garbage collection inside a worker thread of the
  parallel shrink tests cannot fail with "main thread is not in main loop".

## [1.6.0] - 2026-11-13

### Added
- `mediatools shrink --jobs N` (default `[shrink] jobs`, else 1): encodes N
  videos at the same time. Only ffmpeg runs in worker threads; checks,
  replacement, databases and the display stay in the main thread. Hard
  links of one file never run together; stop and reload start no further
  file and wait for the running ones; a second Ctrl+C aborts all of them.
  The display draws one file line per running encode.
- Filters `--min-size SIZE` (e.g. `300M`, decimal units) and
  `--newer-than YYYY-MM-DD` (modification time); the plan summary counts
  what each filter left out.
- Ledger `~/.local/share/mediatools/ledger.tsv` (mode 600, append only):
  one line per finished video with session, status, sizes, times, playing
  time, modification time and path. Filled in once from the result tables
  of the existing shrink logs, so nothing counted before is lost.
- Jobs: a job is the root plus the filters; CRF, order and `--jobs` are
  settings of a run. `state/jobs.json` remembers every job with its
  settings and remainder. A plain `mediatools shrink` on a terminal lists
  the jobs with progress bars and continues the chosen one (`n`: new job
  with the defaults); a later `reload` continues that very job.
- GUI: list of the shrink jobs with progress in the shrink tab (selecting
  fills the form, *Continue* or a double click starts it); menu *View* with
  text size (Ctrl++, Ctrl+-, Ctrl+0) and a light or dark scheme
  (`[gui] scale`, `[gui] theme`), a flat style on ttk `clam` with an accent
  colour; a bar offers *Restart now* when a newer release is installed.
- `mediatools where` reports the state of the application menu entry.

### Fixed
- Tests: Tk variables left over by GUI tests are detached in the main
  thread (see 1.6.1).

### Changed
- The first progress line counts the **job** (root and filters), not all
  shrink logs: a run on a subtree or with other filters shows its own
  percentage and ETA; it is labelled `job`. The space line shows the
  session and the total from the ledger (`total since <date>`).
- Each run writes its job and settings as JSON into the log
  (`shrink job: {...}`).
- `--install-desktop` remembers the wish (`[gui] desktop_entry = yes`);
  the GUI start and `mediatools update` then put back a missing or
  outdated entry and its icons.

## [1.5.1] - 2026-11-13

### Changed
- CI: pull requests are tested on Python 3.10 (oldest supported) and 3.14
  (newest) instead of 3.10, 3.12, 3.13, 3.14; the pre-push hook still
  tests the PC's version. Required checks: `gates (3.10)`, `gates (3.14)`.
- CI: a tag push runs only `release-check` (tag on `main`, tag = version);
  the gates no longer repeat the run of the pull request for the same tree.
  One full gate run less per release.
- CI: pip downloads are cached by `actions/setup-python` (key: hash of
  `pyproject.toml`); `actions/checkout@v5` (Node.js 24) removes the
  deprecation annotation of v4.
- `mediatools update` reads the Python versions it announces from the
  workflow file.

### Fixed
- `mediatools update`: a patch that does not fit onto `main` (usually
  because an earlier release is missing in the download folder) no longer
  leaves a half-applied `git am` session behind that blocked the next run
  at "update main"; the session is aborted, the local hotfix branch
  removed and the likely cause printed. A session left by an interrupted
  run is cleared at the start.

## [1.5.0] - 2026-11-13

### Changed
- Folders follow the XDG Base Directory Specification: configuration
  (`mediatools.ini`, privacy lists) in `~/.config/mediatools`, logs and
  runtime state (`logs/`, `state/`, `reports/`, `snapshot/`) in
  `~/.local/state/mediatools`, kept data (`plans/`, `releases/`) in
  `~/.local/share/mediatools`. Absolute `XDG_CONFIG_HOME`,
  `XDG_STATE_HOME` and `XDG_DATA_HOME` are honoured. The installed release
  stays in `~/scripts/mediatools.d/venv`. `MEDIATOOLS_HOME` still keeps
  everything in one folder with the old names.
- The privacy lists are `privacy/denylist.txt` and `privacy/allowlist.txt`
  in the configuration folder (folder mode 700, files 600);
  `tools/privacy_scan.py` finds them through `DataDir`.
- `mediatools update` writes its log to the state folder and keeps applied
  archives in the data folder.
- README and handbook describe mediatools by its purpose - keeping a
  dynamically growing video collection manageable, on disk space first -
  without naming any platform; example folder names are neutral.

### Added
- `mediatools where`: every folder and file location and the layout in
  use. `mediatools where --migrate` moves the data of releases before 1.5.0
  out of `~/scripts/mediatools.d` (refuses while any mediatools process
  runs or a target exists; leaves `WHERE-IS-THE-DATA.txt`). Until then the
  old folder stays in use.
- `mediatools privacy [--edit deny|allow]`: paths and sizes of the privacy
  lists; `--edit` opens a list in `$EDITOR` and creates it if missing.
- GUI: tab *where* (confirmation only with `--migrate`); the *files* tab
  reads `plans/` from the data folder; About names all three folders.

## [1.4.2] - 2026-11-13

### Changed
- First progress line: `ETA | since <date>: <read> GiB read (-> <after>
  GiB after shrinking), <to go> GiB to go | <n> files done, <m> to go`, all
  source bytes of the whole job since the first shrink log; the percentage
  is read / (read + to go). Read and files done include all earlier runs
  (from the shrink logs), so they no longer start at zero after a start or
  a `mediatools reload`.
  The ETA was and is computed from the source GiB to go and the measured
  speed.

## [1.4.1] - 2026-11-12

### Added
- Own icon (`gui/icons/mediatools.svg`, PNG 64 and 256 px): window icon of
  the GUI, and with `mediatools gui --install-desktop` (or the GUI menu
  *mediatools > Add to application menu*) copied to
  `~/.local/share/icons/hicolor` (scalable and 256x256). The menu entry
  uses `Icon=mediatools` and `StartupWMClass=Mediatools`, so the dock or
  panel shows the running window under the entry; `--remove-desktop`
  removes entry and icons.

## [1.4.0] - 2026-11-12

### Added
- `mediatools savings [--by session|day]`: freed space per shrink session
  or per calendar day, with files, read, written, freed and output share,
  and the total since the first shrunk file. Source: the result tables of
  the shrink logs (no new data file; works for all logs back to the first
  release with result tables).
- GUI tab *savings*: the same table, per session or per day, newest first.

### Changed
- Space line of the progress display and of the GUI shrink tab:
  `session since <start>` (everything shrunk since the session started; a
  session survives `mediatools reload`) and `since <date>` (all sessions)
  instead of `this run` (reset by every reload) and `overall`
  (`shrink_throughput.json`, without a start date). Without a running
  shrink the GUI shows the last session.

## [1.3.0] - 2026-11-12

### Added
- `mediatools gui`: graphical interface (Tk) with a tab per task. The shrink
  tab shows the running shrink (state, release, progress lines with a
  progress bar, space of all runs, log end) with *Stop* and *Reload*, and
  starts new runs. Every other command has a form with a field per option,
  the command line to copy, *Run* and *Preview* (`--dry-run`, `--list`,
  `--report-only`), and a live output pane in which questions are
  answered; *Cancel* acts like Ctrl+C. A configuration editor checks
  `mediatools.ini` before saving; a file browser shows logs, reports and
  plans and hands a plan to flatten for an undo. Forms are read from the
  argument parser, so the GUI always offers the same options as the
  command line; commands that may change files ask for a confirmation
  first; the last values per form are kept in `state/gui.json`.
- `mediatools gui --install-desktop` / `--remove-desktop`: entry in the
  application menu (`~/.local/share/applications/mediatools.desktop`).

### Changed
- Test environment: the GUI tests need `python3-tk` and a display;
  `tools/check.sh` starts itself under `xvfb-run` when no display is
  available, and the CI installs `xvfb`.

## [1.2.16] - 2026-11-10

### Added
- Third progress line `space`: GiB read (source of the replaced
  originals), written (their shrunk versions) and freed (the difference),
  for this run and overall. Overall adds the totals of
  `state/shrink_throughput.json` (kept since 1.2.1). `mediatools attach`
  shows the line as well; the end of a run logs both views with the output
  share in percent.

### Changed
- The GiB of the first progress line are labelled `GiB source`. They are
  the volume read and encoded in this run, not the space freed, and start
  at zero after every start, restart or `mediatools reload`.

## [1.2.15] - 2026-11-10

### Added
- `mediatools status`: whether a shrink runs (PID), the release it runs
  with (last `mediatools X (pid N)` line of its own log) and since when,
  the installed release, what to do (`up to date`, `mediatools reload`,
  or stop and restart for releases before 1.2.10), the log path and
  pending reload/stop requests. Exit code 0 while a shrink runs, 1
  otherwise. `mediatools update` prints it after installing.

## [1.2.14] - 2026-11-10

### Fixed
- `mediatools update` no longer stops at a short loss of the connection
  to GitHub (seen as "error connecting to api.github.com" while waiting
  for CI 1/3). Reading `gh` calls are repeated up to five times, 10 s
  apart; an interrupted watch of a CI run is resumed until GitHub reports
  the run as completed. A red run still stops the update at once.
- The failure message of the script named exit code 0 instead of the
  real one (already corrected in 1.2.13; listed for completeness).

### Documentation
- The CI guide is part of the repository: `docs/ci-guide.md` and
  `docs/ci-guide.pdf` (workflow, runners, Python versions, containers,
  `gh` and the GitHub API, branch protection, lane diagrams). It is built
  with the other documents and checked by the quality gates.

## [1.2.13] - 2026-11-10

### Changed
- `mediatools update` announces every run of the quality gates before it
  waits for it: local run of the pre-push hook (branch, Python version)
  and CI run on GitHub (`CI 1/3` ... `CI 3/3`, trigger, commit, what it
  checks, why, URL). A table of all CI runs with their result closes the
  output, also when a step fails.
- CI starts only for pull requests into `main`/`develop` and for release
  tags. The runs on every push to `main` and `develop` are gone: they
  tested trees already tested by the pull request (5 instead of 3 runs per
  hotfix before).
- CI matrix extended by Python 3.14; `actions/setup-python` v5 -> v6.
  Python 3.10 (end of life October 2026) stays as long as
  `requires-python >= 3.10` holds.

### Documentation
- New section "CI runs: which run checks what" in `docs/developer.md`
  with a diagram of the feature, release and hotfix flows.

## [1.2.12] - 2026-11-10

### Changed
- Every encoded output is decoded **completely** before it replaces the
  original (`DecodeCheck.verify`, `ffmpeg -v error -i OUT -f null -` at
  nice 19). A single error line, a non-zero exit, a missing ffmpeg or a
  timeout (`max(600 s, 2 x duration)`) makes the file FAILED and keeps the
  original. Before, only the first 10 s of the output were decoded.
  Measured cost: 4.0 s full decode against 52.3 s encode for a 30 s
  1080p clip (7.7 %; 5.2 % more than the former 10-s check).

## [1.2.11] - 2026-11-10

### Fixed
- Originals restored over their shrunk version (e.g. by a sync from the
  backup disk in the wrong direction) were never encoded again, because
  the database matches by file name. A recorded video that is now at least
  1.2 times as large as every recorded size (`ShrinkDatabase.status` =
  `regrown`) and whose video is not HEVC is planned again; the plan
  summary reports the number. `progress` lists such videos separately
  (`progress_regrown_*.txt`) and adds them to the volume to encode.

## [1.2.10] - 2026-11-09

### Added
- Release switch during a run: `mediatools reload` (also called by
  `mediatools update` after the installation) asks a running shrink to
  continue with the newly installed release. Between two files it checks
  that the release starts (`--version`), closes table and summary and
  replaces itself (`os.execv`, same PID, session, console and log file)
  by the new release with the same options plus `--foreground -y`. The new
  release plans again from databases and caches and continues with the
  files left. A release that does not start, or the same version, is not
  switched to.
- New class `SelfRestart`; `RunControl` restart request, `handover()`;
  `RunLog` can continue an existing log file (hidden option
  `--continue-log`).

### Changed
- Documentation: handbook section "New release during a run", sequence
  diagram of the switch, class diagram; both PDFs rebuilt.

## [1.2.9] - 2026-11-09

### Added
- Failure memory: videos that failed (`FAILED`) or cannot be decoded
  (`BROKEN`) are noted in a new table `failures` of their directory's
  database and left out of later runs while their size is unchanged
  (listed as `FAILED BEFORE`). `--retry-failed` includes them; a
  successful retry deletes the row. The table `files` keeps its meaning.
- ffmpeg's complete message file of a failed encode is kept in
  `logs/ffmpeg/<timestamp>_<name>.ffmpeg.log` (before: only the last 8
  lines in the run log).
- A second `mediatools shrink` is refused while a shrink run is alive
  (exit code 3, hints for `attach` and `stop`).

### Changed
- Stricter validation of an encode: the output must be at least 2 % of the
  input's size and its first 10 s must decode without errors, in addition
  to exit code, video stream and duration. A failed validation keeps the
  original as before.
- `shrinker.py` split: planning in `ShrinkPlanner` (planner.py), the
  crash-safe copy-back in `ReplaceJournal` (journal.py). Behaviour
  unchanged.
- Documentation rebuilt: diagrams (classes, shrink sequence and decision
  diagram) and both PDFs.

## [1.2.8] - 2026-11-09

### Added
- Trial decode before encoding (`DecodeCheck`): the first 10 s of each
  video are decoded without output; 10 or more decoder errors mark the
  video as `BROKEN` (data still encrypted or scrambled although container,
  duration and codec tag look normal). Such a video is not encoded, not
  recorded and stays untouched; the run continues, the summary lists it
  under "not decodable", and the next run checks it again. Before, such
  files were encoded for as long as a good one and the output was grey.

## [1.2.7] - 2026-11-09

### Added
- `mediatools update`: applies delivered hotfix patch archives, replacing
  the per-version `apply-mediatools-X.sh`. The script behind it
  (`apply-release.sh`) ships inside the package. It finds the
  archives in the download folder (newest copy per version), asks up to
  which pending version to apply, applies them in order (hotfix branch,
  pull requests, tags, back-merge), installs the release and tidies the
  download folder.

### Changed
- Result table: minimum width 90 columns (was 102), so it also fits a
  half-width terminal window.
- Documentation rebuilt: all diagrams (new: package `update`; shrink
  sequence and decision diagram with background mode, stop request and
  result table) and both PDFs.

### Fixed
- `apply-release.sh` could delete itself when it was started again by a
  program it ran (the tests in the pre-push hook): its control variables
  are no longer exported, and only the script's own temporary copy is ever
  removed.
- bandit warnings about the wording of `# nosec` comments.

## [1.2.6] - 2026-11-09

### Added
- `shrink` blocks sleep and idle actions itself for the length of the run
  (systemd inhibitor lock via a helper that ends with the run, even after
  `kill -9`); the `systemd-inhibit` wrapper is no longer needed. Without
  systemd-inhibit or permission it warns and runs anyway.
- Framed result table: one row per finished video (end time, size before
  and after, ratio, playing time, time spent, status, path). Long paths
  wrap inside their cell. Written to the terminal and to
  `reports/shrink_results_<ts>.txt` (160 columns, flushed per row).

- `shrink` moves into the background after the confirmation: the prompt
  returns, closing the terminal no longer ends the run.
  `mediatools attach` (alias `front`) shows the log and the progress lines
  of the background run; Ctrl+C leaves the view. `--foreground` keeps the
  run in the terminal.

### Changed
- One class per module also for `PlanEntry` (`flatten/planentry.py`) and
  `ShrinkState` (`shrink/shrinkstate.py`); `FileResult` has its own module.
- ffmpeg command, validation and database record of each file are written
  to the log file only (DEBUG); `--verbose` shows them on the terminal as
  well. Log files now always contain DEBUG details.

## [1.2.5] - 2026-11-09

### Added
- Every log file names the running version and process ID in its second
  line, e.g. `mediatools 1.2.5 (pid 12345)`, so a log shows which release
  produced it.

## [1.2.4] - 2026-11-09

### Changed
- Progress display has two lines: the whole run, and the current file with
  percentage, size, encoded part and remaining time. Both lines are cut to
  the terminal width, so narrow windows no longer produce a new line per
  update.

## [1.2.3] - 2026-11-09

### Added
- `mediatools stop`: asks a running `shrink` from any other terminal to
  finish its current file and end (like the first Ctrl+C, but independent
  of which window has the keyboard focus). Returns at once; exit code 1 and
  no leftover request if no shrink run is active. The run shows
  `STOPPING after this file` on its progress line, also after Ctrl+C.

### Changed
- Planning stores newly probed durations and codecs every 500 files, not
  only at the end of each check, so an interrupted first check keeps its
  work; the progress messages show how many answers came from the cache.

## [1.2.2] - 2026-11-09

### Fixed
- Progress line and time estimate no longer count videos that need no
  encoding: already-HEVC videos are set aside during planning (codec cached
  in `state/shrink_codecs.tsv`), reported separately, recorded after the
  start question, and files that became HEVC during the run (hard links of
  a file shrunk earlier) are removed from the totals. In `--keep-copies`
  mode HEVC videos are no longer recorded either.

## [1.2.1] - 2026-11-09

### Fixed
- Replacement journal is durable: the validated output, the marker file and
  its directory are flushed to disk (`fsync`) before the original is
  overwritten. Before, a power failure during the copy could leave a
  partly overwritten original without a marker.
- Leftover `newShrinkedFiles/` folders of aborted runs are no longer
  deleted during planning; they are listed in the plan summary (folders,
  files, size; each folder with `-v`) and deleted only after the start
  question is confirmed.
- A closed terminal (SIGHUP) aborts the current file cleanly like a second
  Ctrl+C instead of ending the program without clean-up.
- `--threads` now limits the libx265 thread pool as well
  (`-x265-params pools=N`); ffmpeg's `-threads` alone did not, so x265 used
  every CPU. The default is the number of logical CPUs minus one, and
  ffmpeg runs with the lowest CPU priority (`nice -n 19`).

### Added
- Plan summary forecasts the size after shrinking and the saving, from the
  measured output/source ratio of earlier files
  (`state/shrink_throughput.json`, new keys `ratio_src`, `ratio_out`,
  `files`).

## [1.2.0] - 2026-11-08

### Changed
- `install.sh` installs a release tag from GitHub (newest `vX.Y.Z`, or the
  tag given; `--list` shows all) into its own virtual environment
  `$MEDIATOOLS_HOME/venv` and links `~/scripts/mediatools` to it. The
  launcher of 1.1.0, which ran the working files of a clone, is replaced.
- `mediatools --version` names a source checkout ("source checkout PATH,
  not an installed release") instead of showing a bare version number.
- CI runs on pull requests, on pushes to `main` and `develop` and on tags;
  the extra push trigger for work branches (every gate ran twice) is gone.
- Coverage gate raised from 80 % to 90 % (new tests for the disk choice,
  CLI errors and failure paths of sync, removal and encoding).

### Documentation
- Branch protection for `main` and `develop` and a release procedure that
  goes through pull requests (`docs/developer.md`).
- README and handbook: purpose in one minute (problem table, why file
  names are never taken away), warning that `shrink` is lossy, two
  installation options (pipx from GitHub, clone and launcher into
  `~/.local/bin`) with update and removal, `MEDIATOOLS_HOME`, and a
  "First steps" sequence that looks before it changes anything.

### Fixed
- Three stray test log files (`o1`, `o2`, `o3`) committed by mistake are
  removed.
- Shrink databases are matched by file name within their directory
  instead of the stored absolute path. Databases written before the
  collection was moved were not recognised: `progress` reported every
  video as todo, and `shrink` would have encoded processed files again.

### Added
- `shrink`: plan first (report files, volume, estimated time; ask once),
  `--order largest|smallest|path` (default: largest first),
  `--min-seconds S` to leave out short clips, progress line with
  remaining time, measured speed kept in `state/shrink_throughput.json`.
- `shrink`: first Ctrl+C finishes the current file and stops, second
  Ctrl+C aborts it without touching the original; ffmpeg runs in its own
  process group.
- `shrink`: journal marker around the copy-back; an interrupted
  replacement (power failure) is completed by the next run.
- `progress`: "size changed since" category, database rows without a
  matching file, time estimate.
- Privacy gate `tools/privacy_scan.py` in `tools/check.sh`: refuses
  tracked files, paths or commit messages containing locally listed terms;
  locally listed allowed phrases are exempt.
- CI workflow can be started manually (`workflow_dispatch`).

### Added
- `triage`: counts the matching videos first and reports batches, total
  length and an estimated review time before asking to start; durations
  are cached in `state/triage_durations.tsv`; `-y` skips only the start
  question.
- `triage`: a removed video is replaced by an empty placeholder (0 bytes)
  under its original name, so downloaders that skip existing names do not
  fetch it again (`--no-placeholder` to disable); removals are recorded in
  `state/triage_discarded.tsv`.
- `config --set SECTION.KEY=VALUE`: change defaults without an editor;
  comments in the file are kept.
- `[sync] source`: own default source for `sync` (e.g. the home
  directory), independent of `[collection] root`.

### Changed
- `rename-db OLD NEW [PATH]`: both names on the command line, no
  confirmation question; NEW is stored as `[shrink] db_name`.
- `tools/check.sh` stops with an installation hint if ffmpeg, rsync or
  rsnapshot are missing instead of skipping integration tests.
- Wording of the triage instructions: close a window = remove, leave it
  open = keep.
- 0-byte files are ignored by `shrink`, `progress`, `flatten` and `triage`.
- `sync` uses `rsync --min-size=1`, so a placeholder never replaces the
  full file on the backup.

### Fixed
- A path given after options (`rename-db OLD --dry-run PATH`) was rejected
  as "unrecognized argument".

## [1.1.0] - 2026-11-03

First public release.

### Subcommands
- `shrink`: HEVC (libx265) re-encode in place, file name and inode kept,
  validated by exit code, video stream and duration; per-directory SQLite
  database with precedence over the codec check; `--keep-copies` review
  mode.
- `progress`: strictly read-only done/todo report.
- `triage`: short clips in batches, one player per clip, closing a window
  discards the clip together with its `_flat` hard links (trash by default).
- `flatten`: per-unit `_flat` hard-link views, byte-exact name limit
  (`statvfs`), four naming levels, `_index.tsv`, plans with `--undo`,
  `--prune`.
- `sync`: rsync `-aHu --no-inc-recursive` with dry-run summary, disk picker,
  hard-link test, report of target-only files; never deletes.
- `snapshot`: versioned backups with rsnapshot on a removable disk -
  `check`, `adopt` (existing copy becomes the first snapshot without copying
  data, plus permanent `stand0`), `init`, `run` (dry-run probe, space check,
  deletion limit, due-level rotation), `status`, `install-trigger` (systemd
  user unit started by the disk mount).
- `config`: local INI file `mediatools.ini` for all machine-specific paths
  and names; every command falls back to `[collection] root`.
- `rename-db`: one-time renaming of shrink databases and their backups to
  `[shrink] db_name`, never overwrites.

### Quality
- One class per module, Google-style docstrings throughout.
- Quality gates in `tools/check.sh` (pre-push hook and CI): pycodestyle,
  pylint 10.00/10, mypy, bandit, pytest with branch coverage >= 80 % (exact
  comparison) and resource leaks as errors.
- git-flow branching: `main` releases only, `develop` integration,
  `feature/*` via pull requests; CI checks that release tags lie on `main`
  and match `__version__`.
