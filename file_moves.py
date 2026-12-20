"""Renaming a file or a folder that another program holds for a moment.

On Windows a virus scanner opens a freshly written file or folder to look at it, and for that moment a rename onto it
fails with "Access is denied" (PermissionError). On 17 Nov 2026, after the owner's Defender was set to a stricter
cloud check, installing a skill or an extension and saving files failed this way in the tests now and then. replace()
waits a little and tries again before giving up; any other error is raised at once.
"""

from __future__ import annotations

import os
import time

WAITS_S = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)  # About 3 s in all before the last try.


def replace(source, target, *, waits=WAITS_S) -> None:
    """os.replace(source, target), tried again after each wait in ``waits`` while it is refused (PermissionError)."""
    for wait in waits:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(source, target)  # The last try: its error, if any, is the caller's.


__all__ = ["WAITS_S", "replace"]
