"""Review window: the converted GIFs that wait for accept, per folder."""
from __future__ import annotations

import os
import threading
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import ttk

from mediatools.core.config import Config
from mediatools.gifs.reviewlist import ReviewFolder, ReviewList
from mediatools.gui.consoleview import ConsoleView
from mediatools.gui.opener import Opener


@dataclass
class ReviewHooks:
    """What the review window asks of the main window and the desktop.

    Attributes:
        counted: Called with the number of waiting GIFs after each load.
        config: Creates a :class:`Config` (read at every load and play).
        opener: Builds the opener of a command (``[review]`` programs, ``xdg-open``).
    """

    counted: Callable[[int], object] = lambda _count: None
    config: Callable[[], Config] = Config
    opener: Callable[[str], Opener] = Opener.from_command


class ReviewPanel:
    """Lists the converted GIFs per folder; play, reject and accept them.

    The list is read from the folder databases in a thread of its own
    (:class:`ReviewList`), with a heartbeat in the summary line; the window
    stays usable meanwhile. *Play GIF* and *Play video* start the programs
    of ``[review]`` (default ``xdg-open`` and ``vlc``), *Play both* starts
    both, *Open folder* the file manager. *Reject*, *Accept folder* and
    *Accept all...* run the command line in the output pane below
    (``mediatools shrink ... --media gif --reject GIF`` / ``--accept``):
    it shows the plan, asks before anything is deleted, refuses while a
    shrink runs, and the list is read again when it ends.

    Attributes:
        frame: Container of the widgets (place it in the parent).
        hooks: Callbacks into the main window and the desktop.
        tree: Folders and their GIFs.
        summary: Text of the summary line.
        message: Result of the last button.
        console: Output pane of the commands.
        folders: The loaded folders by path.
        root: Collection folder of the last load, or an empty text.
        loading: State of a running load (``looked``, ``result``, ``error``), or None.
    """

    def __init__(self, master: tk.Misc, hooks: ReviewHooks | None = None,
                 console: ConsoleView | None = None):
        """Build the window content (the list is not loaded yet).

        Args:
            master: Parent widget.
            hooks: Callbacks; the defaults if None.
            console: Output pane for the commands; a new one below the list if None.
        """
        self.frame = ttk.Frame(master)
        self.hooks = hooks or ReviewHooks()
        self.summary = tk.StringVar(value="not loaded yet")
        self.message = tk.StringVar()
        self.folders: dict[str, ReviewFolder] = {}
        self.root = ""
        self.loading: dict | None = None
        ttk.Label(self.frame, textvariable=self.summary).pack(fill="x")
        body = ttk.Frame(self.frame)
        body.pack(fill="both", expand=True, pady=4)
        self.tree = ttk.Treeview(body, columns=("gifs", "gif", "video", "accept"), selectmode="extended")
        for column, text, width in (("#0", "folder / file", 520), ("gifs", "GIFs", 70),
                                    ("gif", "GIF", 100), ("video", "video", 100),
                                    ("accept", "at accept", 90)):
            self.tree.heading(column, text=text)
            self.tree.column(column, width=width, stretch=column == "#0",
                             anchor="w" if column in ("#0", "accept") else "e")
        scroll = ttk.Scrollbar(body, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        for row in ((("Play GIF", self.play_gif), ("Play video", self.play_video),
                     ("Play both", self.play_both), ("Open folder", self.open_folder),
                     ("Reload", self.start_load)),
                    (("Reject", self.reject), ("Accept folder", self.accept_folder),
                     ("Accept all...", self.accept_all))):
            strip = ttk.Frame(self.frame)
            strip.pack(fill="x", pady=(0, 4))
            for text, command in row:
                ttk.Button(strip, text=text, command=command,
                           style="Accent.TButton" if text == "Accept all..." else "TButton"
                           ).pack(side="left", padx=(0, 4))
        ttk.Label(self.frame, textvariable=self.message).pack(fill="x")
        self.console = console or ConsoleView(self.frame, on_finish=self.finished, height=8)
        if console is None:
            self.console.frame.pack(fill="both", expand=True)

    # -- loading -----------------------------------------------------------
    def finished(self, code: int) -> None:
        """Read the list again after a command of the window.

        Args:
            code: Exit code of the command; the list shows the result either way.
        """
        del code
        self.start_load()

    def start_load(self) -> bool:
        """Read the list again in a thread of its own.

        Returns:
            False if a load is already running or no collection folder is set.
        """
        if self.loading is not None:
            return False
        config = self.hooks.config()
        root = config.path_value("collection", "root")
        if not root or not os.path.isdir(root):
            self.summary.set("[collection] root is not set or missing - set it in Maintenance > Settings...")
            return False
        state: dict = {"looked": 0, "result": None, "error": "", "left": 0}
        self.loading = state
        listing = ReviewList(root, config.db_name())

        def work() -> None:
            """Load the list (thread); the result is taken over by :meth:`poll_load`."""
            try:
                state["result"] = listing.load(lambda looked: state.__setitem__("looked", looked))
                state["left"] = listing.left_alone
            except (OSError, ValueError) as error:          # sqlite3.Error is a subclass of neither
                state["error"] = str(error)
            except Exception as error:                      # pylint: disable=broad-exception-caught
                state["error"] = f"{type(error).__name__}: {error}"
            finally:
                state["done"] = True

        self.root = root
        self.summary.set("looking for waiting GIFs ...")
        threading.Thread(target=work, daemon=True).start()
        self.frame.after(200, self.poll_load)
        return True

    def poll_load(self) -> None:
        """Show the heartbeat of a running load, or its result."""
        state = self.loading
        if state is None:
            return
        if not state.get("done"):
            self.summary.set(f"looking for waiting GIFs ... {state['looked']} folder(s) so far")
            self.frame.after(200, self.poll_load)
            return
        self.loading = None
        if state["error"]:
            self.summary.set("cannot read the list: " + state["error"])
            return
        self.show(state["result"] or [], state["left"])

    def show(self, folders: list[ReviewFolder], left_alone: int = 0) -> int:
        """Fill the list.

        Args:
            folders: Folders with waiting GIFs.
            left_alone: Converted GIFs in folders that ``--accept`` leaves alone.

        Returns:
            Number of waiting GIFs.
        """
        self.tree.delete(*self.tree.get_children())
        self.folders = {folder.path: folder for folder in folders}
        for folder in folders:
            shown = os.path.relpath(folder.path, self.root) if self.root else folder.path
            self.tree.insert("", "end", iid="d:" + folder.path, text=shown,
                             values=(len(folder.files), self.size(folder.size),
                                     self.size(folder.video_size), folder.action))
            for item in folder.files:
                self.tree.insert("d:" + folder.path, "end", iid="f:" + item.gif,
                                 text=os.path.basename(item.gif),
                                 values=("", self.size(item.size), self.size(item.video_size), ""))
        count = sum(len(folder.files) for folder in folders)
        size = sum(folder.size for folder in folders)
        video = sum(folder.video_size for folder in folders)
        self.summary.set(f"waiting: {count} GIF(s) in {len(folders)} folder(s) · "
                         f"{self.size(size)} -> {self.size(video)}"
                         + (f" · {left_alone} more in downloader folders that accept leaves alone"
                            if left_alone else ""))
        self.hooks.counted(count)
        return count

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

    def selected_folder(self) -> str | None:
        """Return the folder of the first selected row.

        Returns:
            Folder path, or None without a selection.
        """
        for iid in self.tree.selection():
            return iid[2:] if iid.startswith("d:") else os.path.dirname(iid[2:])
        return None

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
        if not files:
            self.message.set("select one or more GIFs (open a folder with the arrow)")
            return []
        opener = self.hooks.opener(self.hooks.config().get("review", key) or fallback)
        texts = []
        for gif in files:
            folder = self.folders.get(os.path.dirname(gif))
            item = next((i for i in folder.files if i.gif == gif), None) if folder else None
            if item is not None:
                texts.append(opener.open(item.gif if kind == "gif" else item.video))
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

    def reject(self) -> bool:
        """Run ``shrink --media gif --reject`` for the selected GIFs.

        Returns:
            True if the command was started.
        """
        files = self.selected_files()
        if not files:
            self.message.set("select the GIFs to reject (file rows)")
            return False
        args = ["shrink", "--media", "gif"]
        for gif in files:
            args += ["--reject", gif]
        return self.console.run(args, f"mediatools shrink --media gif --reject ({len(files)} GIF(s))")

    def accept_folder(self) -> bool:
        """Run ``shrink FOLDER --media gif --accept`` for the folder of the selection.

        Returns:
            True if the command was started.
        """
        folder = self.selected_folder()
        if folder is None:
            self.message.set("select a folder")
            return False
        return self.console.run(["shrink", folder, "--media", "gif", "--accept"],
                                "mediatools shrink <folder> --media gif --accept")

    def accept_all(self) -> bool:
        """Run ``shrink ROOT --media gif --accept`` for the whole collection.

        Returns:
            True if the command was started.
        """
        if not self.root:
            self.message.set("load the list first")
            return False
        return self.console.run(["shrink", self.root, "--media", "gif", "--accept"],
                                "mediatools shrink <collection> --media gif --accept")
