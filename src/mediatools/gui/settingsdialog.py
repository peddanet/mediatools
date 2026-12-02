"""The Settings dialog: sections instead of the INI text (menu Maintenance)."""
from __future__ import annotations

import functools
import os
import tkinter as tk
from dataclasses import dataclass
from tkinter import filedialog, scrolledtext, ttk
from typing import Callable

from mediatools.core.datadir import DataDir
from mediatools.core.datamigration import DataMigration
from mediatools.core.placesreport import PlacesReport
from mediatools.core.privacylists import PrivacyLists
from mediatools.gui.mimeapps import MimeApps
from mediatools.gui.opener import Opener
from mediatools.gui.settingfield import SettingField
from mediatools.gui.settingscatalog import SettingsCatalog
from mediatools.gui.settingsmodel import SettingsModel


def _nothing(*_args: object) -> None:
    """Default callback: do nothing.

    Args:
        *_args: Ignored.
    """


@dataclass
class SettingsHooks:
    """What the dialog asks the main window to do.

    Attributes:
        close: Hide the dialog's window.
        edit_file: Show the INI text editor (*Edit file...*).
        rename_db: Show the window of ``rename-db``.
        saved: Called after *Save* with the names of the written keys and
            all values as they are in the file now.
        ask: Yes/no question (title, text) -> yes.
        choose_folder: Folder chooser (start folder) -> folder or empty
            (Tk may answer *Cancel* with an empty tuple; since 1.30.0 that
            becomes an empty text).
        programs: Programs that declare a MIME type -> ``(name, command)``
            pairs (:class:`MimeApps`).
    """

    close: Callable[[], object] = _nothing
    edit_file: Callable[[], object] = _nothing
    rename_db: Callable[[], object] = _nothing
    saved: Callable[[list[str], dict[str, str]], object] = _nothing
    ask: Callable[[str, str], bool] = lambda _title, _text: False
    choose_folder: Callable[[str], str] = lambda start: filedialog.askdirectory(initialdir=start) or ""
    programs: Callable[[str], list[tuple[str, str]]] = lambda mime: MimeApps().programs(mime)


class SettingsDialog:
    """Edits ``mediatools.ini`` field by field, sorted into sections.

    The list on the left names the sections (:class:`SettingsCatalog`);
    the right side shows the fields of the selected one. *Save* checks
    every value like the commands do and writes only the changed keys, the
    comments of the file stay; *Cancel* drops the entries; *Edit file...*
    opens the INI text (comments, keys added later). *Privacy* opens the
    deny and allow list with the desktop's text editor (``xdg-open``),
    *Folders* shows ``mediatools where``.

    Attributes:
        frame: Container of the widgets (place it in the parent).
        model: Loaded values, checks and saving.
        hooks: Callbacks into the main window.
        opener: Opens files and folders.
        variables: Input of each field by ``section.key``.
        notes: Problem or warning of each field by ``section.key``.
        pages: Frame of each section by title.
        sections: List of the section titles.
        message: Result of the last button.
        privacy: Text of the privacy section (paths and counts).
        places: Text of the folders section.
    """

    def __init__(self, master: tk.Misc, model: SettingsModel | None = None,
                 hooks: SettingsHooks | None = None, opener: Opener | None = None):
        """Build the dialog and load the values.

        Args:
            master: Parent widget.
            model: Values of the configuration file; the default file if None.
            hooks: Callbacks into the main window; none if None.
            opener: Opener for files and folders; ``xdg-open`` if None.
        """
        self.frame = ttk.Frame(master)
        self.model = model or SettingsModel()
        self.hooks = hooks or SettingsHooks()
        self.opener = opener or Opener()
        self.variables: dict[str, tk.Variable] = {}
        self.notes: dict[str, tk.StringVar] = {}
        self.pages: dict[str, ttk.Frame] = {}
        self.message = tk.StringVar()
        self.privacy = tk.StringVar()
        main = ttk.Frame(self.frame)
        main.pack(fill="both", expand=True)
        self.sections = ttk.Treeview(main, show="tree", selectmode="browse")
        self.sections.column("#0", width=190, stretch=False)
        for title in SettingsCatalog.titles():
            self.sections.insert("", "end", iid=title, text=title)
        self.sections.pack(side="left", fill="y", padx=(0, 8))
        self.sections.bind("<<TreeviewSelect>>", lambda _event: self.select())
        body = ttk.Frame(main)
        body.pack(side="left", fill="both", expand=True)
        for title, fields in SettingsCatalog.SECTIONS:
            self.pages[title] = self._field_page(body, fields)
        self.pages["Privacy"] = self._privacy_page(body)
        self.places = scrolledtext.ScrolledText(body, font="TkFixedFont", height=14, state="disabled")
        self.pages["Folders"] = self._folders_page(body)
        buttons = ttk.Frame(self.frame)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Save", style="Accent.TButton", command=self.save).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=self.cancel).pack(side="left", padx=4)
        ttk.Button(buttons, text="Edit file...", command=self.hooks.edit_file).pack(side="left")
        ttk.Label(buttons, textvariable=self.message).pack(side="left", padx=8)
        self.load()
        self.select(0)

    # -- building --------------------------------------------------------
    def _field_page(self, body: ttk.Frame, fields: tuple[SettingField, ...]) -> ttk.Frame:
        """Build the page of one key section.

        Args:
            body: Parent of the pages.
            fields: Fields of the section.

        Returns:
            The page (not yet shown).
        """
        page = ttk.Frame(body)
        page.columnconfigure(1, weight=1)
        for row, field in enumerate(fields):
            found = self.hooks.programs(field.mime) if field.kind == "program" else []
            hint = field.hint
            if field.kind == "program":
                hint += f"; declare {field.mime}: " + (", ".join(name for name, _command in found) or "none")
            ttk.Label(page, text=field.label).grid(row=2 * row, column=0, sticky="w", padx=(0, 8),
                                                   pady=(6, 0))
            self._input(page, field, found).grid(row=2 * row, column=1, sticky="we", pady=(6, 0))
            note = self.notes[field.name] = tk.StringVar()
            ttk.Label(page, textvariable=note, style="Note.TLabel").grid(row=2 * row, column=2,
                                                                         sticky="w", padx=8)
            if hint:
                ttk.Label(page, text=hint, style="Hint.TLabel", wraplength=600).grid(
                    row=2 * row + 1, column=1, columnspan=2, sticky="w")
        return page

    def _input(self, page: ttk.Frame, field: SettingField, found: list[tuple[str, str]]) -> tk.Widget:
        """Build the input of one field.

        Args:
            page: Page of the section.
            field: The field.
            found: Programs that declare the type of a ``program`` field.

        Returns:
            The widget (a frame for paths and fixed values).
        """
        if field.kind == "flag":
            variable: tk.Variable = tk.BooleanVar()
            widget: tk.Widget = ttk.Checkbutton(page, variable=variable)
        else:
            variable = tk.StringVar()
            if field.kind == "choice":
                widget = ttk.Combobox(page, textvariable=variable, values=field.choices,
                                      state="readonly", width=16)
            elif field.kind == "program":
                widget = ttk.Combobox(page, textvariable=variable,
                                      values=["xdg-open", *(command for _name, command in found)])
            elif field.kind in ("integer", "number"):
                widget = ttk.Spinbox(page, textvariable=variable, width=8,
                                     from_=field.minimum if field.minimum is not None else 0,
                                     to=field.maximum if field.maximum is not None else 9999,
                                     increment=1 if field.kind == "integer" else 0.1)
            else:
                widget = ttk.Frame(page)
                state = "readonly" if field.kind == "fixed" else "normal"
                entry = ttk.Entry(widget, textvariable=variable, state=state)
                entry.pack(side="left", fill="x", expand=True)
                if field.kind == "path":
                    ttk.Button(widget, text="Browse...",
                               command=lambda: self.browse(field.name)).pack(side="left", padx=(4, 0))
                if field.kind == "fixed":
                    ttk.Button(widget, text="Rename databases...",
                               command=self.hooks.rename_db).pack(side="left", padx=(4, 0))
        self.variables[field.name] = variable
        variable.trace_add("write", lambda *_args: self.check(field.name))
        return widget

    def _privacy_page(self, body: ttk.Frame) -> ttk.Frame:
        """Build the page of the deny and allow list.

        Args:
            body: Parent of the pages.

        Returns:
            The page.
        """
        page = ttk.Frame(body)
        ttk.Label(page, text="Local lists of the privacy scan (never part of the repository):"
                  ).pack(anchor="w")
        ttk.Label(page, textvariable=self.privacy, font="TkFixedFont").pack(anchor="w", pady=6)
        row = ttk.Frame(page)
        row.pack(anchor="w")
        for kind in PrivacyLists.KINDS:
            ttk.Button(row, text=f"Edit {kind} list",
                       command=functools.partial(self.edit_list, kind)).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Refresh", command=self.refresh_info).pack(side="left")
        ttk.Label(page, text="opened with the desktop's text editor; a missing list is created "
                             "(mode 600)", style="Hint.TLabel").pack(anchor="w", pady=(6, 0))
        return page

    def _folders_page(self, body: ttk.Frame) -> ttk.Frame:
        """Build the page of ``mediatools where``.

        Args:
            body: Parent of the pages.

        Returns:
            The page.
        """
        page = ttk.Frame(body)
        self.places.pack(in_=page, fill="both", expand=True)
        row = ttk.Frame(page)
        row.pack(anchor="w", pady=(6, 0))
        data = DataDir()
        for text, path in (("Open configuration folder", data.config_dir),
                           ("Open logs folder", os.path.join(data.state_dir, "logs"))):
            ttk.Button(row, text=text, command=functools.partial(self.open_folder, path)
                       ).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Move old data", command=self.migrate).pack(side="left")
        return page

    # -- behaviour -------------------------------------------------------
    def select(self, index: int | None = None) -> str:
        """Show the page of one section.

        Args:
            index: Position in the list; the selected one if None.

        Returns:
            Title of the shown section.
        """
        titles = SettingsCatalog.titles()
        if index is None:
            chosen = self.sections.selection()
            index = titles.index(chosen[0]) if chosen else 0
        title = titles[index]
        if self.sections.selection() != (title,):
            self.sections.selection_set(title)          # <<TreeviewSelect>> calls select() again
        for name, page in self.pages.items():
            if name == title:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        return title

    def load(self) -> None:
        """Put the values of the file into the inputs; refresh Privacy and Folders."""
        values = self.model.load()
        for field in SettingsCatalog.fields():
            value = values.get(field.name, "")
            variable = self.variables[field.name]
            variable.set(value == "yes" if field.kind == "flag" else value)    # trace: check()
        self.message.set("cannot read the file: " + self.model.error + " - use Edit file..."
                         if self.model.error else self.model.path)
        self.refresh_info()

    def values(self) -> dict[str, str]:
        """Return the entered values as INI text.

        Returns:
            Values by ``section.key``.
        """
        result = {}
        for field in SettingsCatalog.fields():
            variable = self.variables[field.name]
            if field.kind == "flag":
                result[field.name] = self.model.flag_text(
                    field, bool(variable.get()), self.model.loaded.get(field.name, ""))
            else:
                result[field.name] = str(variable.get())
        return result

    def check(self, name: str) -> str:
        """Show the problem or warning of one field.

        Args:
            name: ``section.key``.

        Returns:
            The shown note (empty if the value is fine).
        """
        field = next(item for item in SettingsCatalog.fields() if item.name == name)
        variable = self.variables[name]
        value = "" if field.kind == "flag" else str(variable.get()).strip()
        note = field.check(value) or field.warning(value) or ""
        self.notes[name].set(note)
        return note

    def save(self) -> list[str]:
        """Check all values and write the changed ones.

        Returns:
            Names of the written keys (empty if nothing was written).
        """
        values = self.values()
        problems = self.model.problems(values)
        for name in values:
            self.check(name)
        if problems or self.model.error:
            self.message.set("not saved: " + (self.model.error or f"{len(problems)} value(s) "
                                              "not allowed (marked)"))
            return []
        changed = self.model.save(values)
        self.message.set(("saved: " + ", ".join(changed) +
                          " - a running job takes it at its next start or reload")
                         if changed else "nothing changed")
        if changed:
            self.hooks.saved(changed, dict(self.model.loaded))
        return changed

    def cancel(self) -> None:
        """Drop the entries and hide the window."""
        self.load()
        self.hooks.close()

    def browse(self, name: str) -> str:
        """Choose a folder for a path field.

        Args:
            name: ``section.key`` of the field.

        Returns:
            The chosen folder, or an empty text if none was chosen.
        """
        variable = self.variables[name]
        start = os.path.expanduser(str(variable.get()) or "~")
        chosen = self.hooks.choose_folder(start if os.path.isdir(start) else os.path.expanduser("~"))
        if chosen:
            variable.set(chosen)
        return chosen or ""

    def edit_list(self, kind: str) -> str:
        """Open the deny or allow list with the desktop's text editor.

        Args:
            kind: ``deny`` or ``allow``.

        Returns:
            Message of the opener.
        """
        text = self.opener.open(PrivacyLists().ensure(kind))
        self.message.set(text)
        self.refresh_info()
        return text

    def refresh_info(self) -> None:
        """Read the privacy lists and the folders again."""
        self.privacy.set("\n".join(PrivacyLists().lines()))
        self.places.configure(state="normal")
        self.places.delete("1.0", "end")
        self.places.insert("1.0", "\n".join(PlacesReport().lines()))
        self.places.configure(state="disabled")

    def open_folder(self, path: str) -> str:
        """Open a folder in the file manager.

        Args:
            path: The folder.

        Returns:
            Message of the opener.
        """
        text = self.opener.open(path)
        self.message.set(text)
        return text

    def migrate(self) -> list[str]:
        """Move the data of releases before 1.5.0 into the XDG folders (``where --migrate``).

        Returns:
            One line per moved folder (empty if nothing was moved).
        """
        if os.environ.get(DataDir.ENV) or not DataDir.legacy_in_use():
            self.message.set(f"nothing to move: {DataDir.legacy_dir()} holds no data")
            return []
        if not self.hooks.ask("Move old data", f"Move the data in {DataDir.legacy_dir()} "
                                               "into the XDG folders?"):
            return []
        try:
            moved = [f"{old} -> {new}" for old, new in DataMigration().run()]
        except RuntimeError as error:
            self.message.set(f"not moved: {error}")
            return []
        self.message.set(f"moved {len(moved)} folder(s)")
        self.refresh_info()
        return moved
