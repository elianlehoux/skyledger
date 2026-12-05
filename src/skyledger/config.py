"""Runtime configuration.

Values come from keyword arguments, then ``SKYLEDGER_*`` environment variables, then
defaults. Example: ``SKYLEDGER_DATA_DIR=/data skyledger update``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

from skyledger import __version__

ENV_PREFIX = "SKYLEDGER_"


def _default_data_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "skyledger"


class Settings(BaseModel):
    """Where data lives and how sources are fetched."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    data_dir: Path = Field(
        default_factory=_default_data_dir,
        description="Root folder for Parquet tables, reference data and manifest.json.",
    )
    cache_dir: Path | None = Field(
        default=None,
        description="Folder for raw downloaded files. Defaults to <data_dir>/cache.",
    )
    http_timeout: PositiveFloat = Field(default=120.0, description="Seconds per request.")
    http_retries: PositiveInt = Field(default=4, description="Attempts per request.")
    http_backoff: PositiveFloat = Field(default=2.0, description="Base seconds of backoff.")
    user_agent: str = Field(
        default=f"skyledger/{__version__} (+https://github.com/elianlehoux/skyledger)",
    )
    release_repo: str = Field(
        default="elianlehoux/skyledger",
        pattern=r"^[\w.-]+/[\w.-]+$",
        description="GitHub repository whose 'data-*' releases hold the prebuilt dataset.",
    )
    min_year: int | None = Field(
        default=None,
        description="Ignore source resources for years before this one (faster updates).",
    )

    @property
    def raw_cache_dir(self) -> Path:
        return self.cache_dir or self.data_dir / "cache"

    @property
    def tables_dir(self) -> Path:
        return self.data_dir / "tables"

    @property
    def reference_dir(self) -> Path:
        return self.data_dir / "reference"

    @property
    def compact_dir(self) -> Path:
        """Merged copies of tables made of many files, rebuilt from them when they change."""
        return self.data_dir / "compact"

    @property
    def manifest_path(self) -> Path:
        return self.data_dir / "manifest.json"

    @classmethod
    def load(cls, **overrides: Any) -> Settings:
        """Build settings from ``SKYLEDGER_*`` environment variables plus overrides."""
        values: dict[str, Any] = {}
        for name in cls.model_fields:
            env = os.environ.get(ENV_PREFIX + name.upper())
            if env is not None and env != "":
                values[name] = env
        values.update({k: v for k, v in overrides.items() if v is not None})
        return cls.model_validate(values)
