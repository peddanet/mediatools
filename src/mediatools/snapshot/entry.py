"""One state of the backed-up source on the disk: base, snapshot or unfinished sync."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SnapshotEntry:
    """A state that can be listed, opened and restored.

    Attributes:
        name: ``base``, a snapshot such as ``alpha.0`` or ``stand0``, or ``.sync``.
        kind: ``base`` (permanent, never rotated), ``snapshot`` or ``sync``
            (copy of the newest run that is not rotated yet).
        when: Modification time of the state's folder.
        path: Folder that holds the source's files in this state.
    """

    name: str
    kind: str
    when: datetime
    path: str

    def line(self) -> str:
        """Format the entry for ``snapshot list`` (tab separated).

        Returns:
            ``name<TAB>kind<TAB>YYYY-MM-DD HH:MM<TAB>path``.
        """
        return "\t".join((self.name, self.kind, self.when.strftime("%Y-%m-%d %H:%M"), self.path))
