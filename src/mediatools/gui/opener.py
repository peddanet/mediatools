"""Opens files and folders with the desktop's default application."""
from __future__ import annotations

import shlex
import shutil
import subprocess
import threading


class Opener:
    """Hands a path to ``xdg-open`` or to a chosen program (file manager, viewer, player).

    Attributes:
        program: The program, or None if it is not installed.
        args: Words between the program and the path (e.g. ``run org.x.App``
            of ``flatpak run org.x.App``).
        label: Name of the program for messages.
    """

    def __init__(self, program: str | None = None, args: tuple[str, ...] = (), label: str = "xdg-open"):
        """Find the opener.

        Args:
            program: Program to use; ``xdg-open`` from the search path if None.
            args: Words put between the program and the path.
            label: Name of the program for messages.
        """
        self.program = program or shutil.which("xdg-open")
        self.args = args
        self.label = label

    @classmethod
    def from_command(cls, command: str) -> Opener:
        """Build an opener from a command line such as ``flatpak run org.x.App``.

        Args:
            command: Program and its arguments; the path is added at the end.
                Empty means ``xdg-open``.

        Returns:
            The opener; its :attr:`program` is None if the program is not found.
        """
        try:
            words = shlex.split(command)
        except ValueError:
            words = []
        if not words or words == ["xdg-open"]:
            return cls()
        opener = cls(words[0], tuple(words[1:]), words[0])
        opener.program = shutil.which(words[0])         # None: open() says it is missing
        return opener

    def open(self, path: str) -> str:
        """Open a path without waiting for the application.

        Args:
            path: File or folder.

        Returns:
            Message for the GUI.
        """
        if not self.program:
            return f"{self.label} is not installed - cannot open " + path
        child = subprocess.Popen([self.program, *self.args, path],  # pylint: disable=consider-using-with
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
        # collect the exit status in the background (no zombie process)
        threading.Thread(target=child.wait, daemon=True).start()
        return "opened " + path
