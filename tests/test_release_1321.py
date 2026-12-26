"""Release 1.32.1: the form scrolls; Close of the job dialog asks about unused changes."""
import tkinter as tk
from pathlib import Path

from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_release_1131 import parse
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.gui.appearance import Appearance
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.commandform import CommandForm
from mediatools.gui.consoleview import ConsoleView
from mediatools.gui.jobdialog import JobDialog
from mediatools.shrink.shrinkqueue import ShrinkQueue


def shrink_spec() -> object:
    """Return the shrink command of the GUI catalog.

    Returns:
        Its CommandSpec.
    """
    return {s.name: s for s in CommandCatalog(Cli().parser).commands()}["shrink"]


def test_form_scrolls(root: tk.Tk, datadir: Path) -> None:
    """In a small window the fields scroll by wheel; the buttons stay outside the scrolling part.

    Args:
        root: Main window (fixture).
        datadir: Data directory (fixture).
    """
    del datadir
    window = tk.Toplevel(root)
    window.geometry("700x250")
    form = CommandForm(window, shrink_spec(), ConsoleView(window))
    form.frame.pack(fill="both", expand=True)
    window.update()
    assert form.body.winfo_reqheight() > form.canvas.winfo_height()           # taller than the view
    assert form.canvas.yview()[0] == 0.0
    assert form.scroll(3) == "break" and form.canvas.yview()[0] > 0.0
    form.scroll(-30)
    assert form.canvas.yview()[0] == 0.0
    tag = f"form-wheel-{id(form)}"
    entry = next(w for w in form.body.winfo_children() if w.winfo_class() == "TEntry")
    assert tag in entry.bindtags() and tag in form.body.bindtags()
    combo = next(w for w in form.body.winfo_children() if w.winfo_class() == "TCombobox")
    assert tag not in combo.bindtags()                                         # wheel picks a value there
    window.event_generate("<Configure>")
    entry.event_generate("<Button-5>")
    window.update()
    assert form.canvas.yview()[0] > 0.0
    Appearance(root, Config()).apply()
    assert form.canvas.cget("background") == Appearance(root, Config()).colors["bg"]   # follows the theme
    window.geometry("700x2000")
    window.update()
    start = form.canvas.yview()[0]
    form.scroll(1)
    assert form.canvas.yview()[0] == start                                     # all visible: no scrolling
    window.destroy()


def test_close_asks_about_unused_changes(root: tk.Tk, tmp_path: Path, datadir: Path) -> None:
    """Close hides at once without changes; with changes it queues, drops or stays open.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory.
        datadir: Data directory (fixture).
    """
    del datadir
    queue = ShrinkQueue(str(tmp_path / "q.json"))
    dialog = JobDialog(root, shrink_spec(), ConsoleView(root), parse, queue=queue, ask=lambda _t, _x: True)
    asked: list[str] = []
    answers: list[bool | None] = []

    def ask(title: str, text: str) -> bool | None:
        """Note the question and give the next answer.

        Args:
            title: Ignored.
            text: The question.

        Returns:
            The next answer.
        """
        del title
        asked.append(text)
        return answers.pop(0)

    dialog.ask_close = ask
    folder = tmp_path / "v"
    folder.mkdir()
    dialog.open()
    assert dialog.close() and not asked and dialog.window.state() == "withdrawn"
    dialog.open()
    dialog.form.set_value("path", str(folder))
    answers[:] = [None]
    assert not dialog.close() and dialog.window.state() != "withdrawn"         # Cancel: stays open
    answers[:] = [False]
    assert dialog.close() and dialog.form.values()["path"] != str(folder)      # No: changes dropped
    assert not queue.entries()
    dialog.open()
    dialog.form.set_value("path", str(folder))
    answers[:] = [True]
    assert dialog.close() and queue.entries()[0]["args"][0] == str(folder)     # Yes: queued
    assert "add the job to the queue" in asked[-1]
    dialog.open(1, [str(folder)])
    dialog.form.set_value("jobs", "3")
    answers[:] = [True]
    assert dialog.close() and "save the changed waiting job" in asked[-1]
    args = queue.entries()[0]["args"]
    assert args[args.index("--jobs") + 1] == "3"
    dialog.open()
    dialog.form.set_value("path", "")
    dialog.form.set_value("jobs", "4")
    answers[:] = [True]
    assert not dialog.close() and "not taken" in dialog.status.get()           # cannot queue: stays open
    dialog.form.started()                                                      # Run started it
    assert dialog.close()
