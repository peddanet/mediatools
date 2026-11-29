"""Identifying parts of a file name: IDs, hashes, recording time stamps."""
from __future__ import annotations

import os
import re


class NameTokens:
    """Extracts the parts of a file name that identify one recording.

    Two files sharing such a part are *likely* the same video, even when one
    carries an added prefix or was re-encoded. A token is

    * a recording time stamp ``YYYYMMDD`` + ``HHMMSS`` (with or without a
      separator), stored as 14 digits, or
    * a run of at least :attr:`MIN_LENGTH` letters and digits that contains
      at least :attr:`MIN_DIGITS` digits and is neither a bare date
      (``YYYYMMDD``) nor a word followed by a year (``party2023``) -
      typical IDs and hash fragments; purely numeric runs need 10 digits.

    Words without digits ("video", "final") and short numbers never count.
    """

    MIN_LENGTH = 8
    MIN_DIGITS = 3
    STAMP = re.compile(r"(?<!\d)((?:19|20)\d{6})[_\- ]?(\d{6})(?!\d)")
    WORD = re.compile(r"[A-Za-z0-9]+")
    DATE = re.compile(r"(?:19|20)\d{6}")
    WORD_YEAR = re.compile(r"[A-Za-z]+(?:19|20)\d\d")

    @classmethod
    def of(cls, path: str) -> frozenset[str]:
        """Return the identifying tokens of a file name.

        Args:
            path: File path or name.

        Returns:
            Tokens (time stamps as 14 digits, others lower-case).
        """
        stem = os.path.splitext(os.path.basename(path))[0]
        tokens = {date + time for date, time in cls.STAMP.findall(stem)}
        for word in cls.WORD.findall(stem):
            if cls.identifies(word):
                tokens.add(word.lower())
        return frozenset(tokens)

    @classmethod
    def identifies(cls, word: str) -> bool:
        """Tell whether one word of a name identifies a recording.

        Args:
            word: Run of letters and digits.

        Returns:
            True for IDs and hash fragments (see the class description);
            purely numeric words need at least 10 digits.
        """
        if len(word) < cls.MIN_LENGTH or sum(c.isdigit() for c in word) < cls.MIN_DIGITS:
            return False
        if cls.DATE.fullmatch(word) or cls.WORD_YEAR.fullmatch(word):
            return False
        return not word.isdigit() or len(word) >= 10
