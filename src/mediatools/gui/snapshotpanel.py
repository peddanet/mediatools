"""Snapshot window: the states on the backup disk, a new run, open and restore."""
from __future__ import annotations

import os
import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import filedialog, ttk

from mediatools.core.config import Config
from mediatools.gui.consoleview import ConsoleView
from mediatools.gui.opener import Opener
from mediatools.snapshot.entry import SnapshotEntry
from mediatools.snapshot.listing import SnapshotListing
from mediatools.snapshot.settings import SnapshotSettings


@dataclass
class SnapshotHooks:
    """What the snapshot window asks of the configuration and the desktop.

    Attributes:
        settings: Reads the ``[snapshot]`` settings (raises SystemExit with
            an explanation if they are incomplete).
        opener: Opens a folder in the file manager.
        pick_folder: Lets the user choose a folder (initial folder, title) -> path or "".
    """

    settings: Callable[[], SnapshotSettings] = lambda: SnapshotSettings.from_config(Config())
    opener: Callable[[], Opener] = Opener
    pick_folder: Callable[[str, str], str] = \
        lambda initial, title: filedialog.askdirectory(initialdir=initial, title=title) or ""


class SnapshotPanel:  # pylint: disable=too-many-instance-attributes
    """Lists the base and the snapshots and runs the snapshot commands.

    The list is read in the GUI process (a directory listing of the
    snapshot root, read-only) when the window opens, on *Refresh* and
    after every command. Every action is a command line in the output
    pane below; its questions (deletion limit, base that differs, removing
    files on restore) appear as dialogs:

    * *Run snapshot* - ``snapshot run`` (``--dry-run``: probe only);
    * *Check* - ``snapshot check``;
    * *Set base...* - ``snapshot base FOLDER`` for a folder on the disk;
    * *Open* - the selected state in the file manager (only to look);
    * *Restore* - ``snapshot restore STATE [PATH]`` with ``--dry-run``,
      ``--update``, ``--delete`` and ``--target`` from the check boxes.

    Attributes:
        frame: Container of the widgets (place it in the parent).
        hooks: Callbacks into the configuration and the desktop.
        status: Text of the line above the list.
        tree: The states, newest first, the base last.
        entries: The listed states by name.
        dry_run, part, restore_dry, update, delete, elsewhere, target: Form values.
        message: Result of the last button without a command.
        console: Output pane of the commands.
    """

    RESTORE_FOLDER = os.path.join("~", "Downloads", "restored")
    """Default target of *Restore to another folder* (below it a folder per state)."""

    def __init__(self, master: tk.Misc, hooks: SnapshotHooks | None = None,
                 console: ConsoleView | None = None):
        """Build the widgets.

        Args:
            master: Parent widget.
            hooks: Callbacks; the defaults if None.
            console: Output pane; a new one if None.
        """
        self.hooks = hooks or SnapshotHooks()
        self.frame = ttk.Frame(master)
        self.entries: dict[str, SnapshotEntry] = {}
        line = ttk.Frame(self.frame)
        line.pack(fill="x")
        self.status = tk.StringVar(value="")
        ttk.Label(line, textvariable=self.status, wraplength=900, justify="left").pack(side="left")
        ttk.Button(line, text="Refresh", command=self.load).pack(side="right")
        self.tree = ttk.Treeview(self.frame, columns=("kind", "when", "path"), height=6,
                                 selectmode="browse")
        for column, title, width in (("#0", "State", 120), ("kind", "Kind", 200),
                                     ("when", "Time", 140), ("path", "Folder", 480)):
            self.tree.heading(column, text=title, anchor="w")
            self.tree.column(column, width=width, stretch=column == "path", anchor="w")
        self.tree.pack(fill="x", pady=4)
        self.tree.bind("<Double-1>", lambda _event: self.open_selected())
        self.dry_run = tk.BooleanVar(value=False)
        self.part = tk.StringVar(value="")
        self.restore_dry = tk.BooleanVar(value=True)
        self.update = tk.BooleanVar(value=True)
        self.delete = tk.BooleanVar(value=False)
        self.elsewhere = tk.BooleanVar(value=True)
        self.target = tk.StringVar(value=self.RESTORE_FOLDER)
        self.message = tk.StringVar(value="")
        self._actions()
        self._restore_form()
        ttk.Label(self.frame, textvariable=self.message).pack(fill="x")
        if console is None:
            console = ConsoleView(self.frame, on_finish=lambda _code: self.load(), height=8)
            console.frame.pack(fill="both", expand=True)
        self.console = console

    def _actions(self) -> None:
        """Build the row of the snapshot run."""
        row = ttk.LabelFrame(self.frame, text="Back up (source -> disk)", padding=6)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Run snapshot", style="Accent.TButton",
                   command=self.run_snapshot).pack(side="left")
        ttk.Checkbutton(row, text="dry run (probe only)", variable=self.dry_run).pack(side="left", padx=6)
        ttk.Button(row, text="Check", command=self.check).pack(side="left")
        ttk.Button(row, text="Set base...", command=self.set_base).pack(side="left", padx=6)
        ttk.Button(row, text="Open", command=self.open_selected).pack(side="right")

    def _restore_form(self) -> None:
        """Build the restore form."""
        box = ttk.LabelFrame(self.frame, text="Restore (selected state -> computer)", padding=6)
        box.pack(fill="x", pady=4)
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Label(row, text="Path inside the source (empty: all):").pack(side="left")
        ttk.Entry(row, textvariable=self.part).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Choose...", command=self.choose_part).pack(side="left")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=4)
        for text, variable in (("dry run", self.restore_dry),
                               ("keep newer files (-u)", self.update),
                               ("remove what the state lacks (--delete, asks first)", self.delete)):
            ttk.Checkbutton(row, text=text, variable=variable).pack(side="left", padx=(0, 10))
        row = ttk.Frame(box)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="to another folder:", variable=self.elsewhere).pack(side="left")
        ttk.Entry(row, textvariable=self.target).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="Restore", command=self.restore).pack(side="right")

    # -- list ------------------------------------------------------------
    def load(self) -> None:
        """Read the settings and the states on the disk again."""
        self.tree.delete(*self.tree.get_children())
        self.entries = {}
        try:
            settings = self.hooks.settings()
        except SystemExit as error:
            self.status.set(f"{error}\nSet the values in Maintenance > Settings > Snapshot.")
            return
        mounted = os.path.isdir(settings.root)
        self.status.set(f"source {settings.source} | disk {settings.disk} "
                        f"({'snapshot root found' if mounted else 'not attached or no snapshot root'})"
                        f" | base {settings.base or 'none'}")
        kinds = {"base": "permanent base", "snapshot": "snapshot", "sync": "newest run, not rotated"}
        for entry in SnapshotListing(settings).entries():
            self.entries[entry.name] = entry
            self.tree.insert("", "end", iid=entry.name, text=entry.name,
                             values=(kinds[entry.kind], entry.when.strftime("%Y-%m-%d %H:%M"), entry.path))
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children[0])

    def selected(self) -> SnapshotEntry | None:
        """Return the selected state.

        Returns:
            The entry, or None (and a message) if nothing is selected.
        """
        chosen = self.tree.selection()
        if not chosen:
            self.message.set("select a state in the list first")
            return None
        return self.entries.get(chosen[0])

    # -- commands --------------------------------------------------------
    def run_snapshot(self) -> bool:
        """Start ``snapshot run`` in the output pane.

        Returns:
            False if a command of the pane still runs.
        """
        args = ["snapshot", "run"] + (["--dry-run"] if self.dry_run.get() else [])
        return self.console.run(args, "mediatools " + " ".join(args))

    def check(self) -> bool:
        """Start ``snapshot check``.

        Returns:
            False if a command of the pane still runs.
        """
        return self.console.run(["snapshot", "check"], "mediatools snapshot check")

    def set_base(self) -> bool:
        """Choose a folder on the disk and start ``snapshot base FOLDER``.

        Returns:
            False if no folder was chosen or a command still runs.
        """
        try:
            disk = self.hooks.settings().disk
        except SystemExit as error:
            self.message.set(str(error).splitlines()[0])
            return False
        folder = self.hooks.pick_folder(disk, "Copy of the source on the backup disk")
        if not folder:
            return False
        return self.console.run(["snapshot", "base", folder], f"mediatools snapshot base {folder}")

    def open_selected(self) -> str:
        """Open the selected state in the file manager.

        Returns:
            Message shown below the forms.
        """
        entry = self.selected()
        if entry is None:
            return ""
        text = self.hooks.opener().open(entry.path)
        self.message.set(text)
        return text

    def choose_part(self) -> str:
        """Pick a folder inside the selected state as path to restore.

        Returns:
            The relative path set in the form, or an empty text.
        """
        entry = self.selected()
        if entry is None:
            return ""
        folder = self.hooks.pick_folder(entry.path, f"Folder inside {entry.name}")
        if not folder:
            return ""
        relative = os.path.relpath(os.path.realpath(folder), os.path.realpath(entry.path))
        if relative.startswith(".."):
            self.message.set("that folder is not inside the selected state")
            return ""
        relative = "" if relative == "." else relative
        self.part.set(relative)
        return relative

    def restore_args(self, entry: SnapshotEntry) -> list[str]:
        """Build the arguments of ``snapshot restore`` from the form.

        Args:
            entry: State to restore from.

        Returns:
            Words after the program name.
        """
        args = ["snapshot", "restore", entry.name]
        part = self.part.get().strip()
        if part:
            args.append(part)
        if self.elsewhere.get() and self.target.get().strip():
            args += ["--target", os.path.join(os.path.expanduser(self.target.get().strip()), entry.name)]
        for flag, variable in (("--dry-run", self.restore_dry), ("--update", self.update),
                               ("--delete", self.delete)):
            if variable.get():
                args.append(flag)
        return args

    def restore(self) -> bool:
        """Start ``snapshot restore`` for the selected state.

        Returns:
            False if nothing is selected or a command still runs.
        """
        entry = self.selected()
        if entry is None:
            return False
        args = self.restore_args(entry)
        return self.console.run(args, "mediatools " + " ".join(args))
