"""Review window: the shrink jobs and the converted GIFs each one left for accept."""
from __future__ import annotations

import functools
import os
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk

from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.gifs.reviewjobs import JobResults, ReviewJobs
from mediatools.gifs.reviewlist import ReviewFolder
from mediatools.gui.consoleview import ConsoleView
from mediatools.gui.opener import Opener
from mediatools.shrink.jobspec import JobSpec


@dataclass
class ReviewHooks:
    """What the review window asks of the main window and the desktop.

    Attributes:
        counted: Called with the number of waiting GIFs of all jobs after each load.
        config: Creates a :class:`Config` (read at every load and play).
        opener: Builds the opener of a command (``[review]`` programs, ``xdg-open``).
        jobs: Creates the reader of the jobs and their results (database file name).
    """

    counted: Callable[[int], object] = lambda _count: None
    config: Callable[[], Config] = Config
    opener: Callable[[str], Opener] = Opener.from_command
    jobs: Callable[[str], ReviewJobs] = ReviewJobs


class ReviewPanel:  # pylint: disable=too-many-instance-attributes,too-many-public-methods
    """Lists every shrink job; shows the waiting GIFs of the chosen one.

    Left: all remembered shrink jobs, the most recently active first, with
    the number of waiting GIFs. A job without waiting GIFs, a video job and
    a job whose folder is gone are grey and cannot be chosen. The newest job
    with waiting GIFs is chosen at first. Right: the waiting GIFs of the
    chosen job - its root and its smallest GIF size - per folder; a click on
    a column heading sorts the folders by it. The jobs are read in a thread
    of its own (:class:`ReviewJobs`) with a heartbeat in the summary line.

    Below the lists a text says what the chosen job does and what it did
    so far (its GIF names by status); a grey job can be chosen to read it
    (since 1.28.5).

    *Play GIF* and *Play video* start the programs of ``[review]``
    (default ``xdg-open`` and ``vlc``), *Play both* starts both, *Open
    folder* the file manager. Accept and Reject each act on three sets
    (since 1.28.5): *selected* - the selected GIFs plus every GIF of a
    selected folder row; *folder* - the GIFs of the folder row of the
    selection (that folder only, not its subfolders); *job* - every GIF of
    the job. They run the command line in the output pane below
    (``mediatools shrink <job folder> --media gif`` with ``--accept-gif GIF``
    ..., ``--accept``, ``--reject GIF`` ... or ``--reject-all``, and the
    job's ``--min-size``): it shows the plan with everything that will not
    happen and why, asks before anything is deleted, refuses while a
    shrink runs, and the jobs are read again when it ends.

    Attributes:
        frame: Container of the widgets (place it in the parent).
        hooks: Callbacks into the main window and the desktop.
        joblist: The jobs.
        tree: Folders and GIFs of the chosen job.
        summary: Text of the summary line.
        message: Result of the last button.
        console: Output pane of the commands.
        results: The jobs and their results by job key, in list order.
        chosen: Key of the chosen job, or an empty text.
        loading: State of a running load (``looked``, ``done``, ``error``), or None.
        order: Column the folders are sorted by, and whether descending.
    """

    ARGV_LIMIT = 1_000_000
    """Most bytes of GIF paths passed on one command line (Linux allows about 2 MB)."""

    REJECTED = "rejected - finish with Reject"
    """Text in *at accept* of a GIF whose data is rejected under another name."""

    def __init__(self, master: tk.Misc, hooks: ReviewHooks | None = None,
                 console: ConsoleView | None = None):
        """Build the window content (the jobs are not read yet).

        Args:
            master: Parent widget.
            hooks: Callbacks; the defaults if None.
            console: Output pane for the commands; a new one below the lists if None.
        """
        self.frame = ttk.Frame(master)
        self.hooks = hooks or ReviewHooks()
        self.summary = tk.StringVar(value="not loaded yet")
        self.message = tk.StringVar()
        self.about = tk.StringVar(value="")
        self.results: dict[str, JobResults] = {}
        self.chosen = ""
        self.loading: dict | None = None
        self.order = ("#0", False)
        ttk.Label(self.frame, textvariable=self.summary).pack(fill="x")
        panes = ttk.PanedWindow(self.frame, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=4)
        self.joblist = self._joblist(panes)
        self.tree = self._resulttree(panes)
        about = ttk.Label(self.frame, textvariable=self.about, justify="left", wraplength=900)
        about.pack(fill="x", pady=(0, 4))
        about.bind("<Configure>", lambda event: about.configure(wraplength=max(300, event.width - 8)))
        for row in ((("Play GIF", self.play_gif), ("Play video", self.play_video),
                     ("Play both", self.play_both), ("Open folder", self.open_folder),
                     ("Reload", self.start_load)),
                    (("Accept selected", self.accept_selected), ("Accept folder", self.accept_folder),
                     ("Accept job...", self.accept_job)),
                    (("Reject selected", self.reject), ("Reject folder", self.reject_folder),
                     ("Reject job...", self.reject_job))):
            strip = ttk.Frame(self.frame)
            strip.pack(fill="x", pady=(0, 4))
            for text, command in row:
                ttk.Button(strip, text=text, command=command,
                           style="Accent.TButton" if text == "Accept job..." else "TButton"
                           ).pack(side="left", padx=(0, 4))
        ttk.Label(self.frame, textvariable=self.message).pack(fill="x")
        self.console = console or ConsoleView(self.frame, on_finish=self.finished, height=8)
        if console is None:
            self.console.frame.pack(fill="both", expand=True)

    def _joblist(self, panes: ttk.PanedWindow) -> ttk.Treeview:
        """Build the list of the jobs.

        Args:
            panes: Parent.

        Returns:
            The list.
        """
        box = ttk.Frame(panes)
        jobs = ttk.Treeview(box, columns=("last", "kind", "waiting"), selectmode="browse", height=8)
        for column, text, width in (("#0", "job folder", 300), ("last", "last run", 130),
                                    ("kind", "kind", 60), ("waiting", "waiting", 90)):
            jobs.heading(column, text=text)
            jobs.column(column, width=width, minwidth=40, stretch=False,
                        anchor="e" if column == "waiting" else "w")
        jobs.tag_configure("off", foreground=ttk.Style().lookup("Hint.TLabel", "foreground") or "grey")
        jobs.bind("<<TreeviewSelect>>", lambda _event: self.choose())
        self._scrolled(box, jobs)
        panes.add(box, weight=2)
        return jobs

    @staticmethod
    def _scrolled(box: ttk.Frame, tree: ttk.Treeview) -> None:
        """Place a list with a vertical and a horizontal scroll bar.

        Every column keeps the width it is dragged to (no column stretches
        to fill the rest - that made the first column impossible to narrow
        and squeezed the others, fixed in 1.28.2); a wider content scrolls
        sideways.

        Args:
            box: Frame of the list.
            tree: The list (a child of ``box``).
        """
        down = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        across = ttk.Scrollbar(box, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=down.set, xscrollcommand=across.set)
        tree.grid(row=0, column=0, sticky="nsew")
        down.grid(row=0, column=1, sticky="ns")
        across.grid(row=1, column=0, sticky="we")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)

    def _resulttree(self, panes: ttk.PanedWindow) -> ttk.Treeview:
        """Build the list of the waiting GIFs.

        Args:
            panes: Parent.

        Returns:
            The list.
        """
        box = ttk.Frame(panes)
        tree = ttk.Treeview(box, columns=("gifs", "gif", "video", "accept"), selectmode="extended")
        for column, text, width in (("#0", "folder / file", 420), ("gifs", "GIFs", 70),
                                    ("gif", "GIF", 100), ("video", "video", 100),
                                    ("accept", "at accept", 90)):
            tree.heading(column, text=text, command=functools.partial(self.sort, column))
            tree.column(column, width=width, minwidth=40, stretch=False,
                        anchor="w" if column in ("#0", "accept") else "e")
        self._scrolled(box, tree)
        panes.add(box, weight=5)
        return tree

    # -- loading -----------------------------------------------------------
    def finished(self, code: int) -> None:
        """Read the jobs again after a command of the window.

        Args:
            code: Exit code of the command; the list shows the result either way.
        """
        del code
        self.start_load()

    def start_load(self) -> bool:
        """List the jobs and read their waiting GIFs in a thread of its own.

        Returns:
            False if a load is already running.
        """
        if self.loading is not None:
            return False
        reader = self.hooks.jobs(self.hooks.config().db_name())
        items = reader.jobs()
        self.results = {item.entry.spec.key: item for item in items}
        self.show_jobs(final=False)
        state: dict = {"looked": 0, "done": False, "error": ""}
        self.loading = state

        def work() -> None:
            """Read every GIF job (thread); :meth:`poll_load` shows the result."""
            try:
                for item in items:
                    reader.load(item, lambda looked: state.__setitem__("looked", looked))
            except OSError as error:
                state["error"] = str(error)
            except Exception as error:                      # pylint: disable=broad-exception-caught
                state["error"] = f"{type(error).__name__}: {error}"
            finally:
                state["done"] = True

        self.summary.set("looking for waiting GIFs ...")
        threading.Thread(target=work, daemon=True).start()
        self.frame.after(200, self.poll_load)
        return True

    def poll_load(self) -> None:
        """Show the heartbeat of a running load, or its result."""
        state = self.loading
        if state is None:
            return
        if not state["done"]:
            self.summary.set(f"looking for waiting GIFs ... {state['looked']} folder(s) so far")
            self.frame.after(200, self.poll_load)
            return
        self.loading = None
        if state["error"]:
            self.summary.set("cannot read the results: " + state["error"])
            return
        self.show_jobs(final=True)

    def show_jobs(self, final: bool) -> int:
        """Fill the job list; after the load choose a job and report the count.

        Args:
            final: True once every job was read.

        Returns:
            Number of waiting GIFs of all jobs (each GIF once).
        """
        self.joblist.delete(*self.joblist.get_children())
        for key, item in self.results.items():
            waiting = item.note or (str(item.waiting) if final else "...")
            self.joblist.insert("", "end", iid=key, text=item.entry.spec.root,
                                values=(item.entry.last, "GIF" if item.gif else "video", waiting),
                                tags=() if item.reviewable or not final else ("off",))
        if not final:
            return 0
        total = ReviewJobs.total(list(self.results.values()))
        self.hooks.counted(total)
        jobs = sum(1 for item in self.results.values() if item.reviewable)
        report = DataDir().file("reports", "review-unreadable", ".txt")
        unreadable = ReviewJobs.report(list(self.results.values()), report)
        self.summary.set(f"{total} GIF(s) wait for review in {jobs} job(s)"
                         + (f" · {unreadable} folder database(s) could not be read - list: {report}"
                            if unreadable else ""))
        keep = self.chosen if self.chosen in self.results and self.results[self.chosen].reviewable else ""
        first = keep or next((key for key, item in self.results.items() if item.reviewable), "")
        self.chosen = first
        if first:
            self.joblist.selection_set(first)
            self.choose(first)
        else:
            self.about.set("")
            self.show([])
        return total

    def choose(self, key: str | None = None) -> bool:
        """Show the waiting GIFs of a job.

        Args:
            key: Job key; the selected one if None.

        Returns:
            False if the job cannot be reviewed (grey).
        """
        if key is None:
            selection = self.joblist.selection()
            key = selection[0] if selection else ""
        item = self.results.get(key)
        if item is None:
            return False
        self.about.set(item.describe())
        if not item.reviewable:
            self.chosen = key
            self.show([])
            self.message.set(f"nothing to review in this job ({item.note or 'no waiting GIFs'}) - "
                             "see the text above")
            return False
        self.chosen = key
        self.show(item.folders, item.left_alone)
        return True

    def job(self) -> JobResults | None:
        """Return the chosen job.

        Returns:
            The job, or None.
        """
        return self.results.get(self.chosen)

    def show(self, folders: list[ReviewFolder], left_alone: int = 0) -> int:
        """Fill the list of the waiting GIFs of the chosen job.

        Args:
            folders: Folders with waiting GIFs.
            left_alone: Converted GIFs in folders that ``--accept`` leaves alone.

        Returns:
            Number of waiting GIFs shown.
        """
        self.tree.delete(*self.tree.get_children())
        job = self.job()
        root = job.entry.spec.root if job else ""
        for folder in self.sorted(folders):
            shown = os.path.relpath(folder.path, root) if root else folder.path
            if shown == ".":
                shown = f"{os.path.basename(folder.path) or folder.path}  (job folder)"
            self.tree.insert("", "end", iid="d:" + folder.path, text=shown,
                             values=(len(folder.waiting), self.size(folder.size),
                                     self.size(folder.video_size), folder.action))
            for item in folder.files:
                self.tree.insert("d:" + folder.path, "end", iid="f:" + item.gif,
                                 text=os.path.basename(item.gif),
                                 values=("", self.size(item.size), self.size(item.video_size),
                                         self.REJECTED if item.rejected else ""))
        count = sum(len(folder.waiting) for folder in folders)
        unfinished = sum(len(folder.files) - len(folder.waiting) for folder in folders)
        if job is not None:
            self.message.set(f"{count} GIF(s) in {len(folders)} folder(s) · "
                             f"{self.size(sum(f.size for f in folders))} -> "
                             f"{self.size(sum(f.video_size for f in folders))}"
                             + (f" · {left_alone} more in downloader folders that accept leaves alone"
                                if left_alone else "")
                             + (f" · {unfinished} rejected only in part - select them and press Reject"
                                if unfinished else ""))
        return count

    def sorted(self, folders: list[ReviewFolder]) -> list[ReviewFolder]:
        """Sort the folders by the chosen column.

        Args:
            folders: Folders.

        Returns:
            The folders in the order of :attr:`order`.
        """
        column, descending = self.order
        keys: dict[str, Callable[[ReviewFolder], object]] = {
            "#0": lambda f: f.path, "gifs": lambda f: len(f.files), "gif": lambda f: f.size,
            "video": lambda f: f.video_size, "accept": lambda f: (f.action, f.path)}
        return sorted(folders, key=keys[column], reverse=descending)  # type: ignore[arg-type]

    def sort(self, column: str) -> str:
        """Sort the folders by a column; a second click turns the order round.

        Args:
            column: Column name (``#0`` for the folder).

        Returns:
            The column.
        """
        current, descending = self.order
        self.order = (column, not descending if current == column else column != "#0")
        job = self.job()
        self.show(job.folders if job else [], job.left_alone if job else 0)
        return column

    @staticmethod
    def size(value: int) -> str:
        """Format a size.

        Args:
            value: Bytes.

        Returns:
            MB below one GB, else GB.
        """
        return f"{value / 1e6:.1f} MB" if value < 1e9 else f"{value / 1e9:.1f} GB"

    # -- selection ---------------------------------------------------------
    def selected_files(self) -> list[str]:
        """Return the selected GIFs (file rows only).

        Returns:
            GIF paths.
        """
        return [iid[2:] for iid in self.tree.selection() if iid.startswith("f:")]

    def folder_files(self, path: str) -> list[str]:
        """Return every GIF the list shows in one folder row.

        Args:
            path: The folder.

        Returns:
            GIF paths (waiting and rejected in part).
        """
        job = self.job()
        for folder in job.folders if job else []:
            if folder.path == path:
                return [item.gif for item in folder.files]
        return []

    def selected_set(self) -> list[str]:
        """Return the selected GIFs plus every GIF of a selected folder row.

        Returns:
            GIF paths, each once, in list order.
        """
        result: list[str] = []
        for iid in self.tree.selection():
            for gif in self.folder_files(iid[2:]) if iid.startswith("d:") else [iid[2:]]:
                if gif not in result:
                    result.append(gif)
        return result

    def selected_folder(self) -> str | None:
        """Return the folder of the first selected row.

        Returns:
            Folder path, or None without a selection.
        """
        for iid in self.tree.selection():
            return iid[2:] if iid.startswith("d:") else os.path.dirname(iid[2:])
        return None

    def filters(self) -> list[str]:
        """Return the job's smallest GIF size as an option.

        Returns:
            ``["--min-size", size]``, or nothing for a job without it.
        """
        job = self.job()
        if job is None or not job.entry.spec.min_size:
            return []
        return ["--min-size", JobSpec.size_text(job.entry.spec.min_size)]

    # -- buttons -----------------------------------------------------------
    def _play(self, key: str, fallback: str, kind: str) -> list[str]:
        """Open the selected GIFs or their videos with a ``[review]`` program.

        Args:
            key: ``gif_viewer`` or ``video_player``.
            fallback: Program if the key is empty.
            kind: ``gif`` or ``video``.

        Returns:
            Messages of the opener.
        """
        files = self.selected_files()
        job = self.job()
        if not files or job is None:
            self.message.set("select one or more GIFs (open a folder with the arrow)")
            return []
        opener = self.hooks.opener(self.hooks.config().get("review", key) or fallback)
        known = {item.gif: item for folder in job.folders for item in folder.files}
        texts = [opener.open(known[gif].gif if kind == "gif" else known[gif].video)
                 for gif in files if gif in known]
        self.message.set(texts[-1] if texts else "")
        return texts

    def play_gif(self) -> list[str]:
        """Play the selected GIFs with ``[review] gif_viewer``.

        Returns:
            Messages of the opener.
        """
        return self._play("gif_viewer", "xdg-open", "gif")

    def play_video(self) -> list[str]:
        """Play the videos of the selected GIFs with ``[review] video_player``.

        Returns:
            Messages of the opener.
        """
        return self._play("video_player", "vlc", "video")

    def play_both(self) -> list[str]:
        """Play GIF and video of the selected GIFs side by side.

        Returns:
            Messages of the openers.
        """
        return self.play_gif() + self.play_video()

    def open_folder(self) -> str:
        """Open the folder of the selection in the file manager.

        Returns:
            Message of the opener.
        """
        folder = self.selected_folder()
        text = self.hooks.opener("xdg-open").open(folder) if folder else "select a folder or a GIF"
        self.message.set(text)
        return text

    def _run_gifs(self, option: str, files: list[str], what: str) -> bool:
        """Run accept or reject for some GIFs of the chosen job.

        Args:
            option: ``--accept-gif`` or ``--reject``.
            files: GIF paths.
            what: Words for the output pane, e.g. ``3 selected GIF(s)``.

        Returns:
            True if the command was started.
        """
        job = self.job()
        if job is None or not files:
            self.message.set("select GIFs or a folder row first")
            return False
        if sum(len(os.fsencode(gif)) + len(option) + 2 for gif in files) > self.ARGV_LIMIT:
            self.message.set(f"{len(files)} GIFs are too many for one command line - use the button for the job")
            return False
        args = ["shrink", job.entry.spec.root, "--media", "gif", *self.filters()]
        for gif in files:
            args += [option, gif]
        return self.console.run(args, f"mediatools shrink <job folder> --media gif {option} ({what})")

    def reject(self) -> bool:
        """*Reject selected*: ``--reject`` for the selected GIFs and the GIFs of selected folder rows.

        Returns:
            True if the command was started.
        """
        files = self.selected_set()
        return self._run_gifs("--reject", files, f"{len(files)} selected GIF(s)")

    def reject_folder(self) -> bool:
        """*Reject folder*: ``--reject`` for every GIF of the folder row of the selection.

        Returns:
            True if the command was started.
        """
        folder = self.selected_folder()
        files = self.folder_files(folder) if folder else []
        return self._run_gifs("--reject", files, f"{len(files)} GIF(s) of one folder")

    def reject_job(self) -> bool:
        """*Reject job...*: ``--reject-all`` with the job's root and ``--min-size``.

        Returns:
            True if the command was started.
        """
        job = self.job()
        if job is None or not job.reviewable:
            self.message.set("choose a job with waiting GIFs first")
            return False
        return self.console.run(["shrink", job.entry.spec.root, "--media", "gif", "--reject-all",
                                 *self.filters()], "mediatools shrink <job folder> --media gif --reject-all")

    def accept_selected(self) -> bool:
        """*Accept selected*: ``--accept-gif`` for the selected GIFs and the GIFs of selected folder rows.

        Returns:
            True if the command was started.
        """
        files = self.selected_set()
        return self._run_gifs("--accept-gif", files, f"{len(files)} selected GIF(s)")

    def accept_folder(self) -> bool:
        """*Accept folder*: ``--accept-gif`` for every GIF of the folder row of the selection.

        Only that folder, not its subfolders (they are rows of their own;
        before 1.28.5 the folder was passed as PATH and its subfolders went
        with it).

        Returns:
            True if the command was started.
        """
        folder = self.selected_folder()
        files = self.folder_files(folder) if folder else []
        return self._run_gifs("--accept-gif", files, f"{len(files)} GIF(s) of one folder")

    def accept_job(self) -> bool:
        """Run ``shrink ROOT --media gif --accept`` (with its ``--min-size``) for the chosen job.

        Returns:
            True if the command was started.
        """
        job = self.job()
        if job is None or not job.reviewable:
            self.message.set("choose a job with waiting GIFs first")
            return False
        return self.console.run(["shrink", job.entry.spec.root, "--media", "gif", "--accept",
                                 *self.filters()], "mediatools shrink <job folder> --media gif --accept")
