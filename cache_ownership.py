"""Owned disposable artifacts and persistent, create-only source-media pins."""
import os
import hashlib
from pathlib import Path
import re
import tempfile
from uuid import uuid4


FRAME_NAME = re.compile(r"frame_(?:[0-9a-f]{28}|[0-9a-f]{64})\.png")
PLAYBACK_NAME = re.compile(r"preview_(?:[0-9a-f]{24}|[0-9a-f]{64})_(?:[0-9]+|full)\.mp4")
SEGMENT_NAME = re.compile(r"segment_[0-9a-f]{64}\.nut")
SOUND_NAME = re.compile(r"sound_[0-9a-f]{64}\.nut")
PIN_PREFIX = ".source-pin-"


def cache_epoch(directory):
    path = Path(directory) / ".cache-epoch"
    try:
        value = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return "0"
    except (OSError, UnicodeError):
        value = ""
    if re.fullmatch(r"[0-9a-f]{32}", value):
        return value
    try:
        return advance_cache_epoch(directory)
    except OSError:
        return uuid4().hex  # Fail closed: never reuse an unreadable namespace.


def advance_cache_epoch(directory):
    value = uuid4().hex
    descriptor, name = tempfile.mkstemp(prefix=".epoch-", dir=directory)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="ascii") as stream:
            stream.write(value + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, Path(directory) / ".cache-epoch")
    finally:
        temporary.unlink(missing_ok=True)
    return value


def owned_name(name):
    name = os.path.normcase(name)
    return bool(FRAME_NAME.fullmatch(name) or PLAYBACK_NAME.fullmatch(name) or SEGMENT_NAME.fullmatch(name)
                or SOUND_NAME.fullmatch(name))


def pinned_names(directory):
    return {os.path.normcase(p.name[len(PIN_PREFIX):]) for p in Path(directory).glob(PIN_PREFIX + "*")
            if owned_name(p.name[len(PIN_PREFIX):])}


def is_pinned(directory, name):
    return (Path(directory) / (PIN_PREFIX + os.path.normcase(name))).exists()


def frame_destination(directory, key):
    candidate = Path(directory) / f"frame_{key}.png"
    while is_pinned(directory, candidate.name):
        key = hashlib.sha256((key + ":source").encode("ascii")).hexdigest()
        candidate = Path(directory) / f"frame_{key}.png"
    return candidate


def protect_paths(directory, paths):
    """A source ceases to be disposable, even after restart/project closure.

    Individual create-only markers avoid multi-instance lost-update races.
    Nothing in the referenced media is opened for writing.
    """
    directory = Path(directory)
    parent = os.path.normcase(os.path.abspath(directory))
    protected = set()
    for value in paths:
        if not value:
            continue
        path = Path(value)
        if os.path.normcase(os.path.abspath(path.parent)) != parent or not owned_name(path.name):
            continue
        name = os.path.normcase(path.name)
        marker = directory / (PIN_PREFIX + name)
        try:
            with marker.open("xb") as stream:
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            pass
        protected.add(name)
    return protected
