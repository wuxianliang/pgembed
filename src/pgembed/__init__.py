"""Public API for pgembed's attested bundled PostgreSQL runtime."""

from __future__ import annotations

import importlib.util
import logging
from pathlib import Path
from typing import Optional
import warnings

from ._bundle_metadata import (
    BUNDLED_PG_MAJOR,
    BUNDLED_POSTGRES_VERSION,
    BundleMetadata,
    ExtensionMetadata,
    load_bundle_metadata,
)
from ._commands import *
from ._commands import POSTGRES_BIN_PATH
from .errors import (
    PgEmbedError,
    BundledPostgresMetadataError,
    PostgresDataDirectoryInspectionError,
    PostgresDataDirectoryVersionError,
    PostgresStartupError,
    PostgresStartupTimeoutError,
    PreloadRequiredError,
)

_logger = logging.getLogger("pgembed")


def _get_pkg_path() -> Path:
    spec = importlib.util.find_spec("pgembed")
    if spec and spec.submodule_search_locations:
        return Path(spec.submodule_search_locations[0])
    return Path(__file__).parent


PACKAGE_PATH = _get_pkg_path()
INSTALL_PATH = PACKAGE_PATH / "pginstall"
EXTENSION_LIB_PATH = INSTALL_PATH / "lib"
EXTENSION_POSTGRES_LIB_PATH = EXTENSION_LIB_PATH / "postgresql"
EXTENSION_SHARE_PATH = INSTALL_PATH / "share" / "postgresql" / "extension"

EXTENSION_PACKAGES = {
    "pgvector": "pgembed_pgvector",
    "vectorchord": None,
    "psql_bm25s": None,
    "timescaledb": None,
    "pg_cron": None,
    "pg_net": None,
    "pgsql_http": None,
    "plsh": None,
    "firebird_fdw": None,
    "pgmq": None,
    "pg_partman": None,
    "pgtap": None,
    "gnomon": None,
    "gnomon_c": None,
    "pg_jsonschema": None,
    "pg_typesafe": None,
    "stannum": "pgembed_stannum",
    "kyber": None,
    "pggql": None,
    "pg_sexp": None,
    "uuid-ossp": None,
    "provsql": None,
}

EXTENSION_ARTIFACT_STEMS = {
    "pgvector": "vector",
    "vectorchord": "vchord",
    "pggql": "pg_gql",
}

EXTENSION_SO_FILES = {
    "pgvector": ("vector.dylib", "vector.so", "vector.dll"),
    "vectorchord": ("vchord.dylib", "vchord.so", "vchord.dll"),
    "psql_bm25s": ("psql_bm25s.dylib", "psql_bm25s.so", "psql_bm25s.dll"),
    "timescaledb": ("timescaledb.dylib", "timescaledb.so", "timescaledb.dll"),
    "pg_cron": ("pg_cron.dylib", "pg_cron.so", "pg_cron.dll"),
    "pg_net": ("pg_net.dylib", "pg_net.so", "pg_net.dll"),
    "pgsql_http": ("http.dylib", "http.so", "http.dll"),
    "plsh": ("plsh.dylib", "plsh.so", "plsh.dll"),
    "firebird_fdw": ("firebird_fdw.dylib", "firebird_fdw.so", "firebird_fdw.dll"),
    "pgmq": (),
    "pg_partman": (),
    "pgtap": (),
    "gnomon": (),
    "gnomon_c": ("gnomon_c.dylib", "gnomon_c.so", "gnomon_c.dll"),
    "pg_jsonschema": ("pg_jsonschema.dylib", "pg_jsonschema.so", "pg_jsonschema.dll"),
    "pg_typesafe": ("typesafe.dylib", "typesafe.so", "typesafe.dll"),
    "stannum": ("stannum.dylib", "stannum.so", "stannum.dll"),
    "kyber": ("kyber.dylib", "kyber.so", "kyber.dll"),
    "pggql": ("pg_gql.dylib", "pg_gql.so", "pg_gql.dll"),
    "pg_sexp": ("pg_sexp.dylib", "pg_sexp.so", "pg_sexp.dll"),
    "uuid-ossp": ("uuid-ossp.dylib", "uuid-ossp.so", "uuid-ossp.dll"),
    "provsql": ("provsql.dylib", "provsql.so", "provsql.dll"),
}

# `provsql.control` declares `requires = 'uuid-ossp'`; PostgreSQL refuses to
# install a dependent extension unless the requirement is already installed.
# create_extension() walks this map before issuing CREATE EXTENSION provsql.
EXTENSION_PRECEDENCE: dict[str, tuple[str, ...]] = {
    "provsql": ("uuid-ossp",),
    # gnomon_c.control declares `requires = 'gnomon'`; create the SQL core first
    # so a caller never sees a raw dependency error from CREATE EXTENSION.
    "gnomon_c": ("gnomon",),
}
EXTENSION_NAMES = tuple(EXTENSION_PACKAGES)
AVAILABLE_EXTENSIONS: dict[str, bool] = {name: False for name in EXTENSION_NAMES}
_EXTENSION_PATHS: dict[str, Path] = {}
_BUNDLE_METADATA: Optional[BundleMetadata] = None


def _read_extension_default_version(stem: str, share_path: Path = EXTENSION_SHARE_PATH) -> Optional[str]:
    control_path = share_path / f"{stem}.control"
    try:
        control_text = control_path.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in control_text.splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "default_version":
            return value.strip().strip("'\"")
    return None


def get_extension_install_sql_path(name: str) -> Optional[Path]:
    """Return the direct or base install SQL for a bundled extension."""
    metadata = _BUNDLE_METADATA
    if metadata is not None:
        ext = metadata.extensions.get(name)
        if ext is not None and ext.install_sql:
            path = INSTALL_PATH / ext.install_sql
            return path if path.is_file() else None
    stem = EXTENSION_ARTIFACT_STEMS.get(name, name)
    default_version = _read_extension_default_version(stem)
    if not default_version:
        return None
    path = EXTENSION_SHARE_PATH / f"{stem}--{default_version}.sql"
    return path if path.is_file() else None


def _bundled_artifacts_are_complete(extension: ExtensionMetadata) -> tuple[bool, Optional[Path]]:
    if extension.built_for_postgres_major != BUNDLED_PG_MAJOR:
        return False, None
    if not extension.control or not extension.install_sql:
        return False, None
    if extension.has_library:
        if not extension.library:
            return False, None
    elif extension.library:
        return False, None
    required = (
        extension.library,
        extension.control,
        extension.install_sql,
        *extension.update_sql,
    )
    paths = tuple(INSTALL_PATH / value for value in required if value is not None)
    if not all(path.is_file() for path in paths):
        return False, None
    library_path = INSTALL_PATH / extension.library if extension.library else None
    return True, library_path


def _legacy_artifacts_exist(name: str) -> bool:
    stem = EXTENSION_ARTIFACT_STEMS.get(name, name)
    if (EXTENSION_SHARE_PATH / f"{stem}.control").exists():
        return True
    if any(EXTENSION_SHARE_PATH.glob(f"{stem}--*.sql")):
        return True
    return any((EXTENSION_POSTGRES_LIB_PATH / filename).exists() for filename in EXTENSION_SO_FILES[name])


def _standalone_extension_path(name: str) -> Optional[Path]:
    package_name = EXTENSION_PACKAGES.get(name)
    if not package_name:
        return None
    try:
        package = __import__(package_name)
    except ImportError:
        return None
    attested_major = getattr(
        package,
        "BUILT_FOR_POSTGRES_MAJOR",
        getattr(package, "built_for_postgres_major", None),
    )
    if attested_major != BUNDLED_PG_MAJOR or BUNDLED_PG_MAJOR is None:
        warnings.warn(
            f"Ignoring {package_name}: it does not attest compatibility with bundled "
            f"PostgreSQL major {BUNDLED_PG_MAJOR!r}.",
            RuntimeWarning,
            stacklevel=2,
        )
        return None
    path = package.get_extension_path()
    return Path(path) if path and Path(path).is_file() else None


def _detect_extensions() -> None:
    global _BUNDLE_METADATA
    AVAILABLE_EXTENSIONS.update({name: False for name in EXTENSION_NAMES})
    _EXTENSION_PATHS.clear()
    try:
        _BUNDLE_METADATA = load_bundle_metadata()
    except BundledPostgresMetadataError as exc:
        _BUNDLE_METADATA = None
        _logger.warning("Bundled PostgreSQL metadata is invalid: %s", exc)
        return
    if _BUNDLE_METADATA is None:
        _logger.info("No bundled PostgreSQL metadata; extensions remain unavailable")
        return

    for name in EXTENSION_NAMES:
        extension = _BUNDLE_METADATA.extensions.get(name)
        if extension is None:
            continue
        if not extension.built and _legacy_artifacts_exist(name):
            state = "skipped" if extension.skipped else "not selected"
            _logger.warning(
                "Extension %s is %s but stale bundled artifacts are present; refusing it",
                name,
                state,
            )
            continue
        if extension.skipped:
            continue
        if extension.built:
            complete, library = _bundled_artifacts_are_complete(extension)
            if complete:
                AVAILABLE_EXTENSIONS[name] = True
                if library is not None:
                    _EXTENSION_PATHS[name] = library
                continue
            _logger.warning("Metadata marks %s built, but required artifacts are incomplete", name)
            continue

        standalone_path = _standalone_extension_path(name)
        if standalone_path is not None:
            AVAILABLE_EXTENSIONS[name] = True
            _EXTENSION_PATHS[name] = standalone_path


def has_extension(name: str) -> bool:
    """Return whether an extension is metadata-attested and complete."""
    return AVAILABLE_EXTENSIONS.get(name, False)


def list_extensions() -> dict[str, bool]:
    return AVAILABLE_EXTENSIONS.copy()


def get_extension_metadata(name: str) -> Optional[ExtensionMetadata]:
    """Return the attested metadata for a bundled extension, or None."""
    if _BUNDLE_METADATA is None:
        return None
    return _BUNDLE_METADATA.extensions.get(name)


def get_extension_create_name(name: str) -> str:
    if _BUNDLE_METADATA is not None:
        extension = _BUNDLE_METADATA.extensions.get(name)
        if extension is not None:
            return extension.create_name
    return {
        "pgvector": "vector",
        "vectorchord": "vchord",
        "psql_bm25s": "psql_bm25s",
        "timescaledb": "timescaledb",
        "pg_cron": "pg_cron",
        "pg_net": "pg_net",
        "pgsql_http": "http",
        "plsh": "plsh",
        "firebird_fdw": "firebird_fdw",
        "pgmq": "pgmq",
        "pg_partman": "pg_partman",
        "pgtap": "pgtap",
        "gnomon": "gnomon",
        "gnomon_c": "gnomon_c",
        "pg_jsonschema": "pg_jsonschema",
        "pg_typesafe": "typesafe",
        "stannum": "stannum",
        "kyber": "kyber",
        "pggql": "pg_gql",
        "pg_sexp": "pg_sexp",
        "uuid-ossp": "uuid-ossp",
        "provsql": "provsql",
    }.get(name, name)


def resolve_extension_name(name: str) -> str:
    """Map a CREATE EXTENSION name (``vector``) to its bundle package name (``pgvector``).

    Both spellings are accepted everywhere a caller names an extension; this is
    the single place that decides which one the bundle metadata keys on.
    """
    if name in EXTENSION_NAMES:
        return name
    for package in EXTENSION_NAMES:
        if get_extension_create_name(package) == name:
            return package
    return name


def get_extension_path(name: str) -> Optional[Path]:
    """Return the attested extension library path without implying availability by existence alone."""
    return _EXTENSION_PATHS.get(name)


_detect_extensions()

# Imported last to avoid a circular import while postgres_server imports package metadata.
from .postgres_server import PostgresServer, default_pgdata, get_server
from .base import (
    BASE_PROFILE,
    PGGQL_KYBER_PROFILE,
    PROFILES,
    BootstrapReport,
    ExtensionProfile,
    bootstrap,
)
