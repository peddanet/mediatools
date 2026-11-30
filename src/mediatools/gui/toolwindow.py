"""A window of its own for one command or panel, opened from a menu of the main window."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class ToolWindow:
    """Separate window that holds the form or panel of one command.

    The window is built hidden when the main window starts and shown by a
    menu entry. Closing it only hides it: a command running in it goes on,
    and the window shows its output again when it is opened once more.

    Attributes:
        name: Command or panel name, shown in the title.
        window: The window (a Tk Toplevel).
        body: Frame that holds the form or panel.
    """

    def __init__(self, master: tk.Misc, name: str, size: str = "1100x760") -> None:
        """Build the window hidden.

        Args:
            master: Main window.
            name: Command or panel name.
            size: Start size ``WxH``.
        """
        self.name = name
        self.window = tk.Toplevel(master)
        self.window.withdraw()
        self.window.title(f"mediatools - {name}")
        self.window.geometry(size)
        self.window.protocol("WM_DELETE_WINDOW", self.hide)
        self.body = ttk.Frame(self.window, padding=6)
        self.body.pack(fill="both", expand=True)
        header = ttk.Frame(self.body)
        header.pack(fill="x", pady=(0, 4))
        ttk.Button(header, text="Close", command=self.hide).pack(side="right")

    def show(self) -> None:
        """Show the window in front of the others."""
        self.window.deiconify()
        self.window.lift()
        self.window.focus_set()

    def hide(self) -> None:
        """Hide the window; a command running in it goes on."""
        self.window.withdraw()

    def shown(self) -> bool:
        """Tell whether the window is visible.

        Returns:
            True if it is shown.
        """
        return self.window.state() != "withdrawn"


class ToolWindows(dict):
    """The windows of the commands and panels by name, sorted into menus.

    Attributes:
        MENUS: Commands and panels by menu; every other command is in *Jobs*.
    """

    MENUS = {"Reports": ("progress", "estimate", "savings"),
             "Maintenance": ("config", "files", "where", "db-check", "rename-db", "update")}

    @classmethod
    def menu_of(cls, name: str) -> str:
        """Name the menu that opens the window of a command or panel.

        Args:
            name: Command or panel name.

        Returns:
            ``Reports``, ``Maintenance`` or ``Jobs`` (every other command,
            also one added later).
        """
        for title, names in cls.MENUS.items():
            if name in names:
                return title
        return "Jobs"

    def show(self, name: str) -> bool:
        """Show the window of a command or panel.

        Args:
            name: Command or panel name.

        Returns:
            False if there is no such window.
        """
        window = self.get(name)
        if window is None:
            return False
        window.show()
        return True
