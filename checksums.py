"""File checksums for verified downloads (models fetched on the owner's request are pinned to a published SHA-256)."""

import hashlib


def file_sha256(path) -> str:
    """The SHA-256 of a file (hex), read in 1 MB pieces."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
