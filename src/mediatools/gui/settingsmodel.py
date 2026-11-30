"""Values of the Settings dialog: load, check, save (no Tk)."""
from __future__ import annotations

import configparser
from typing import Callable

from mediatools.core.config import Config
from mediatools.gui.settingfield import SettingField
from mediatools.gui.settingscatalog import SettingsCatalog


class SettingsModel:
    """Loads the values of all fields and writes only the changed ones.

    Saving checks every value first and writes nothing if one is not
    allowed. Each changed key is written with :meth:`Config.set_value`, so
    the comments and the layout of the file stay as they are.

    Attributes:
        config_factory: Creates a :class:`Config` (replaceable in tests).
        loaded: Values by ``section.key`` as read by :meth:`load`.
        error: Why the file could not be read, or an empty text.
    """

    def __init__(self, config_factory: Callable[[], Config] = Config):
        """Bind to the configuration file and read it.

        Args:
            config_factory: Callable without arguments that returns a :class:`Config`.
        """
        self.config_factory = config_factory
        self.loaded: dict[str, str] = {}
        self.error = ""
        self.load()

    def load(self) -> dict[str, str]:
        """Read the current values (file plus defaults).

        A file that the INI parser cannot read leaves :attr:`loaded` empty
        and explains the problem in :attr:`error`: the dialog then offers
        only *Edit file...*.

        Returns:
            Values by ``section.key``.
        """
        try:
            config = self.config_factory()
        except configparser.Error as exc:
            self.loaded, self.error = {}, str(exc).splitlines()[0]
            return self.loaded
        self.error = ""
        self.loaded = {field.name: config.get(field.section, field.key)
                       for field in SettingsCatalog.fields()}
        return self.loaded

    @property
    def path(self) -> str:
        """Return the location of the configuration file.

        Returns:
            Absolute path.
        """
        return self.config_factory().path if not self.error else ""

    @staticmethod
    def problems(values: dict[str, str]) -> dict[str, str]:
        """Check entered values.

        Args:
            values: Entered values by ``section.key``.

        Returns:
            Explanation by ``section.key`` for every value that is not allowed.
        """
        result = {}
        for field in SettingsCatalog.fields():
            if field.name in values:
                problem = field.check(values[field.name].strip())
                if problem:
                    result[field.name] = problem
        return result

    def changes(self, values: dict[str, str]) -> dict[str, str]:
        """Return the values that differ from the loaded ones.

        ``fixed`` fields never count as changed.

        Args:
            values: Entered values by ``section.key``.

        Returns:
            Changed values by ``section.key`` (stripped).
        """
        fixed = {field.name for field in SettingsCatalog.fields() if field.kind == "fixed"}
        return {name: value.strip() for name, value in values.items()
                if name in self.loaded and name not in fixed
                and value.strip() != self.loaded[name]}

    @staticmethod
    def flag_text(field: SettingField, ticked: bool, loaded: str) -> str:
        """Return the INI value of a ``flag`` field.

        A cleared flag keeps a loaded value other than ``yes`` (so an
        unchanged flag is no change).

        Args:
            field: The flag.
            ticked: State of the check box.
            loaded: Value read from the file.

        Returns:
            ``yes``, the loaded value or :attr:`SettingField.off`.
        """
        if ticked:
            return "yes"
        return loaded if loaded != "yes" else field.off

    def save(self, values: dict[str, str]) -> list[str]:
        """Check all values and write the changed ones.

        Args:
            values: Entered values by ``section.key``.

        Returns:
            Names of the written keys (empty if nothing changed).

        Raises:
            ValueError: If a value is not allowed or the file cannot be
                read; nothing is written then.
        """
        if self.error:
            raise ValueError("the file cannot be read: " + self.error)
        problems = self.problems(values)
        if problems:
            raise ValueError("; ".join(f"{name}: {text}" for name, text in problems.items()))
        changed = self.changes(values)
        config = self.config_factory()
        for name, value in changed.items():
            section, key = name.split(".", 1)
            config.set_value(section, key, value)
        self.load()
        return list(changed)
