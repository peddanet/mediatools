"""Find exact and likely duplicate videos; replace identical copies by hard links."""
from mediatools.dupes.command import DuplicatesCommand
from mediatools.dupes.finder import DuplicateFinder
from mediatools.dupes.hashcache import HashCache
from mediatools.dupes.linker import DuplicateLinker
from mediatools.dupes.nametokens import NameTokens

__all__ = ["DuplicateFinder", "DuplicateLinker", "DuplicatesCommand", "HashCache", "NameTokens"]
