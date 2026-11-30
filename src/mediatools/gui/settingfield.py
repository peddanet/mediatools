"""One value of ``mediatools.ini`` as a field of the Settings dialog."""
from __future__ import annotations

import os
import shlex
import shutil
from dataclasses import dataclass

from mediatools.core.config import Config


@dataclass(frozen=True)
class SettingField:  # pylint: disable=too-many-instance-attributes
    """Describes one INI key: label, kind of input and the allowed values.

    The checks are the same the commands apply when they read the value
    (:meth:`Config.integer`, :meth:`Config.parse_abbreviations`, the preset
    list of the encoder ...), so the dialog refuses exactly what a command
    would refuse later.

    Attributes:
        section: INI section.
        key: Key inside the section.
        label: Text in front of the input.
        kind: ``text``, ``path``, ``integer``, ``number``, ``choice``,
            ``flag``, ``abbreviations``, ``relative``, ``program`` (a command
            the file path is added to; since 1.28.0) or ``fixed`` (shown but
            not changed here).
        hint: Short explanation below the input.
        choices: Allowed values of a ``choice``.
        minimum: Smallest allowed number, or None.
        maximum: Largest allowed number, or None.
        empty: True if the value may be empty (the command then uses its default).
        off: Value written when a ``flag`` is cleared (``""`` or ``no``).
        mime: File type a ``program`` opens (its choices are the programs
            that declare it).
    """

    section: str
    key: str
    label: str
    kind: str = "text"
    hint: str = ""
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    empty: bool = True
    off: str = ""
    mime: str = ""

    @property
    def name(self) -> str:
        """Return ``section.key`` (the form of ``mediatools config --set``).

        Returns:
            Dotted name.
        """
        return f"{self.section}.{self.key}"

    def check(self, value: str) -> str | None:
        """Check a value the user entered.

        Args:
            value: Entered text (stripped by the caller).

        Returns:
            An explanation if the value is not allowed, else None.
        """
        if not value:
            return None if self.empty else "must not be empty"
        if self.kind in ("integer", "number"):
            return self._check_number(value)
        return self._check_text(value)

    def _check_text(self, value: str) -> str | None:
        """Check a value of the kinds that are not numbers.

        Args:
            value: Entered text, not empty.

        Returns:
            An explanation if the value is not allowed, else None.
        """
        if self.kind == "choice" and value not in self.choices:
            return "one of: " + ", ".join(self.choices)
        if self.kind == "abbreviations":
            try:
                Config.parse_abbreviations(value)
            except SystemExit:
                return "expected Name=Abbreviation, comma separated"
        if self.kind == "relative" and (os.path.isabs(value) or ".." in value.split("/")):
            return "must be relative (no leading /, no ..)"
        if self.kind == "program":
            try:
                shlex.split(value)
            except ValueError:
                return "unbalanced quotes"
        return None

    def _check_number(self, value: str) -> str | None:
        """Check an ``integer`` or ``number`` value and its range.

        Args:
            value: Entered text, not empty.

        Returns:
            An explanation if the value is not allowed, else None.
        """
        try:
            number = int(value) if self.kind == "integer" else float(value)
        except ValueError:
            return "must be a whole number" if self.kind == "integer" else "must be a number"
        if self.minimum is not None and number < self.minimum:
            return f"at least {self.minimum:g}"
        if self.maximum is not None and number > self.maximum:
            return f"at most {self.maximum:g}"
        return None

    def warning(self, value: str) -> str | None:
        """Return a note that does not stop saving (a missing folder or program).

        Args:
            value: Entered text.

        Returns:
            The note, or None.
        """
        if self.kind == "path" and value and not os.path.exists(os.path.expanduser(value)):
            return "does not exist (yet)"
        if self.kind == "program" and value and self.check(value) is None \
                and not shutil.which(shlex.split(value)[0]):
            return "not found on the search path"
        return None
