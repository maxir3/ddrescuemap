"""Small persistent preferences stored as JSON in the user's config dir."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields

CELL_SIZES = {"small": 6, "medium": 10, "large": 16}


def _config_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "ddrescuemap", "settings.json")


@dataclass
class Settings:
    binary_units: bool = False
    cell_size: str = "medium"
    show_sidebar: bool = False
    notifications: bool = True
    width: int = 1100
    height: int = 780

    @classmethod
    def load(cls, path: str | None = None) -> "Settings":
        path = path or _config_path()
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return cls()
        known = {f.name: f.type for f in fields(cls)}
        s = cls()
        for k, v in data.items() if isinstance(data, dict) else ():
            if k in known and type(v) is type(getattr(s, k)):
                setattr(s, k, v)
        if s.cell_size not in CELL_SIZES:
            s.cell_size = "medium"
        return s

    def save(self, path: str | None = None) -> None:
        path = path or _config_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(asdict(self), f, indent=2)
            os.replace(tmp, path)
        except OSError:
            pass  # preferences are not essential
