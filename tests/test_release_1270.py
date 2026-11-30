"""Release 1.27.0: Settings dialog and the menu Maintenance."""
import configparser
import os
import tkinter as tk
from pathlib import Path

import pytest

from test_gui_tk import FakeOpener, fixture_root  # noqa: F401  pylint: disable=unused-import
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.gui.app import MediaToolsApp
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.formstore import FormStore
from mediatools.gui.settingfield import SettingField
from mediatools.gui.settingscatalog import SettingsCatalog
from mediatools.gui.settingsdialog import SettingsDialog, SettingsHooks
from mediatools.gui.settingsmodel import SettingsModel
from mediatools.gui.toolwindow import ToolWindow


def template_keys() -> set[str]:
    """Return every ``section.key`` of the template.

    Returns:
        Dotted names.
    """
    parser = configparser.ConfigParser(interpolation=None)
    parser.read_string(Config.TEMPLATE)
    return {f"{section}.{key}" for section in parser.sections() for key in parser[section]}


def test_every_template_key_has_exactly_one_field() -> None:
    """A key added to the template without a field (or twice) is noticed."""
    names = [field.name for field in SettingsCatalog.fields()]
    assert len(names) == len(set(names))
    assert set(names) == template_keys()
    assert SettingsCatalog.titles()[-2:] == ["Privacy", "Folders"]
    assert "Downloader folders" not in SettingsCatalog.titles()


@pytest.mark.parametrize(("field", "value", "problem"), [
    (SettingField("s", "k", "n", "integer", minimum=1, empty=False), "", "must not be empty"),
    (SettingField("s", "k", "n", "integer", minimum=1), "", None),
    (SettingField("s", "k", "n", "integer", minimum=1), "x", "must be a whole number"),
    (SettingField("s", "k", "n", "integer", minimum=1), "0", "at least 1"),
    (SettingField("s", "k", "n", "integer", maximum=100), "101", "at most 100"),
    (SettingField("s", "k", "n", "number", minimum=0.8), "1.5", None),
    (SettingField("s", "k", "n", "number"), "a", "must be a number"),
    (SettingField("s", "k", "n", "choice", choices=("a", "b")), "c", "one of: a, b"),
    (SettingField("s", "k", "n", "abbreviations"), "Videos=V, Images",
     "expected Name=Abbreviation, comma separated"),
    (SettingField("s", "k", "n", "abbreviations"), "Videos=V, Images=I", None),
    (SettingField("s", "k", "n", "relative"), "/abs", "must be relative (no leading /, no ..)"),
    (SettingField("s", "k", "n", "relative"), "a/../b", "must be relative (no leading /, no ..)"),
    (SettingField("s", "k", "n", "relative"), "Metadata/media.db", None),
    (SettingField("s", "k", "n"), "anything", None),
])
def test_field_checks(field: SettingField, value: str, problem: str | None) -> None:
    """The checks refuse what the commands would refuse.

    Args:
        field: The field.
        value: Entered text.
        problem: Expected explanation, or None.
    """
    assert field.check(value) == problem


def test_path_warning(tmp_path: Path) -> None:
    """A missing folder is a warning, not a problem.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    field = SettingField("s", "k", "n", "path")
    assert field.warning(str(tmp_path / "missing")) == "does not exist (yet)"
    assert field.warning(str(tmp_path)) is None and field.warning("") is None
    assert SettingField("s", "k", "n").warning("/missing") is None
    assert field.name == "s.k"


def test_model_saves_only_changes_and_keeps_comments() -> None:
    """Only changed keys are written; comments stay; a bad value writes nothing."""
    model = SettingsModel()
    assert model.loaded["shrink.preset"] == "medium" and model.error == ""
    values = dict(model.loaded)
    assert not model.save(values)
    assert not Config().exists()                   # nothing changed: no file written
    values["shrink.jobs"] = "0"
    values["shrink.preset"] = "slow"
    with pytest.raises(ValueError, match="shrink.jobs: at least 1"):
        model.save(values)
    assert not Config().exists()
    values["shrink.jobs"] = " 2 "
    values["shrink.db_name"] = "other.db"         # fixed: never written here
    assert sorted(model.save(values)) == ["shrink.jobs", "shrink.preset"]
    text = Path(Config().path).read_text(encoding="utf-8")
    assert "jobs = 2\n" in text and "preset = slow\n" in text and "db_name = shrink.db" in text
    assert "# libx265 preset when --preset is not given" in text
    assert model.loaded["shrink.jobs"] == "2"


def test_model_flag_text() -> None:
    """A cleared flag keeps a loaded value other than yes; an unchanged flag is no change."""
    entry = next(field for field in SettingsCatalog.fields() if field.name == "gui.desktop_entry")
    update = next(field for field in SettingsCatalog.fields() if field.name == "update.yes")
    assert SettingsModel.flag_text(entry, True, "") == "yes"
    assert SettingsModel.flag_text(entry, False, "yes") == "no"
    assert SettingsModel.flag_text(update, False, "yes") == ""
    assert SettingsModel.flag_text(entry, False, "") == ""
    assert SettingsModel.flag_text(entry, False, "no") == "no"


def test_model_unreadable_file() -> None:
    """A file the INI parser cannot read: nothing loaded, saving refused."""
    path = Path(DataDir().config_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("no section header\n", encoding="utf-8")
    model = SettingsModel()
    assert model.loaded == {} and "no section headers" in model.error and model.path == ""
    with pytest.raises(ValueError, match="cannot be read"):
        model.save({})
    assert path.read_text(encoding="utf-8") == "no section header\n"


def test_dialog_sections_save_cancel(root: tk.Tk, tmp_path: Path) -> None:
    """Pages switch, Save writes and reports, Cancel drops entries, Browse fills a path.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    calls: list[object] = []
    hooks = SettingsHooks(close=lambda: calls.append("close"),
                          saved=lambda changed, values: calls.append((changed, values["gui.theme"])),
                          choose_folder=lambda start: str(tmp_path))
    dialog = SettingsDialog(root, hooks=hooks, opener=FakeOpener())
    assert dialog.select(0) == "Collection" and dialog.pages["Collection"].winfo_manager() == "pack"
    assert dialog.select(len(SettingsCatalog.titles()) - 1) == "Folders"
    assert not dialog.pages["Collection"].winfo_manager()
    dialog.sections.selection_set("Shrink: GIFs")
    assert dialog.select() == "Shrink: GIFs"
    assert dialog.save() == [] and dialog.message.get() == "nothing changed"
    dialog.variables["shrink.jobs"].set("x")
    assert dialog.notes["shrink.jobs"].get() == "must be a whole number"
    assert dialog.save() == [] and "1 value(s) not allowed" in dialog.message.get()
    dialog.variables["shrink.jobs"].set("3")
    dialog.variables["gui.theme"].set("dark")
    dialog.variables["update.yes"].set(True)
    assert dialog.browse("collection.root") == str(tmp_path)
    assert sorted(dialog.save()) == ["collection.root", "gui.theme", "shrink.jobs", "update.yes"]
    assert calls[-1] == (["collection.root", "shrink.jobs", "gui.theme", "update.yes"], "dark")
    assert "next start or reload" in dialog.message.get()
    assert Config().get("update", "yes") == "yes" and Config().get("collection", "root") == str(tmp_path)
    dialog.variables["shrink.jobs"].set("7")
    dialog.cancel()
    assert calls[-1] == "close" and dialog.variables["shrink.jobs"].get() == "3"
    dialog.variables["broken.backup"].set(str(tmp_path / "missing"))
    assert dialog.notes["broken.backup"].get() == "does not exist (yet)"
    hooks.choose_folder = lambda start: ""
    assert dialog.browse("broken.backup") == ""


def test_dialog_privacy_folders_migrate(root: tk.Tk, monkeypatch: pytest.MonkeyPatch) -> None:
    """Privacy lists open with xdg-open (created first); folders open; nothing to move.

    Args:
        root: Main window (fixture).
        monkeypatch: Patcher (fixture).
    """
    opener = FakeOpener()
    answers: list[bool] = []
    dialog = SettingsDialog(root, hooks=SettingsHooks(ask=lambda _t, _x: answers.pop(0)), opener=opener)
    assert "missing" in dialog.privacy.get()
    dialog.edit_list("deny")
    deny = DataDir().privacy_file("deny")
    assert opener.opened == [deny] and os.path.exists(deny)
    assert "denylist" in dialog.privacy.get() and "(0 entries)" in dialog.privacy.get()
    assert "config file" in dialog.places.get("1.0", "end")
    assert dialog.open_folder(DataDir().config_dir) == "opened " + DataDir().config_dir
    assert dialog.migrate() == [] and dialog.message.get().startswith("nothing to move")
    monkeypatch.delenv(DataDir.ENV)                 # set by the conftest: the move only applies without it
    monkeypatch.setattr(DataDir, "legacy_in_use", classmethod(lambda cls: True))
    answers.append(False)
    assert dialog.migrate() == [] and not answers

    def refuse(_self: object) -> list[tuple[str, str]]:
        raise RuntimeError("target exists")
    monkeypatch.setattr("mediatools.gui.settingsdialog.DataMigration.run", refuse)
    answers.append(True)
    assert dialog.migrate() == [] and dialog.message.get() == "not moved: target exists"
    monkeypatch.setattr("mediatools.gui.settingsdialog.DataMigration.run",
                        lambda _self: [("/old/a", "/new/a")])
    answers.append(True)
    assert dialog.migrate() == ["/old/a -> /new/a"] and dialog.message.get() == "moved 1 folder(s)"


def test_dialog_unreadable_file(root: tk.Tk) -> None:
    """With an unreadable file the dialog points to Edit file... and saves nothing.

    Args:
        root: Main window (fixture).
    """
    path = Path(DataDir().config_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[broken\n", encoding="utf-8")
    dialog = SettingsDialog(root, opener=FakeOpener())
    assert dialog.message.get().startswith("cannot read the file") and "Edit file" in dialog.message.get()
    assert dialog.save() == [] and dialog.message.get().startswith("not saved:")


def test_tool_window_on_show(root: tk.Tk) -> None:
    """``on_show`` runs each time before the window is shown.

    Args:
        root: Main window (fixture).
    """
    shown: list[int] = []
    window = ToolWindow(root, "x", on_show=lambda: shown.append(1))
    window.show()
    window.show()
    assert shown == [1, 1] and window.shown()


def test_app_maintenance_menu_and_applied_appearance(root: tk.Tk, tmp_path: Path) -> None:
    """Maintenance holds Settings, the databases, files, update and the menu entry; where is gone.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    app = MediaToolsApp(root, CommandCatalog(Cli().parser), FormStore(str(tmp_path / "g.json")),
                        ask=lambda _t, _x: False, refresh_ms=0)
    assert "where" not in app.windows and "settings" in app.windows
    menubar = root.nametowidget(root.cget("menu"))
    cascades = {menubar.entrycget(index, "label"): root.nametowidget(menubar.entrycget(index, "menu"))
                for index in range(menubar.index("end") + 1)
                if menubar.type(index) == "cascade"}
    labels = {title: [menu.entrycget(index, "label") for index in range(menu.index("end") + 1)
                      if menu.type(index) == "command"]
              for title, menu in cascades.items()}
    assert labels["mediatools"] == ["Quit"]
    assert labels["Maintenance"] == ["Settings...", "Check databases...", "Rename databases...",
                                     "Log and report files...", "Update...",
                                     "Add to application menu", "Remove from application menu"]
    assert not any("privacy" in label or "where" in label or "config" in label
                   for menu in labels.values() for label in menu)
    assert app.windows["settings"].on_show is not None      # reads the file again
    assert app.windows.show("settings") and app.windows["settings"].shown()
    app.settings_saved(["gui.scale", "gui.theme"], {"gui.scale": "1.5", "gui.theme": "light"})
    assert app.appearance.scale == 1.5 and app.appearance.theme == "light"
    app.settings_saved(["shrink.jobs"], {})
    assert app.appearance.scale == 1.5
