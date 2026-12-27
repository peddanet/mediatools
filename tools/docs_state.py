#!/usr/bin/env python3
"""Tell whether the documentation still belongs to the code it describes.

The documentation of a release is checked in five ways, each with
one check here:

* ``generated`` - files written by ``tools/gen_docs.py`` (API reference,
  class diagrams) equal what the generator writes now.
* ``names`` - every module is named in the handbook, every class in the
  developer documentation, every command and option of the command line in
  the handbook.
* ``images`` - every diagram source in ``docs/img`` (``.mmd``, ``.svg``) was
  rendered to its ``.png`` in its present form (``docs/img/sources.sha256``).
* ``pdf`` - every PDF was built from the committed Markdown and images; the
  build writes their SHA-256 into the subject field of the PDF.
* ``titles`` - no release number or date in the title block of a living
  document; it would be outdated with the next release.

``tests/test_docs_current.py`` runs every check in the gate ``tests``, so a
change that leaves the documentation behind cannot be released.
``tools/build_docs.sh`` brings everything up to date with one command.

Usage::

    python3 tools/docs_state.py              # list what is outdated (exit 1)
    python3 tools/docs_state.py stamp NAME   # print the stamp of a document
    python3 tools/docs_state.py stale        # image sources to render again
    python3 tools/docs_state.py record       # write docs/img/sources.sha256
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib
import re
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = {"handbook": ("docs/handbook.md",),
             "developer": ("docs/developer.md", "docs/api.md"),
             "ci-guide": ("docs/ci-guide.md",),
             "eta": ("docs/eta.md",)}
LIVING = ("handbook", "developer")       # follow every release; the others describe one state
MANIFEST = "docs/img/sources.sha256"
BUILD_HINT = "run tools/build_docs.sh and commit the result"


class DocsState:
    """Compares the documentation of a repository with its code.

    Attributes:
        root: Repository root.
        package: Name of the Python package below ``src``.
    """

    CHECKS = ("generated", "names", "images", "pdf", "titles")

    def __init__(self, root: Path = ROOT, package: str = "mediatools"):
        """Remember the repository.

        Args:
            root: Repository root.
            package: Name of the Python package below ``src``.
        """
        self.root = root
        self.package = package

    def _text(self, path: str) -> str:
        """Read a text file below the root.

        Args:
            path: Path relative to the root.

        Returns:
            The content; empty when the file is missing.
        """
        file = self.root / path
        return file.read_text(encoding="utf-8") if file.is_file() else ""

    # --- generated files ---------------------------------------------------------

    def generated(self) -> list[str]:
        """Compare the generated files with the generator.

        Returns:
            One line per file that differs from what ``gen_docs.py`` writes.
        """
        outputs = importlib.import_module("gen_docs").DocGenerator().outputs()
        return [f"{path}: differs from the output of tools/gen_docs.py - {BUILD_HINT}"
                for path, text in sorted(outputs.items()) if self._text(path) != text]

    # --- names -------------------------------------------------------------------

    def modules(self) -> list[str]:
        """List the modules of the package.

        Returns:
            Sorted paths relative to the root, without ``__init__`` and ``__main__``.
        """
        files = (self.root / "src" / self.package).rglob("*.py")
        return sorted(str(file.relative_to(self.root)) for file in files
                      if file.name not in ("__init__.py", "__main__.py"))

    def classes(self) -> list[str]:
        """List the classes defined at module level.

        Returns:
            Sorted class names (private ones included).
        """
        found = set()
        for module in self.modules():
            tree = ast.parse(self._text(module))
            found.update(node.name for node in tree.body if isinstance(node, ast.ClassDef))
        return sorted(found)

    def command_line(self) -> tuple[list[str], list[str]]:
        """Read commands and options from the argument parser.

        Returns:
            ``(commands, options)``: the subcommands (an alias counts when
            the handbook names it as ``alias``) and every long option that
            the help shows (hidden ones belong to the program itself).
        """
        parser = importlib.import_module(f"{self.package}.cli").Cli().parser
        commands: dict[str, argparse.ArgumentParser] = {}
        for action in parser._actions:                       # pylint: disable=protected-access
            if isinstance(action, argparse._SubParsersAction):   # pylint: disable=protected-access
                commands.update(action.choices)
        options = set()
        for sub in (parser, *commands.values()):
            for action in sub._actions:                      # pylint: disable=protected-access
                if action.help != argparse.SUPPRESS:
                    options.update(text for text in action.option_strings if text.startswith("--"))
        return sorted(commands), sorted(options - {"--help"})

    def names(self) -> list[str]:
        """Look for modules, classes, commands and options that no document names.

        Returns:
            One line per missing name.
        """
        handbook, developer = self._text("docs/handbook.md"), self._text("docs/developer.md")
        out = [f"docs/handbook.md: module {Path(module).name} ({module}) is not in the module tree"
               for module in self.modules()
               if not re.search(rf"(?<![\w.]){re.escape(Path(module).name)}\b", handbook)]
        out += [f"docs/developer.md: class {name} is not described"
                for name in self.classes() if not re.search(rf"(?<![\w.]){name}\b", developer)]
        commands, options = self.command_line()
        out += [f"docs/handbook.md: command `{self.package} {name}` is not described"
                for name in commands
                if not re.search(rf"\b{self.package} {name}\b|\balias:? `?{name}\b", handbook)]
        out += [f"docs/handbook.md: option {name} is not described"
                for name in options if not re.search(rf"(?<![\w-]){name}(?![\w-])", handbook)]
        return out

    # --- images ------------------------------------------------------------------

    def image_sources(self) -> dict[str, str]:
        """Hash every diagram source that is rendered to a PNG.

        Returns:
            Mapping of the source path (relative to the root) to its SHA-256.
        """
        folder = self.root / "docs" / "img"
        files = sorted([*folder.glob("*.mmd"), *folder.glob("*.svg")]) if folder.is_dir() else []
        return {str(file.relative_to(self.root)): hashlib.sha256(file.read_bytes()).hexdigest()
                for file in files}

    def recorded(self) -> dict[str, str]:
        """Read the manifest of the rendered sources.

        Returns:
            Mapping of the source path to the SHA-256 its PNG was rendered from.
        """
        out = {}
        for line in self._text(MANIFEST).splitlines():
            digest, _, name = line.partition("  ")
            out[f"docs/img/{name}"] = digest
        return out

    def stale_images(self) -> list[str]:
        """List the sources whose PNG is missing or older than the source.

        Returns:
            Source paths relative to the root.
        """
        recorded = self.recorded()
        return [path for path, digest in self.image_sources().items()
                if recorded.get(path) != digest
                or not (self.root / path).with_suffix(".png").is_file()]

    def record_images(self) -> None:
        """Write the manifest for the present sources (after rendering them)."""
        lines = [f"{digest}  {Path(path).name}" for path, digest in self.image_sources().items()]
        (self.root / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def images(self) -> list[str]:
        """Compare the manifest with the diagram sources.

        Returns:
            One line per source that was not rendered in its present form,
            and per manifest entry without a source.
        """
        out = [f"{path}: its PNG was not rendered from this source - {BUILD_HINT}"
               for path in self.stale_images()]
        out += [f"{MANIFEST}: {path} is listed but does not exist - {BUILD_HINT}"
                for path in sorted(set(self.recorded()) - set(self.image_sources()))]
        return out

    # --- PDF ---------------------------------------------------------------------

    def stamp(self, name: str) -> str:
        """Compute the stamp of a document: its Markdown and every image in it.

        Args:
            name: Key of :data:`DOCUMENTS`.

        Returns:
            ``source-sha256: <hash>``, the subject field its PDF must carry.
        """
        digest = hashlib.sha256()
        images = set()
        for source in DOCUMENTS[name]:
            text = self._text(source)
            digest.update(text.encode("utf-8"))
            images.update(re.findall(r"!\[[^\]]*\]\(([^)\s]+)", text))
        for image in sorted(images):
            file = self.root / "docs" / image
            digest.update(image.encode("utf-8"))
            digest.update(file.read_bytes() if file.is_file() else b"missing")
        return f"source-sha256: {digest.hexdigest()}"

    @staticmethod
    def pdf_subject(data: bytes) -> str | None:
        """Return the subject field of a PDF (plain or in a compressed object stream).

        Args:
            data: Content of the PDF file.

        Returns:
            The subject, or None when the file has none.
        """
        chunks = [data]
        for stream in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
            try:
                chunks.append(zlib.decompress(stream.group(1)))
            except zlib.error:
                continue
        for chunk in chunks:
            found = re.search(rb"/Subject\s*(<[0-9A-Fa-f\s]*>|\((?:\\.|[^\\)])*\))", chunk)
            if not found:
                continue
            value = found.group(1)
            if value.startswith(b"<"):
                raw = bytes.fromhex(re.sub(rb"\s", b"", value[1:-1]).decode())
                return raw[2:].decode("utf-16-be") if raw.startswith(b"\xfe\xff") else raw.decode("latin-1")
            return value[1:-1].decode("latin-1")
        return None

    def stale_pdfs(self) -> list[str]:
        """List the documents whose PDF does not carry the present stamp.

        Returns:
            Keys of :data:`DOCUMENTS`.
        """
        out = []
        for name in DOCUMENTS:
            file = self.root / "docs" / f"{name}.pdf"
            if not file.is_file() or self.pdf_subject(file.read_bytes()) != self.stamp(name):
                out.append(name)
        return out

    def pdf(self) -> list[str]:
        """Compare every PDF with its sources.

        Returns:
            One line per PDF that was built from other sources or is missing.
        """
        return [f"docs/{name}.pdf: not built from the committed {' + '.join(DOCUMENTS[name])} "
                f"and their images - {BUILD_HINT}" for name in self.stale_pdfs()]

    # --- titles ------------------------------------------------------------------

    def titles(self) -> list[str]:
        """Look for a release number or a date in the title block of a living document.

        Returns:
            One line per finding.
        """
        out = []
        for name in LIVING:
            path = DOCUMENTS[name][0]
            block = self._text(path).split("\n---\n", 1)[0]
            for key in ("title", "subtitle", "date"):
                found = re.search(rf'^{key}: *"?(.*?)"?$', block, re.MULTILINE)
                if found and re.search(r"\d+\.\d+\.\d+|\d{4}-\d{2}-\d{2}", found.group(1)):
                    out.append(f"{path}: {key} '{found.group(1)}' names a release or a date - "
                               "it is outdated with the next release, remove it")
        return out

    # --- all ---------------------------------------------------------------------

    def problems(self, check: str) -> list[str]:
        """Run one check.

        Args:
            check: One of :attr:`CHECKS`.

        Returns:
            What is outdated or missing; empty when the documentation is current.
        """
        return list(getattr(self, check)())

    def main(self, argv: list[str]) -> int:
        """Run the command line.

        Args:
            argv: Arguments without the program name.

        Returns:
            Exit code: 0 current (or the action done), 1 something is outdated.
        """
        parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", maxsplit=1)[0])
        parser.add_argument("action", nargs="?", default="check",
                            choices=("check", "stamp", "stale", "stale-pdf", "record"))
        parser.add_argument("name", nargs="?", choices=tuple(DOCUMENTS))
        args = parser.parse_args(argv)
        if args.action == "stamp":
            print(self.stamp(args.name or "handbook"))
        elif args.action == "stale":
            print("\n".join(self.stale_images()), end="")
        elif args.action == "stale-pdf":
            print("\n".join(self.stale_pdfs()), end="")
        elif args.action == "record":
            self.record_images()
        else:
            found = [line for check in self.CHECKS for line in self.problems(check)]
            print("\n".join(found) if found else "documentation is current")
            return 1 if found else 0
        return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    sys.path.insert(0, str(ROOT / "tools"))
    sys.exit(DocsState().main(sys.argv[1:]))
