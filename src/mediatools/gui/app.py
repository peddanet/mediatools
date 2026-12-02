"""Main window of the mediatools GUI."""
from __future__ import annotations

import argparse
import functools
import os
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.core.versioninfo import VersionInfo
from mediatools.gui.appearance import Appearance
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.commandform import CommandForm
from mediatools.gui.commandspec import CommandSpec
from mediatools.gui.configpanel import ConfigPanel
from mediatools.gui.consoleview import ConsoleView
from mediatools.gui.copymenu import CopyMenu
from mediatools.gui.desktopentry import DesktopEntry
from mediatools.gui.filespanel import FilesPanel
from mediatools.gui.formstore import FormStore
from mediatools.gui.jobdialog import JobDialog
from mediatools.gui.joblist import JobList
from mediatools.gui.reviewpanel import ReviewHooks, ReviewPanel
from mediatools.gui.savingspanel import SavingsPanel
from mediatools.gui.settingsdialog import SettingsDialog, SettingsHooks
from mediatools.gui.shrinkpanel import ShrinkPanel
from mediatools.gui.snapshotpanel import SnapshotPanel
from mediatools.gui.toolwindow import ToolWindow, ToolWindows
from mediatools.gui.updatebar import UpdateBar
from mediatools.shrink.jobregistry import JobEntry


class MediaToolsApp:
    """Main window: the shrink monitor; every other command in a window of its own.

    Since 1.25.0 the main window is the monitor of the shrink run and its
    queue (status with progress and the files in work, queue in the order
    of processing, log; :class:`ShrinkPanel`). *New job...* and the menu
    *Jobs* open the job dialog for a new shrink job of videos or GIFs
    (:class:`JobDialog`); every further command has a form in a window of
    its own (:class:`ToolWindow`), opened from the menus *Jobs*, *Reports*
    and *Maintenance* (:attr:`ToolWindows.MENUS`); *savings* and *files* are
    panels in such windows. Closing such a window only hides it: a command
    running in it goes on. ``status``, ``stop`` and ``reload`` are buttons
    of the monitor; ``attach`` is replaced by it. Every command runs as a
    child process with the same interpreter as the GUI; one command per
    window may run at a time, different windows may run at the same time.

    Since 1.6.0: the shrink tab lists the shrink jobs so far (selecting one
    fills the form, *Continue* runs it); the menu *View* changes the font
    size (Ctrl++ / Ctrl+- / Ctrl+0) and the colour scheme - the desktop's
    (default, followed live), light or dark (:class:`Appearance`); a newly
    installed release is noticed (checked every :attr:`UPDATE_SECONDS`) and
    a restart offered in a bar above the tabs.

    Since 1.28.0: *Jobs > Review GIF results...* and the button *Review N
    GIFs...* next to *New job...* (shown while converted GIFs wait for
    accept) open the review window (:class:`ReviewPanel`).

    Since 1.27.0: *Maintenance > Settings...* (Ctrl+,) edits the
    configuration in sections (:class:`SettingsDialog`) and holds the
    privacy lists and the folders of ``where``; the INI text editor
    (:class:`ConfigPanel`) opens from its *Edit file...*. The entries of the
    application menu moved from the menu *mediatools* to *Maintenance*.

    Since 1.13.1: the queue replaces the list of earlier jobs in the shrink
    tab; earlier jobs, the form and the queue editing are in the job
    dialog; every part of a tab can be resized with the sashes between
    them. ``queue`` has no tab of its own.

    Attributes:
        root: Tk main window.
        catalog: Subcommands read from the argument parser.
        forms: Command forms by subcommand.
        tabs: Frame of each command form by subcommand (``shrink``: the
            monitor in the main window).
        consoles: Output panes of all forms.
        windows: Window of each further command and panel by name
            (:class:`ToolWindows`).
        icon: Window icon (kept so Tk does not discard it).
        ask: Confirmation dialog, replaceable in tests.
        appearance: Font size and colour scheme; holds the configuration
            file (``[gui]`` settings).
        updates: Bar shown when a newer release is installed.
        restarter: Replaces the process by a new GUI (replaceable in tests).
        jobdialog: Earlier jobs and the shrink form (:class:`JobDialog`).
    """

    PANEL_COMMANDS = ("status", "stop", "reload", "config", "savings", "queue", "where", "snapshot")
    """Subcommands covered by panels or the Settings dialog instead of a form."""

    UPDATE_SECONDS = 60
    REVIEW_SECONDS = 1800

    def __init__(self, root: tk.Tk, catalog: CommandCatalog, store: FormStore | None = None,
                 ask: Callable[[str, str], bool] = messagebox.askyesno, refresh_ms: int = 2000,
                 config: Config | None = None):
        """Build the window.

        Args:
            root: Tk main window.
            catalog: Subcommands of the command line.
            store: Remembered form values; the default file if None.
            ask: Confirmation dialog (title, text) -> yes.
            refresh_ms: Refresh interval of the shrink dashboard (0: manual).
            config: Configuration file; the default file if None.
        """
        self.root = root
        self.catalog = catalog
        store = store or FormStore()
        self.ask = ask
        self.forms: dict[str, CommandForm] = {}
        self.consoles: list[ConsoleView] = []
        self.tabs: dict[str, ttk.Frame] = {}
        self.appearance = Appearance(root, config or Config())
        CopyMenu(root)                  # kept alive by its bindings
        self.restarter: Callable[[], None] = self._exec_gui
        # no version in the title: launcher, dock and window search show the
        # title next to the menu entry "mediatools"; the version is in the
        # version line below the tabs (and in Help > About)
        root.title("mediatools")
        self.icon = tk.PhotoImage(master=root, file=os.path.join(DesktopEntry.ICON_DIR,
                                                                 "mediatools-64.png"))
        root.iconphoto(True, self.icon)
        root.geometry(self.window_size(root))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind_all("<Control-q>", lambda _event: self.close())
        for sequence, steps in (("<Control-plus>", 1), ("<Control-equal>", 1),
                                ("<Control-KP_Add>", 1), ("<Control-minus>", -1),
                                ("<Control-KP_Subtract>", -1), ("<Control-0>", 0)):
            root.bind_all(sequence, self._zoom_key(steps))
        self.windows = ToolWindows()
        self.updates = UpdateBar(root, self.restart)
        header, monitor = self._monitor_frame()
        self._build(monitor, store, ask, refresh_ms)
        self._review(header, refresh_ms)
        self._menu()
        self.appearance.apply()
        if refresh_ms:
            root.after(self.UPDATE_SECONDS * 1000, self.check_update)
            self.appearance.watch()

    def _monitor_frame(self) -> tuple[ttk.Frame, ttk.Frame]:
        """Build the bar with *New job...*, the monitor frame and the version line.

        Returns:
            The bar (it gets *Review N GIFs...* later) and the frame that
            takes the shrink monitor.
        """
        header = ttk.Frame(self.root, padding=(6, 6, 6, 0))
        header.pack(fill="x")
        ttk.Button(header, text="New job...", style="Accent.TButton",
                   command=lambda: self.new_shrink("video")).pack(side="left")
        ttk.Label(header, text="   other jobs, reports and maintenance: menus above").pack(side="left")
        frame = ttk.Frame(self.root, padding=6)
        frame.pack(fill="both", expand=True)
        # version line below the monitor, on the right (the title stays "mediatools");
        # packed after it, it still gets its height: pack hands out the
        # requested sizes first and only the rest to the expanding monitor
        ttk.Label(self.root, text=f"mediatools {VersionInfo().describe()}",
                  padding=(8, 0, 8, 4)).pack(anchor="e")
        return header, frame

    def _build(self, monitor: ttk.Frame, store: FormStore, ask: Callable[[str, str], bool],
               refresh_ms: int) -> None:
        """Build the shrink monitor and a window for every further command and panel.

        Args:
            monitor: Frame of the monitor in the main window.
            store: Remembered form values.
            ask: Confirmation dialog.
            refresh_ms: Refresh interval of the monitor.
        """
        for spec in self.catalog.commands():
            if spec.name in self.PANEL_COMMANDS:
                continue
            if spec.name == "shrink":
                frame = monitor
            else:
                self.windows[spec.name] = ToolWindow(self.root, spec.name, self.window_size(self.root))
                frame = self.windows[spec.name].body
            panes = ttk.PanedWindow(frame, orient="vertical")
            panes.pack(fill="both", expand=True)
            console = ConsoleView(panes, height=3 if spec.name == "shrink" else 12)
            if spec.name == "shrink":
                form = self._shrink_tab(panes, spec, console, (store, ask), refresh_ms)
            else:
                form = CommandForm(panes, spec, console, store, ask)
                panes.add(form.frame, weight=1)
            panes.add(console.frame, weight=1 if spec.name == "shrink" else 2)
            self.forms[spec.name] = form
            self.tabs[spec.name] = frame
            self.consoles.append(console)
        for name, panel in (("savings", SavingsPanel), ("config", ConfigPanel)):
            self.windows[name] = ToolWindow(self.root, name)
            panel(self.windows[name].body).frame.pack(fill="both", expand=True)
        hooks = SettingsHooks(edit_file=functools.partial(self.windows.show, "config"),
                              rename_db=functools.partial(self.windows.show, "rename-db"),
                              saved=self.settings_saved, ask=ask)
        window = self.windows["settings"] = ToolWindow(self.root, "settings", "900x620")
        hooks.close = window.hide
        settings = SettingsDialog(window.body, hooks=hooks)
        settings.frame.pack(fill="both", expand=True)
        window.on_show = settings.load            # the file as it is now (Ctrl++ writes it too)
        self.windows["files"] = ToolWindow(self.root, "files")
        FilesPanel(self.windows["files"].body, on_undo=self.undo_plan).frame.pack(fill="both", expand=True)
        window = self.windows["snapshot"] = ToolWindow(self.root, "snapshot", self.window_size(self.root))
        snapshots = SnapshotPanel(window.body)
        snapshots.frame.pack(fill="both", expand=True)
        window.on_show = snapshots.load               # the disk may have been attached meanwhile
        self.consoles.append(snapshots.console)

    def _review(self, header: ttk.Frame, refresh_ms: int) -> None:
        """Build the review window and the button *Review N GIFs...* of the bar.

        The button is shown only while converted GIFs wait for accept. The
        list is read shortly after the start, each time the window opens,
        after each command of the window and every :attr:`REVIEW_SECONDS`.

        Args:
            header: The bar above the monitor.
            refresh_ms: Refresh interval of the monitor (0: no automatic reading).
        """
        button = ttk.Button(header, command=functools.partial(self.windows.show, "review"))
        window = self.windows["review"] = ToolWindow(self.root, "review GIF results", self.window_size(self.root))

        def counted(count: int) -> None:
            """Show or hide the button.

            Args:
                count: Waiting GIFs.
            """
            button.configure(text=f"Review {count} GIFs...")
            if count and not button.winfo_manager():
                button.pack(side="left", padx=(8, 0))
            elif not count:
                button.pack_forget()

        panel = ReviewPanel(window.body, ReviewHooks(counted=counted))
        panel.frame.pack(fill="both", expand=True)
        window.on_show = panel.start_load

        def periodic() -> None:
            """Read the list again now and later."""
            panel.start_load()
            self.root.after(self.REVIEW_SECONDS * 1000, periodic)
        if refresh_ms:
            self.root.after(3000, periodic)

    def _shrink_tab(self, panes: ttk.PanedWindow, spec: CommandSpec, console: ConsoleView,
                    store_ask: tuple[FormStore, Callable[[str, str], bool]],
                    refresh_ms: int) -> CommandForm:
        """Fill the shrink tab: status, queue and log; the form lives in the job dialog.

        Args:
            panes: The tab's paned window.
            spec: The shrink command.
            console: Console of the tab.
            store_ask: Remembered form values and the yes/no question.
            refresh_ms: Refresh interval of the panel.

        Returns:
            The shrink form (in :attr:`jobdialog`).
        """
        parse = self.parse_shrink
        panel = ShrinkPanel(panes, refresh_ms=refresh_ms, parse=parse,
                            open_dialog=self.open_job_dialog)
        for part, weight in panel.parts:
            panes.add(part, weight=weight)
        layout = functools.partial(self.layout_shrink, panes, panel)

        def first_show(_event: tk.Event) -> None:
            panes.unbind("<Map>")
            self.root.after_idle(layout)
        panes.bind("<Map>", first_show)
        self.root.bind("<<TextSize>>", lambda _event: self.root.after_idle(layout), add="+")
        panel.frame.bind("<<StatusHeight>>",
                         lambda _event: self.fit_status(panes, panel.frame))
        # built once, from __init__ through _build
        self.jobdialog = JobDialog(  # pylint: disable=attribute-defined-outside-init
            self.root, spec, console, parse, store=store_ask[0], ask=store_ask[1],
            on_change=panel.joblist.reload)
        return self.jobdialog.form

    def new_shrink(self, media: str) -> None:
        """Open the job dialog for a new shrink job of one media class.

        Args:
            media: ``video`` or ``gif`` (field ``--media`` of the form).
        """
        self.jobdialog.open(None, None)
        if "media" in self.jobdialog.form.variables:
            self.jobdialog.form.set_value("media", media)

    def parse_shrink(self, args: list[str]) -> argparse.Namespace:
        """Parse ``shrink`` arguments with the parser of the command line.

        Args:
            args: Arguments, folder first.

        Returns:
            The parsed options.

        Raises:
            SystemExit: If they are not valid (as argparse does).
        """
        return self.catalog.parser.parse_args(["shrink", *args])

    def open_job_dialog(self, position: int | None, args: list[str] | None) -> None:
        """Open the job dialog (*Add* and *Change* of the shrink tab).

        Args:
            position: Waiting job to change, or None for a new job.
            args: Its arguments, or None.
        """
        self.jobdialog.open(position, args)

    def _menu(self) -> None:
        """Build the menu bar."""
        menubar = tk.Menu(self.root)
        program = tk.Menu(menubar, tearoff=False)
        program.add_command(label="Quit", accelerator="Ctrl+Q", command=self.close)
        menubar.add_cascade(label="mediatools", menu=program)
        jobs = tk.Menu(menubar, tearoff=False)
        jobs.add_command(label="Shrink videos...", accelerator="Ctrl+N",
                         command=lambda: self.new_shrink("video"))
        jobs.add_command(label="Shrink GIFs...", command=lambda: self.new_shrink("gif"))
        jobs.add_command(label="Review GIF results...", command=functools.partial(self.windows.show, "review"))
        jobs.add_separator()
        menus = {"Jobs": jobs}
        for title in ("Reports", "Maintenance"):
            menus[title] = tk.Menu(menubar, tearoff=False)
        for name in self.windows:
            if self.windows.menu_of(name) != "Maintenance" and name != "review":
                menus[self.windows.menu_of(name)].add_command(
                    label=f"{name}...", command=functools.partial(self.windows.show, name))
        self._maintenance(menus["Maintenance"])
        for title, menu in menus.items():
            menubar.add_cascade(label=title, menu=menu)
        self.root.bind_all("<Control-n>", lambda _event: self.new_shrink("video"))
        view = tk.Menu(menubar, tearoff=False)
        view.add_command(label="Larger text", accelerator="Ctrl++", command=lambda: self.zoom(1))
        view.add_command(label="Smaller text", accelerator="Ctrl+-",
                         command=lambda: self.zoom(-1))
        view.add_command(label="Normal size", accelerator="Ctrl+0", command=lambda: self.zoom(0))
        view.add_separator()
        choice = self.appearance.choice
        for label, value in (("Scheme of the desktop", "auto"), ("Light scheme", "light"),
                             ("Dark scheme", "dark")):
            view.add_radiobutton(label=label, value=value, variable=choice,
                                 command=lambda: self.appearance.set_theme(choice.get()))
        menubar.add_cascade(label="View", menu=view)
        helpmenu = tk.Menu(menubar, tearoff=False)
        helpmenu.add_command(label="About", command=self.about)
        menubar.add_cascade(label="Help", menu=helpmenu)
        self.root.configure(menu=menubar)

    def _maintenance(self, menu: tk.Menu) -> None:
        """Fill the menu *Maintenance* in the order of :attr:`ToolWindows.MAINTENANCE`.

        Args:
            menu: The empty menu.
        """
        for name, label in ToolWindows.MAINTENANCE:
            if name == "-":
                menu.add_separator()
            elif name in self.windows:
                menu.add_command(label=label, accelerator="Ctrl+," if name == "settings" else "",
                                 command=functools.partial(self.windows.show, name))
        menu.add_separator()
        menu.add_command(label="Add to application menu", command=self.install_desktop)
        menu.add_command(label="Remove from application menu", command=self.remove_desktop)
        self.root.bind_all("<Control-comma>", lambda _event: self.windows.show("settings"))

    def settings_saved(self, changed: list[str], values: dict[str, str]) -> None:
        """Apply saved appearance settings at once.

        Text size and colour scheme take effect in the open window; every
        other setting is read by the commands when they start.

        Args:
            changed: Names of the written keys (``section.key``).
            values: All values as they are in the file now.
        """
        if "gui.scale" in changed:
            self.appearance.scale = self.appearance.clamp(float(values["gui.scale"]))
            self.appearance.apply()
            self.root.event_generate("<<TextSize>>")
        if "gui.theme" in changed:
            self.appearance.set_theme(values["gui.theme"])

    @staticmethod
    def program_path() -> str:
        """Return the program the application menu entry starts.

        Returns:
            ``~/.local/bin/mediatools`` (link of install.sh) if it exists, else ``mediatools`` from
            the search path, else this interpreter's script.
        """
        return DesktopEntry.default_program()

    def about_text(self) -> str:
        """Return the text of the About dialog.

        Returns:
            Version, folders and interpreter.
        """
        return (f"mediatools {VersionInfo().describe()}\n\n"
                f"configuration: {DataDir().config_dir}\n"
                f"logs and state: {DataDir().state_dir}\n"
                f"kept data: {DataDir().data_dir}\n"
                f"Python: {sys.version.split()[0]} ({sys.executable})\n"
                f"Tk: {tk.TkVersion}")

    def about(self) -> None:
        """Show version and locations."""
        messagebox.showinfo("About mediatools", self.about_text(), parent=self.root)

    def install_desktop(self) -> None:
        """Write the application menu entry."""
        path = DesktopEntry(self.program_path()).install()
        self.appearance.save("desktop_entry", "yes")
        messagebox.showinfo("Application menu", "written: " + path, parent=self.root)

    def remove_desktop(self) -> None:
        """Remove the application menu entry."""
        removed = DesktopEntry(self.program_path()).remove()
        self.appearance.save("desktop_entry", "no")
        messagebox.showinfo("Application menu", "removed" if removed else "there was no entry",
                            parent=self.root)

    def _zoom_key(self, steps: int) -> Callable[[tk.Event], None]:
        """Return the key handler of one zoom shortcut.

        Args:
            steps: See :meth:`zoom`.

        Returns:
            Handler that ignores its event.
        """
        def handler(_event: tk.Event) -> None:
            self.zoom(steps)
        return handler

    def zoom(self, steps: int) -> None:
        """Change the text size (see :meth:`Appearance.zoom`).

        Args:
            steps: +1 larger, -1 smaller, 0 normal.
        """
        self.appearance.zoom(steps)
        self.root.event_generate("<<TextSize>>")

    @staticmethod
    def window_size(root: tk.Tk) -> str:
        """Return the start size of the window: nine tenths of the screen.

        At least 1280 x 900 and at most 1600 x 1200, never more than the
        screen; so the log of the shrink tab gets room on a large screen
        (Full HD: 1600 x 972).

        Args:
            root: Tk main window.

        Returns:
            Geometry text ``WxH``.
        """
        width = max(1280, min(1600, root.winfo_screenwidth() * 9 // 10))
        height = max(900, min(1200, root.winfo_screenheight() * 9 // 10))
        return f"{min(width, root.winfo_screenwidth())}x{min(height, root.winfo_screenheight())}"

    @staticmethod
    def fit_status(panes: ttk.PanedWindow, status: tk.Misc) -> None:
        """Keep the status part of the shrink tab at the height it needs.

        A larger status moves the sashes below it down by the difference
        (the log gives the room); a smaller one leaves them alone.

        Args:
            panes: Paned window of the shrink tab.
            status: Its status part (first pane).
        """
        if not panes.winfo_ismapped():
            return
        panes.update_idletasks()                  # size of the new texts
        grow = status.winfo_reqheight() - panes.sashpos(0)
        if grow <= 0:
            return
        limit = panes.winfo_height()
        for sash in (2, 1, 0):
            panes.sashpos(sash, min(limit, panes.sashpos(sash) + grow))

    def layout_shrink(self, panes: ttk.PanedWindow, panel: ShrinkPanel) -> bool:
        """Set the default division of the shrink tab.

        Status, queue and console at the height they need (all buttons
        visible), the rest - the most - for the log. Called when the tab is
        first shown and after a change of the text size; the sashes can
        still be moved with the mouse.

        Args:
            panes: Paned window of the shrink tab.
            panel: Its status part, queue and log (:class:`ShrinkPanel`).

        Returns:
            True if the sashes were set; False if the window is too small
            (the panes keep their sizes then).
        """
        panes.update_idletasks()
        total = panes.winfo_height()
        status = panel.frame.winfo_reqheight()
        queue = status + panel.joblist.frame.winfo_reqheight()
        sash = max(4, int(6 * self.appearance.scale)) + 2     # see Appearance.apply
        log_end = total - self.root.nametowidget(panes.panes()[-1]).winfo_reqheight() - sash
        if log_end - queue < 4 * self.appearance.points():
            return False
        for sash, position in ((2, log_end), (1, queue), (0, status)):
            panes.sashpos(sash, position)          # from below: no sash blocks the next
        return True

    @staticmethod
    def job_values(entry: JobEntry) -> dict[str, object]:
        """Return the shrink form values of a remembered job.

        Args:
            entry: The job.

        Returns:
            Values by ``dest`` of the shrink form (:meth:`JobList.form_values`).
        """
        return JobList.form_values(entry)

    def pick_job(self, entry: JobEntry, start: bool = False) -> bool:
        """Fill the shrink form with a job; optionally run it.

        Args:
            entry: The chosen job.
            start: Run the form afterwards.

        Returns:
            True if the form was filled (and, with ``start``, started).
        """
        form = self.forms.get("shrink")
        if form is None:
            return False
        for dest, value in self.job_values(entry).items():
            if dest in form.variables:
                form.set_value(dest, value)
        return form.start() if start else True

    def check_update(self) -> None:
        """Check for a newly installed release; show the bar a little later."""
        self.updates.check()
        self.root.after(5000, lambda: self.updates.show(self.tabs["shrink"]))
        self.root.after(self.UPDATE_SECONDS * 1000, self.check_update)

    def restart(self) -> bool:
        """Close the window (asking about running commands) and start a new GUI.

        A running shrink is not affected; the new window shows it again.

        Returns:
            False if the user kept the window open.
        """
        if not self.close():
            return False
        self.restarter()
        return True

    @staticmethod
    def _exec_gui() -> None:
        """Replace this process by ``mediatools gui`` of the installed release."""
        os.execv(sys.executable, [sys.executable, "-m", "mediatools", "gui"])

    def undo_plan(self, plan: str) -> None:
        """Put a plan file into the flatten form and show that tab.

        Args:
            plan: Plan file in ``plans/``.
        """
        form = self.forms.get("flatten")
        if form is None or form.spec.option("--undo") is None:
            return
        form.set_value("undo", plan)
        self.windows.show("flatten")

    def running(self) -> list[ConsoleView]:
        """Return the panes whose command still runs.

        Returns:
            Output panes with a running command.
        """
        return [console for console in self.consoles if console.runner.running]

    def close(self) -> bool:
        """Close the window; running commands are interrupted after a question.

        A shrink in the background is not affected: it is not a child of
        the GUI once it has moved into the background.

        Returns:
            True if the window was closed.
        """
        busy = self.running()
        if busy and not self.ask("Quit mediatools",
                                 f"{len(busy)} command(s) still running in this window. "
                                 "They will be interrupted. Quit anyway?"):
            return False
        for console in busy:
            console.runner.cancel()
        for console in busy:
            try:
                console.runner.wait(5)
            except subprocess.TimeoutExpired:
                console.runner.cancel()          # second request: terminate
        self.root.destroy()
        return True
