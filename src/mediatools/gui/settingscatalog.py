"""The sections and fields of the Settings dialog."""
from __future__ import annotations

from mediatools.gui.appearance import Appearance
from mediatools.gui.settingfield import SettingField
from mediatools.shrink.encoder import HevcEncoder


class SettingsCatalog:
    """Sorts every key of ``mediatools.ini`` into a section of the dialog.

    Every key of :attr:`Config.TEMPLATE` has exactly one field here; a test
    compares both, so a key added to the template without a field is
    noticed. Two further sections have no keys: *Privacy* (the deny and
    allow list of the privacy scan) and *Folders* (``mediatools where``).

    Attributes:
        SECTIONS: Section title and its fields, in the order of the list.
        INFO_SECTIONS: Sections without INI keys, shown after the others.
    """

    SECTIONS: tuple[tuple[str, tuple[SettingField, ...]], ...] = (
        ("Collection", (
            SettingField("collection", "root", "Collection folder", "path",
                         "used by every command that is called without a folder"),
            SettingField("sync", "source", "Source of sync", "path",
                         "empty = the collection folder"),
        )),
        ("Shrink: videos", (
            SettingField("shrink", "jobs", "Videos at the same time", "integer",
                         "when --jobs is not given", minimum=1, empty=False),
            SettingField("shrink", "preset", "libx265 preset", "choice",
                         "faster encodes quicker, slower compresses more",
                         choices=HevcEncoder.PRESETS, empty=False),
            SettingField("shrink", "db_name", "Database file name", "fixed",
                         "change it with Maintenance > Rename databases... "
                         "(renames the existing databases too)"),
        )),
        ("Shrink: GIFs", (
            SettingField("shrink", "gif_jobs", "GIFs at the same time", "integer",
                         "when --jobs is not given; empty = a quarter of the CPU threads",
                         minimum=1),
        )),
        ("Broken and backup", (
            SettingField("broken", "backup", "Backup of the home folder", "path",
                         "intact copies for repair; empty = no repair and no deletion"),
            SettingField("broken", "backup_of", "Folder the backup mirrors", "path",
                         "empty = your home folder"),
            SettingField("broken", "downloader_db", "Downloader database", "relative",
                         "relative to a unit folder, e.g. Metadata/media.db; empty = off"),
            SettingField("broken", "volume", "Player volume (%)", "integer",
                         "start volume in the review", minimum=0, maximum=100),
        )),
        ("Flatten", (
            SettingField("flatten", "abbreviations", "Folder abbreviations", "abbreviations",
                         "Name=Abbreviation, comma separated"),
        )),
        ("Snapshot", (
            SettingField("snapshot", "source", "Folder to back up", "path"),
            SettingField("snapshot", "disk", "Mount point of the backup disk", "path",
                         "ext4 or btrfs"),
            SettingField("snapshot", "root", "Snapshot folder on the disk", "relative",
                         "relative to the disk", empty=False),
            SettingField("snapshot", "base", "Permanent base on the disk", "fixed",
                         "set by Jobs > snapshot... (Set base)"),
            SettingField("snapshot", "retain_alpha", "Keep: every run", "integer",
                         minimum=1, empty=False),
            SettingField("snapshot", "retain_beta", "Keep: weekly", "integer",
                         minimum=0, empty=False),
            SettingField("snapshot", "retain_gamma", "Keep: monthly", "integer",
                         minimum=0, empty=False),
            SettingField("snapshot", "retain_delta", "Keep: yearly", "integer",
                         minimum=0, empty=False),
            SettingField("snapshot", "exclude", "Exclude patterns", "text",
                         "rsync patterns, comma separated"),
            SettingField("snapshot", "max_deletions", "Abort above deletions", "integer",
                         "files removed from the newest snapshot", minimum=0, empty=False),
        )),
        ("Appearance", (
            SettingField("gui", "scale", "Text size", "number", "1.0 = 10 pt",
                         minimum=Appearance.MIN_SCALE, maximum=Appearance.MAX_SCALE, empty=False),
            SettingField("gui", "theme", "Colour scheme", "choice",
                         "auto follows the desktop", choices=Appearance.THEMES,
                         empty=False),
            SettingField("gui", "desktop_entry", "Keep the application menu entry", "flag",
                         "put it back if it is missing", off="no"),
        )),
        ("Review", (
            SettingField("review", "gif_viewer", "GIF viewer", "program",
                         "plays the GIF in the review; xdg-open = the desktop's default",
                         empty=False, mime="image/gif"),
            SettingField("review", "video_player", "Video player", "program",
                         "plays the video in the review", empty=False, mime="video/mp4"),
        )),
        ("Update", (
            SettingField("update", "yes", "Apply archives without asking", "flag",
                         "same as mediatools update --yes; its guards still stop"),
        )),
    )

    INFO_SECTIONS = ("Privacy", "Folders")

    @classmethod
    def titles(cls) -> list[str]:
        """Return all section titles in the order of the list.

        Returns:
            Titles of the key sections, then of the info sections.
        """
        return [title for title, _fields in cls.SECTIONS] + list(cls.INFO_SECTIONS)

    @classmethod
    def fields(cls) -> list[SettingField]:
        """Return every field of every section.

        Returns:
            Fields in the order of the list.
        """
        return [field for _title, fields in cls.SECTIONS for field in fields]
