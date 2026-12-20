"""Small, validated local workspace layout state, separate from projects."""

import base64
import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QByteArray


class WorkspaceSettings:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @staticmethod
    def _encode(value: QByteArray) -> str:
        return base64.b64encode(bytes(value)).decode("ascii")

    @staticmethod
    def _decode(value) -> QByteArray:
        if not isinstance(value, str) or len(value) > 256 * 1024:
            raise ValueError("Invalid workspace state.")
        return QByteArray(base64.b64decode(value, validate=True))

    def save(self, window, splitters=(), workspaces=None) -> None:
        """``workspaces`` (a workspaces.WorkspaceManager) adds every workspace's panel arrangement (schema 2)."""
        data = {
            "format": "cutroom-local-workspace", "schema_version": 2 if workspaces is not None else 1,
            "geometry": self._encode(window.saveGeometry()),
            "window_state": self._encode(window.saveState()),
            "splitters": {
                splitter.objectName() or str(index): self._encode(splitter.saveState())
                for index, splitter in enumerate(splitters)
            },
        }
        if workspaces is not None:
            snapshot = workspaces.snapshot()
            data["workspace"] = snapshot["workspace"]
            data["workspaces"] = {name: self._encode(state) for name, state in snapshot["states"].items()}
            data["workspace_panels"] = snapshot.get("shown", {})
        payload = json.dumps(data, indent=2) + "\n"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            descriptor, name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=self.path.parent)
            temporary = Path(name)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def restore(self, window, splitters=(), workspaces=None) -> bool:
        """Apply the saved layout. With ``workspaces`` the panel arrangements are handed to the manager, and
        the result says whether the current workspace's own arrangement came back (False: its default)."""
        try:
            if not self.path.exists() or self.path.stat().st_size > 1024 * 1024:
                return False
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if (not isinstance(data, dict) or data.get("format") != "cutroom-local-workspace"
                    or type(data.get("schema_version")) is not int or data["schema_version"] not in (1, 2)
                    or not isinstance(data.get("splitters"), dict)):
                return False
            # Decode and validate all data before applying any state.
            geometry = self._decode(data["geometry"])
            state = self._decode(data["window_state"])
            values = {key: self._decode(value) for key, value in data["splitters"].items()}
            saved = data.get("workspaces", {}) if data["schema_version"] == 2 else {}
            if not isinstance(saved, dict) or len(saved) > 32:
                raise ValueError("Invalid workspace states.")
            states = {str(name): self._decode(value) for name, value in saved.items()}
            current = data.get("workspace", "")
            if not isinstance(current, str):
                raise ValueError("Invalid workspace name.")
            shown = data.get("workspace_panels", {})
            if (not isinstance(shown, dict) or len(shown) > 32
                    or not all(isinstance(keys, list) and len(keys) <= 64 and all(isinstance(key, str) for key in keys)
                               for keys in shown.values())):
                shown = {}  # Older files have none: the arrangements come back as before.
        except (OSError, ValueError, KeyError, UnicodeError):
            return False
        window.restoreGeometry(geometry)
        for index, splitter in enumerate(splitters):
            key = splitter.objectName() or str(index)
            if key in values:
                splitter.restoreState(values[key])
        if workspaces is not None:
            return workspaces.restore_snapshot(current, states, shown)
        window.restoreState(state)
        return True
