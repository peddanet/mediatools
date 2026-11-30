"""Programs that declare a file type in their application menu entry."""
from __future__ import annotations

import os
import shlex
import shutil


class MimeApps:
    """Lists the programs whose ``.desktop`` entry names a MIME type.

    Desktops find applications in ``applications/`` below
    ``$XDG_DATA_HOME`` (default ``~/.local/share``) and every folder of
    ``$XDG_DATA_DIRS`` (default ``/usr/local/share:/usr/share``); Flatpak
    adds its export folders there. An entry with the same file name in an
    earlier folder hides the later ones. A program that declares a type
    does not necessarily handle it well (an image viewer may show only the
    first frame of an animated GIF): the list is a choice, not a check.

    Attributes:
        folders: The ``applications`` folders, in the order of precedence.
    """

    FIELD_CODES = ("%f", "%F", "%u", "%U", "%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m")

    def __init__(self, folders: list[str] | None = None):
        """Find the application folders.

        Args:
            folders: ``applications`` folders to read; the XDG ones if None.
        """
        if folders is None:
            home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
            dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
            folders = [os.path.join(base, "applications") for base in [home, *dirs] if base]
        self.folders = folders

    @staticmethod
    def read_entry(path: str) -> dict[str, str]:
        """Read the group ``[Desktop Entry]`` of a ``.desktop`` file.

        Args:
            path: The file.

        Returns:
            Keys without locale (``Name``, ``Exec`` ...); empty if unreadable.
        """
        values: dict[str, str] = {}
        inside = False
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    line = line.strip()
                    if line.startswith("["):
                        inside = line == "[Desktop Entry]"
                    elif inside and "=" in line and not line.startswith("#"):
                        key, value = (part.strip() for part in line.split("=", 1))
                        if "[" not in key:
                            values.setdefault(key, value)
        except OSError:
            return {}
        return values

    @classmethod
    def command(cls, exec_line: str) -> str:
        """Turn an ``Exec`` value into a command that takes the file at its end.

        Args:
            exec_line: Value of ``Exec``.

        Returns:
            The command without field codes, or an empty text if it cannot be split.
        """
        try:
            words = shlex.split(exec_line.replace("%%", "\0"))
        except ValueError:
            return ""
        words = [word.replace("\0", "%") for word in words if word not in cls.FIELD_CODES]
        return shlex.join(words)

    def entries(self) -> dict[str, dict[str, str]]:
        """Read every application entry once, the first of each file name.

        Returns:
            Entries by file name (desktop file ID).
        """
        found: dict[str, dict[str, str]] = {}
        for folder in self.folders:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for name in names:
                if name.endswith(".desktop") and name not in found:
                    found[name] = self.read_entry(os.path.join(folder, name))
        return found

    def programs(self, mime: str) -> list[tuple[str, str]]:
        """List the programs that declare a MIME type.

        Args:
            mime: Type, e.g. ``image/gif``.

        Returns:
            ``(name, command)`` pairs sorted by name, one per command; hidden
            entries and programs whose ``TryExec`` is missing left out.
        """
        result: dict[str, str] = {}
        for entry in self.entries().values():
            if entry.get("Type", "Application") != "Application" or entry.get("Hidden") == "true":
                continue
            if mime not in [item.strip() for item in entry.get("MimeType", "").split(";")]:
                continue
            if entry.get("TryExec") and not shutil.which(entry["TryExec"]):
                continue
            command = self.command(entry.get("Exec", ""))
            if command:
                result.setdefault(command, entry.get("Name") or command)
        return sorted(((name, command) for command, name in result.items()), key=lambda pair: pair[0].lower())
