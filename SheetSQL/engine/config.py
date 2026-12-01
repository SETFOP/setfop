"""SheetSQL engine configuration: limits, paths, env parsing, fault hook.

Owns (ARCHITECTURE §5): limits, paths, port, env parsing, effective-limit
report, fault_point(name) test hook. Contains no behavior beyond that.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

ENGINE_VERSION = "1.0.0"
API_VERSION = "v1"

DEFAULT_PORT = 8765

# ARCHITECTURE §18. Provisional until benchmarks [G10].
_LIMIT_DEFAULTS: dict[str, int] = {
    "MAX_UPLOAD_BYTES": 26_214_400,          # 25 MiB
    "MAX_ROWS_PER_SHEET": 100_000,
    "MAX_TABLES": 25,
    "MAX_FILES": 25,
    "MAX_COLUMNS_PER_SHEET": 500,
    "MAX_CELLS_PER_SHEET": 5_000_000,
    "MAX_DISPLAY_ROWS": 1_000,
    "MAX_RESULT_BYTES": 5 * 1024 * 1024,     # 5 MiB
    "MAX_SQL_CHARS": 100_000,
    "QUERY_TIMEOUT_S": 30,
    "EXECUTE_TIMEOUT_S": 60,
    "IMPORT_TIMEOUT_S": 300,
    "EXPORT_TIMEOUT_S": 300,
    "CHILD_MEM_LIMIT": 2 * 1024 * 1024 * 1024,  # 2 GiB
    "ZIP_MAX_UNCOMPRESSED": 512 * 1024 * 1024,
    "ZIP_MAX_RATIO": 100,
    "ZIP_MAX_ENTRIES": 10_000,
    "WORKSPACE_DISK_QUOTA": 2 * 1024 * 1024 * 1024,
    "WORKING_DB_MAX_BYTES": 1024 * 1024 * 1024,
    "AUDIT_DB_MAX_BYTES": 100 * 1024 * 1024,
    "EXPORT_TTL_S": 3_600,
    "BUSY_WAIT_S": 5,
    "CONCURRENT_IMPORTS": 1,
}

# Limits surfaced in the workspace object (API_CONTRACT §3.1).
WORKSPACE_LIMIT_KEYS = (
    "max_upload_bytes", "max_rows_per_sheet", "max_tables",
    "max_display_rows", "max_sql_chars", "query_timeout_s", "execute_timeout_s",
)

_MIN_SQLITE_VERSION = (3, 35, 0)
_MIN_PYTHON_VERSION = (3, 12, 0)


class ConfigError(Exception):
    """Startup-affecting configuration problem (abort startup)."""


@dataclass(frozen=True)
class Config:
    """Immutable effective configuration for one engine process."""

    port: int
    data_dir: Path
    config_dir: Path
    test_mode: bool
    fault: str | None
    limits: dict[str, int] = field(default_factory=dict)

    @property
    def workspaces_dir(self) -> Path:
        return self.data_dir / "workspaces"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def token_path(self) -> Path:
        return self.config_dir / "owner_token"

    def limit(self, name: str) -> int:
        return self.limits[name]

    # --- limit accessors used by the engine -------------------------------
    @property
    def busy_wait_s(self) -> int:
        return self.limit("BUSY_WAIT_S")

    @property
    def query_timeout_s(self) -> int:
        return self.limit("QUERY_TIMEOUT_S")

    @property
    def execute_timeout_s(self) -> int:
        return self.limit("EXECUTE_TIMEOUT_S")

    @property
    def max_display_rows(self) -> int:
        return self.limit("MAX_DISPLAY_ROWS")

    @property
    def max_result_bytes(self) -> int:
        return self.limit("MAX_RESULT_BYTES")

    @property
    def max_sql_chars(self) -> int:
        return self.limit("MAX_SQL_CHARS")

    @property
    def max_upload_bytes(self) -> int:
        return self.limit("MAX_UPLOAD_BYTES")

    @property
    def max_files(self) -> int:
        return self.limit("MAX_FILES")

    @property
    def max_tables(self) -> int:
        return self.limit("MAX_TABLES")

    @property
    def working_db_max_bytes(self) -> int:
        return self.limit("WORKING_DB_MAX_BYTES")

    @property
    def audit_db_max_bytes(self) -> int:
        return self.limit("AUDIT_DB_MAX_BYTES")

    # --- derived reports ---------------------------------------------------
    def workspace_limits_report(self) -> dict[str, int]:
        """Limits block for the workspace object (API_CONTRACT §3.1)."""
        return {
            "max_upload_bytes": self.max_upload_bytes,
            "max_rows_per_sheet": self.limit("MAX_ROWS_PER_SHEET"),
            "max_tables": self.max_tables,
            "max_display_rows": self.max_display_rows,
            "max_sql_chars": self.max_sql_chars,
            "query_timeout_s": self.query_timeout_s,
            "execute_timeout_s": self.execute_timeout_s,
        }

    def effective_limits_report(self) -> dict[str, int]:
        """Every effective limit, recorded in session_started (§18)."""
        return dict(self.limits)


def _sqlite_version_tuple() -> tuple[int, int, int]:
    import sqlite3
    return tuple(int(p) for p in sqlite3.sqlite_version.split("."))  # type: ignore[return-value]


def _parse_int_env(name: str) -> int:
    raw = os.environ[name]
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def load_config() -> Config:
    """Build the effective configuration from the environment.

    Raises ConfigError (startup abort) for invalid values.
    """
    for name, have, want in (
        ("Python", sys.version_info[:3], _MIN_PYTHON_VERSION),
        ("SQLite", _sqlite_version_tuple(), _MIN_SQLITE_VERSION),
    ):
        if have < want:
            raise ConfigError(
                f"{name} {have} is too old; SheetSQL requires >= {want}"
            )

    port = DEFAULT_PORT
    if "SHEETSQL_PORT" in os.environ:
        port = _parse_int_env("SHEETSQL_PORT")
        if not (1 <= port <= 65535):
            raise ConfigError(f"SHEETSQL_PORT {port} out of range")

    data_dir = Path(os.environ.get(
        "SHEETSQL_DATA_DIR",
        str(Path.home() / ".local" / "share" / "sheetsql"),
    )).resolve()
    config_dir = Path(os.environ.get(
        "SHEETSQL_CONFIG_DIR",
        str(Path.home() / ".config" / "sheetsql"),
    )).resolve()

    # ARCHITECTURE §6: refuse Windows drive mounts under /mnt/*.
    if data_dir == data_dir.anchor.rstrip("/") or data_dir.parts[:1] == ("/mnt",):
        raise ConfigError(
            f"data dir {data_dir} must not live on a Windows mount (/mnt/*)"
        )

    limits = dict(_LIMIT_DEFAULTS)
    for name in _LIMIT_DEFAULTS:
        env_name = f"SHEETSQL_LIMIT_{name}"
        if env_name in os.environ:
            value = _parse_int_env(env_name)
            if value < 0:
                raise ConfigError(f"{env_name} must be >= 0")
            limits[name] = value

    return Config(
        port=port,
        data_dir=data_dir,
        config_dir=config_dir,
        test_mode=os.environ.get("SHEETSQL_TEST_MODE") == "1",
        fault=os.environ.get("SHEETSQL_FAULT") or None,
        limits=limits,
    )


def fault_point(name: str) -> None:
    """Test-only crash hook (ARCHITECTURE §19).

    Inert unless SHEETSQL_TEST_MODE=1 AND SHEETSQL_FAULT=<name>, in which
    case the process terminates immediately with exit code 137.
    """
    if os.environ.get("SHEETSQL_TEST_MODE") != "1":
        return
    if os.environ.get("SHEETSQL_FAULT") != name:
        return
    sys.stderr.flush()
    os._exit(137)
