"""Cache of SHA-256 digests keyed by path, size and modification time."""
from __future__ import annotations

from typing import Any

from mediatools.core.durationcache import DurationCache


class HashCache(DurationCache):
    """Remembers full-file SHA-256 digests, invalidated by size and mtime.

    Same file format and merge-on-save behaviour as :class:`DurationCache`
    (``path<TAB>size<TAB>mtime_ns<TAB>digest``); the value is kept as text.
    """

    @staticmethod
    def parse(text: str) -> Any:
        """Keep a stored digest as text.

        Args:
            text: Value column of the TSV file.

        Returns:
            The digest, or None for an empty value.
        """
        return text or None

    @staticmethod
    def format(value: Any) -> str:
        """Write a digest.

        Args:
            value: Digest or None.

        Returns:
            The digest, or an empty string.
        """
        return value or ""
