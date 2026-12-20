"""Session-only media records and local-file import validation."""

from collections.abc import Iterable
from dataclasses import dataclass
import os
from pathlib import Path
import stat


VIDEO_EXTENSIONS = frozenset(
    {".mp4", ".m4v", ".mov", ".avi", ".mkv", ".webm", ".wmv", ".mpg", ".mpeg", ".ogv"}
)
AUDIO_EXTENSIONS = frozenset(
    {".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg", ".oga", ".wma"}
)
IMAGE_EXTENSIONS = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
)
# Lottie animations (lottie_import): a .json that holds one (checked when it is probed) or a .lottie zip.
# The window probes a "Lottie" entry with lottie_import.probe_lottie instead of ffprobe.
LOTTIE_EXTENSIONS = frozenset({".json", ".lottie"})

_MEDIA_TYPES = {
    **dict.fromkeys(VIDEO_EXTENSIONS, "Video"),
    **dict.fromkeys(AUDIO_EXTENSIONS, "Audio"),
    **dict.fromkeys(IMAGE_EXTENSIONS, "Image"),
    **dict.fromkeys(LOTTIE_EXTENSIONS, "Lottie"),
}


@dataclass(frozen=True, slots=True)
class MediaEntry:
    path: Path
    media_type: str

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True, slots=True)
class ImportIssue:
    path: str
    reason: str


@dataclass(frozen=True, slots=True)
class ImportResult:
    added: tuple[MediaEntry, ...]
    duplicates: tuple[str, ...]
    issues: tuple[ImportIssue, ...]


class MediaBin:
    """Keep files in import order, with one entry per resolved Windows path."""

    def __init__(self) -> None:
        self._entries: list[MediaEntry] = []
        self._path_keys: set[str] = set()

    @property
    def entries(self) -> tuple[MediaEntry, ...]:
        return tuple(self._entries)

    def restore_entries(self, entries: Iterable[MediaEntry]) -> None:
        """Restore project references, retaining missing files for relinking."""
        restored: list[MediaEntry] = []
        keys: set[str] = set()
        for entry in entries:
            path = entry.path.resolve(strict=False)
            key = os.path.normcase(str(path))
            if key not in keys:
                restored.append(MediaEntry(path, entry.media_type))
                keys.add(key)
        self._entries = restored
        self._path_keys = keys

    def import_files(
        self, paths: Iterable[str | os.PathLike[str]]
    ) -> ImportResult:
        """Validate paths without opening or changing their file contents.

        Classification uses the resolved file's extension. Importing a file
        records its path only; it does not decode or validate media contents.
        """
        added: list[MediaEntry] = []
        duplicates: list[str] = []
        issues: list[ImportIssue] = []

        for source in paths:
            display_path = os.fspath(source)
            if "\0" in display_path:
                issues.append(ImportIssue(display_path, "Invalid file path."))
                continue
            try:
                resolved = Path(source).resolve(strict=True)
                file_mode = resolved.stat().st_mode
            except FileNotFoundError:
                issues.append(ImportIssue(display_path, "File does not exist."))
                continue
            except NotADirectoryError:
                issues.append(
                    ImportIssue(display_path, "Part of the path is not a folder.")
                )
                continue
            except PermissionError:
                issues.append(
                    ImportIssue(display_path, "Permission denied while accessing the file.")
                )
                continue
            except ValueError:
                issues.append(ImportIssue(display_path, "Invalid file path."))
                continue
            except OSError as error:
                detail = error.strerror or str(error)
                issues.append(ImportIssue(display_path, f"Cannot access file: {detail}"))
                continue

            if not stat.S_ISREG(file_mode):
                issues.append(ImportIssue(display_path, "Path is not a regular file."))
                continue

            extension = resolved.suffix.lower()
            media_type = _MEDIA_TYPES.get(extension)
            if media_type is None:
                detail = extension or "no extension"
                issues.append(
                    ImportIssue(display_path, f"Unsupported file type: {detail}.")
                )
                continue

            path_key = os.path.normcase(str(resolved))
            if path_key in self._path_keys:
                duplicates.append(display_path)
                continue

            entry = MediaEntry(resolved, media_type)
            self._entries.append(entry)
            self._path_keys.add(path_key)
            added.append(entry)

        return ImportResult(tuple(added), tuple(duplicates), tuple(issues))
