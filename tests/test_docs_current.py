"""The documentation belongs to the code of the same commit (tools/docs_state.py).

The first test runs every check of :class:`DocsState` on the repository: a
change that leaves the API reference, a diagram, a PDF or a name behind fails
the gate ``tests`` with the file and the command to run. The other tests
check the checks on a small invented repository.
"""
import argparse
import hashlib
import sys
import types
from pathlib import Path

import pytest

from docs_state import DOCUMENTS, MANIFEST, DocsState
from gen_docs import DocGenerator

HANDBOOK = "tree: alpha.py\n`demo run` and its alias `go`, option --fast\n"


@pytest.mark.parametrize("check", DocsState.CHECKS)
def test_documentation_is_current(check: str) -> None:
    """Nothing in the documentation of this repository is outdated or missing.

    Args:
        check: Name of the check.
    """
    found = DocsState().problems(check)
    assert not found, "\n" + "\n".join(found)


def write(root: Path, path: str, text: str | bytes) -> None:
    """Write a file below a root, creating its folders.

    Args:
        root: Repository root.
        path: Path relative to the root.
        text: Content.
    """
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        file.write_bytes(text)
    else:
        file.write_text(text, encoding="utf-8")


@pytest.fixture(name="repo")
def fixture_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DocsState:
    """Build an invented repository whose documentation is complete.

    Args:
        tmp_path: Temporary directory.
        monkeypatch: Removes the invented modules after the test.

    Returns:
        The state of that repository.
    """
    write(tmp_path, "src/demo/__init__.py", "")
    write(tmp_path, "src/demo/alpha.py", "class Alpha:\n    pass\n\n\nclass _Hidden:\n    pass\n")
    parser = argparse.ArgumentParser()
    parser.add_argument("--fast", help="quick")
    parser.add_argument("--inner", help=argparse.SUPPRESS)
    sub = parser.add_subparsers()
    sub.add_parser("run", aliases=["go"])
    cli = types.ModuleType("demo.cli")
    setattr(cli, "Cli", lambda: types.SimpleNamespace(parser=parser))
    monkeypatch.setitem(sys.modules, "demo.cli", cli)
    write(tmp_path, "docs/handbook.md", HANDBOOK)
    write(tmp_path, "docs/developer.md", "| `Alpha` | a class | and `_Hidden` |\n")
    return DocsState(tmp_path, "demo")


def test_names_found_and_missing(repo: DocsState) -> None:
    """Every module, class, command and visible option must be named.

    Args:
        repo: The invented repository.
    """
    assert repo.modules() == ["src/demo/alpha.py"]
    assert repo.classes() == ["Alpha", "_Hidden"]
    assert repo.command_line() == (["go", "run"], ["--fast"])
    assert not repo.names()
    write(repo.root, "docs/handbook.md", "nothing, not even BetaAlpha.py or --faster\n")
    write(repo.root, "docs/developer.md", "`BigAlpha`\n")
    found = repo.names()
    assert [line.split(": ", 1)[1].split(" is ")[0] for line in found] == [
        "module alpha.py (src/demo/alpha.py)", "class Alpha", "class _Hidden",
        "command `demo go`", "command `demo run`", "option --fast"]


def test_generated_files_compared(repo: DocsState, monkeypatch: pytest.MonkeyPatch) -> None:
    """A generated file that differs from the generator's output is reported.

    Args:
        repo: The invented repository.
        monkeypatch: Replaces the generator.
    """
    fake = types.ModuleType("gen_docs")
    outputs = {"docs/api.md": "reference\n", "docs/img/uml_x.mmd": "classDiagram\n"}
    setattr(fake, "DocGenerator", lambda: types.SimpleNamespace(outputs=lambda: outputs))
    monkeypatch.setitem(sys.modules, "gen_docs", fake)
    write(repo.root, "docs/api.md", "reference\n")
    assert [line.split(":")[0] for line in repo.generated()] == ["docs/img/uml_x.mmd"]
    write(repo.root, "docs/img/uml_x.mmd", "classDiagram\n")
    assert not repo.generated()


def test_images_follow_their_sources(repo: DocsState) -> None:
    """A changed source, a missing PNG and a vanished source are reported.

    Args:
        repo: The invented repository.
    """
    write(repo.root, "docs/img/flow.mmd", "graph TD\n")
    write(repo.root, "docs/img/lanes.svg", "<svg/>\n")
    assert repo.stale_images() == ["docs/img/flow.mmd", "docs/img/lanes.svg"]
    write(repo.root, "docs/img/flow.png", b"png")
    repo.record_images()
    digest = hashlib.sha256(b"graph TD\n").hexdigest()
    assert (repo.root / MANIFEST).read_text(encoding="utf-8").startswith(f"{digest}  flow.mmd\n")
    assert repo.stale_images() == ["docs/img/lanes.svg"]        # recorded, but no PNG
    write(repo.root, "docs/img/lanes.png", b"png")
    assert not repo.images()
    write(repo.root, "docs/img/flow.mmd", "graph LR\n")
    (repo.root / "docs/img/lanes.svg").unlink()
    found = repo.images()
    assert len(found) == 2 and found[0].startswith("docs/img/flow.mmd:")
    assert "docs/img/lanes.svg is listed but does not exist" in found[1]


def test_pdf_carries_the_stamp_of_its_sources(repo: DocsState) -> None:
    """A PDF counts only with the hash of its Markdown and of every image in it.

    Args:
        repo: The invented repository.
    """
    write(repo.root, "docs/handbook.md", "text ![a flow](img/flow.png){width=80%}\n")
    write(repo.root, "docs/img/flow.png", b"one")
    first = repo.stamp("handbook")
    assert first.startswith("source-sha256: ") and len(first) == 15 + 64
    for name in DOCUMENTS:
        write(repo.root, f"docs/{name}.pdf", f"<< /Subject ({repo.stamp(name)}) >>".encode())
    assert not repo.pdf()
    write(repo.root, "docs/img/flow.png", b"two")                 # the image changed
    assert repo.stamp("handbook") != first
    assert repo.stale_pdfs() == ["handbook"]
    write(repo.root, "docs/api.md", "new reference\n")            # second source of developer
    (repo.root / "docs/eta.pdf").unlink()
    assert repo.stale_pdfs() == ["handbook", "developer", "eta"]
    assert repo.pdf()[1].startswith("docs/developer.pdf: not built from the committed "
                                    "docs/developer.md + docs/api.md")


def test_subject_reader() -> None:
    """The reader understands a plain string and a UTF-16 hex string."""
    assert DocsState.pdf_subject(b"<< /Subject (source-sha256: ab) >>") == "source-sha256: ab"
    hexed = ("feff" + "source".encode("utf-16-be").hex()).encode()
    assert DocsState.pdf_subject(b"<</Subject<" + hexed + b">>>") == "source"
    assert DocsState.pdf_subject(b"<</Subject<" + b"ab".hex().encode() + b">>>") == "ab"
    assert DocsState.pdf_subject(b"%PDF-1.5 stream\nnot compressed endstream") is None


def test_titles_without_release_and_date(repo: DocsState) -> None:
    """A release number or a date in the title block of a living document is reported.

    Args:
        repo: The invented repository.
    """
    write(repo.root, "docs/handbook.md", '---\ntitle: "demo -- Handbook"\nlang: en-GB\n---\n1.2.3\n')
    write(repo.root, "docs/developer.md", '---\ntitle: "demo 1.2.3"\ndate: 2026-11-09\n---\n')
    found = repo.titles()
    assert len(found) == 2 and all(line.startswith("docs/developer.md: ") for line in found)
    assert "title 'demo 1.2.3'" in found[0] and "date '2026-11-09'" in found[1]


def test_command_line(repo: DocsState, capsys: pytest.CaptureFixture[str],
                      monkeypatch: pytest.MonkeyPatch) -> None:
    """The script lists what is outdated, prints stamps and writes the manifest.

    Args:
        repo: The invented repository.
        capsys: Captured output.
        monkeypatch: Replaces the generator.
    """
    fake = types.ModuleType("gen_docs")
    setattr(fake, "DocGenerator", lambda: types.SimpleNamespace(outputs=lambda: {}))
    monkeypatch.setitem(sys.modules, "gen_docs", fake)
    write(repo.root, "docs/img/flow.mmd", "graph TD\n")
    assert repo.main(["stale"]) == 0
    assert capsys.readouterr().out == "docs/img/flow.mmd"
    assert repo.main(["stale-pdf"]) == 0
    assert capsys.readouterr().out == "\n".join(DOCUMENTS)
    assert repo.main(["stamp", "eta"]) == 0
    assert capsys.readouterr().out == repo.stamp("eta") + "\n"
    assert repo.main([]) == 1
    assert "docs/eta.pdf: not built" in capsys.readouterr().out
    write(repo.root, "docs/img/flow.png", b"png")
    assert repo.main(["record"]) == 0
    for name in DOCUMENTS:
        write(repo.root, f"docs/{name}.pdf", f"<< /Subject ({repo.stamp(name)}) >>".encode())
    assert repo.main(["check"]) == 0
    assert capsys.readouterr().out == "documentation is current\n"


class Written:
    """A class with one written method, for the generator tests."""

    def work(self, release: str = "0.0.0") -> str:
        """Return the release.

        Args:
            release: A release number.

        Returns:
            The same text.
        """
        return release


def test_generator_is_independent_of_python_and_release() -> None:
    """Written methods first, generated ones in a fixed order, no release number."""
    generator = DocGenerator()
    generated = {name: eval(f"lambda self: {number}")       # pylint: disable=eval-used  # no source file
                 for number, name in enumerate(("__replace__", "__hash__", "__zz__", "__init__"))}
    klass = type("Sample", (Written,), {"work": Written.work, **generated})
    assert [name for name, _func in generator.methods(klass)] == ["work", "__init__", "__hash__", "__zz__"]
    assert generator.signature("work", Written.work) == "work(self, release: str = '0.0.0') -> str"
    generator.version = "0.0.0"
    assert generator.signature("work", Written.work) == "work(self, release: str = __version__) -> str"
    assert sorted(generator.outputs())[0] == "docs/api.md"
