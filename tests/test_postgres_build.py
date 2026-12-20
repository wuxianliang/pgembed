from __future__ import annotations

import os
from pathlib import Path
import platform
import shutil
import subprocess
import time

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = REPO_ROOT / "pgbuild" / "Makefile"


def makefile_pin(name: str) -> str:
    """A `NAME := value` pin read from pgbuild/Makefile.

    Asserting against the Makefile rather than a copy of the value keeps the
    stamp test honest when the pin moves: a literal here once disagreed with the
    Makefile's own pin and the disagreement was only found by reading both.
    """
    for line in MAKEFILE.read_text(encoding="utf-8").splitlines():
        stripped = line.split("#", 1)[0].rstrip()
        if ":=" not in stripped or stripped.startswith("\t"):
            continue
        key, _, value = stripped.partition(":=")
        if key.strip() == name:
            pinned = value.strip()
            assert pinned, f"{name} is pinned to an empty value"
            return pinned
    raise AssertionError(f"{name} is not pinned in {MAKEFILE}")


class BundleStamp:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.prefix = root / "prefix"
        self.stamp = root / "bundle.stamp"

    def run(self, **variables: str) -> subprocess.CompletedProcess[str]:
        command = [
            shutil.which("make") or "make",
            "-f",
            str(MAKEFILE),
            str(self.stamp),
            f"INSTALL_PREFIX={self.prefix}",
            f"POSTGRES_BUNDLE_CONFIG_STAMP={self.stamp}",
            "EXTENSIONS=pgvector tigerfs",
            "HOST_OS=Darwin",
            "HOST_ARCH=arm64",
            "TIGERFS_OS=Darwin",
            "TIGERFS_ARCH=arm64",
        ]
        command.extend(f"{key}={value}" for key, value in variables.items())
        return subprocess.run(command, cwd=self.root, text=True, capture_output=True, check=True)

    def complete_prefix(self, marker: str = "payload") -> Path:
        bin_dir = self.prefix / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)
        for name in ("postgres", "pg_config", "pg_ctl", "psql"):
            executable = bin_dir / name
            executable.write_text(marker)
            executable.chmod(0o755)
        return bin_dir / "postgres"


def test_initial_stamp_invalidates_unattested_prefix(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    stale = build.complete_prefix("pg17")
    build.run()
    assert build.stamp.is_file()
    assert not stale.exists()
    assert f"postgres_major={makefile_pin('POSTGRES_MAJOR')}" in build.stamp.read_text()


def test_identical_stamp_preserves_mtime_and_complete_prefix(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    postgres = build.complete_prefix()
    first_mtime = build.stamp.stat().st_mtime_ns
    time.sleep(0.01)
    build.run()
    assert build.stamp.stat().st_mtime_ns == first_mtime
    assert postgres.read_text() == "payload"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("POSTGRES_VERSION", "19.5"),
        ("POSTGRES_SRC_REF", "REL_19_5"),
        ("POSTGRES_CONFIGURE_FLAGS", "--without-readline --with-icu"),
        ("EXTENSIONS", "pgvector"),
        ("PSQL_BM25S_ICU_PREFIX", "/fixture/icu"),
        ("PG_NET_CURL_PREFIX", "/fixture/curl"),
        ("PGSQL_HTTP_CURL_CONFIG", "/fixture/curl-config"),
        ("FIREBIRD_FDW_SHA256", "0" * 64),
        ("LIBFQ_SHA256", "0" * 64),
        ("LIBTOMMATH_SHA256", "0" * 64),
        ("FIREBIRD_CLIENT_SHA256", "0" * 64),
        ("FIREBIRD_FDW_DEPS_RECIPE", "v3"),
        ("PGMQ_SHA256", "0" * 64),
        ("PG_PARTMAN_SHA256", "0" * 64),
        ("PGTAP_SHA256", "0" * 64),
        ("PG_JSONSCHEMA_COMMIT", "0" * 40),
        ("PG_JSONSCHEMA_PGRX_VERSION", "0.16.1"),
        ("PG_TYPESAFE_COMMIT", "0" * 40),
        ("STANNUM_COMMIT", "0" * 40),
        ("STANNUM_PGRX_VERSION", "0.16.1"),
        ("KYBER_COMMIT", "0" * 40),
        ("KYBER_VERSION", "0.1.2"),
        ("PGGQL_COMMIT", "0" * 40),
        ("PGGQL_VERSION", "1.0.1"),
        ("PROVSQL_SHA256", "0" * 64),
        ("OSSP_UUID_SHA256", "0" * 64),
        ("POSTGRES_SOURCE_COMMIT", "0" * 40),
        ("OPENSSL_PREFIX", "/fixture/openssl"),
    ],
)
def test_identity_changes_invalidate_prefix(
    tmp_path: Path, variable: str, value: str
) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    postgres = build.complete_prefix()
    build.run(**{variable: value})
    assert not postgres.exists()


def test_a_to_b_to_a_uses_one_stable_stamp(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run(POSTGRES_VERSION="19.4")
    a = build.stamp.read_text()
    build.complete_prefix("a")
    build.run(POSTGRES_VERSION="19.5")
    b = build.stamp.read_text()
    assert a != b
    build.complete_prefix("b")
    build.run(POSTGRES_VERSION="19.4")
    assert build.stamp.read_text() == a
    assert not (build.prefix / "bin" / "postgres").exists()


def test_future_timestamps_do_not_defeat_content_invalidation(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    postgres = build.complete_prefix()
    future = time.time() + 86400
    os.utime(build.stamp, (future, future))
    os.utime(postgres, (future, future))
    build.run(POSTGRES_VERSION="19.5")
    assert not postgres.exists()


def test_partial_prefix_is_removed_even_when_stamp_matches(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    partial = build.prefix / "share" / "partial"
    partial.parent.mkdir(parents=True)
    partial.write_text("partial")
    build.run()
    assert not build.prefix.exists()


def test_missing_completion_marker_invalidates_release_bundle(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    build.complete_prefix()
    metadata = build.prefix / "share" / "pgembed" / "build-metadata.json"
    metadata.parent.mkdir(parents=True)
    metadata.write_text("{}")

    build.run(BUNDLE_COMPLETION_REQUIRED="1")

    assert not build.prefix.exists()


def test_source_lock_and_toolchain_are_recorded(tmp_path: Path) -> None:
    build = BundleStamp(tmp_path)
    build.run()
    text = build.stamp.read_text()
    assert f"postgres_commit={makefile_pin('POSTGRES_SOURCE_COMMIT')}" in text
    assert f"rust_toolchain={makefile_pin('RUST_TOOLCHAIN')}" in text
    assert f"cargo_pgrx_version={makefile_pin('CARGO_PGRX_VERSION')}" in text
    assert "psql_bm25s_icu_prefix=" in text
    assert "pg_net_curl_prefix=" in text
    assert "pgsql_http_curl_config=" in text
    assert "plsh=" in text
    assert "firebird_fdw=" in text
    assert "libfq=" in text
    assert "firebird_client=" in text
    assert "firebird_fdw_deps_recipe=v2" in text
    assert "pgmq=v1.12.0:e6bdbb2311a3bbf34439871a99ee1e5e87c79fdca2b1e6784411a51b079314d1" in text
    assert "pg_partman=v5.5.0:a3f100ae871677f0012579f58542c174900297f664a4ad2be0256e7ee5e33502" in text
    assert "pgtap=v1.3.4:d2c951afb296a001d21785611a8e966e3f8fa3f5bfbd929396a5130c0152f314" in text
    assert f"gnomon={makefile_pin('GNOMON_COMMIT')}" in text
    assert f"gnomon_c={makefile_pin('GNOMON_COMMIT')}" in text
    assert "gnomon_version=1.0.2" in text
    assert f"pg_jsonschema={makefile_pin('PG_JSONSCHEMA_COMMIT')}" in text
    assert f"pg_jsonschema_pgrx={makefile_pin('PG_JSONSCHEMA_PGRX_VERSION')}" in text
    assert "age=" not in text
    assert f"pg_typesafe={makefile_pin('PG_TYPESAFE_COMMIT')}" in text
    # The PG18 noreturn patch was dropped with 0.1.0, which builds on PostgreSQL 18
    # natively; a resurrected patch line would mean the pin moved back upstream.
    assert "pg_typesafe_patch=" not in text
    assert f"stannum={makefile_pin('STANNUM_COMMIT')}" in text
    assert f"stannum_pgrx={makefile_pin('STANNUM_PGRX_VERSION')}" in text
    assert f"kyber={makefile_pin('KYBER_COMMIT')}" in text
    assert f"kyber_version={makefile_pin('KYBER_VERSION')}" in text
    assert f"pg_sexp={makefile_pin('PG_SEXP_COMMIT')}" in text
    assert f"pg_sexp_version={makefile_pin('PG_SEXP_VERSION')}" in text
    assert f"pggql={makefile_pin('PGGQL_COMMIT')}" in text
    assert f"pggql_version={makefile_pin('PGGQL_VERSION')}" in text
    assert f"provsql={makefile_pin('PROVSQL_TAG')}:{makefile_pin('PROVSQL_SHA256')}" in text
    assert "provsql_boost_prefix=" in text
    assert f"uuid-ossp={makefile_pin('POSTGRES_SOURCE_COMMIT')}" in text
    assert f"ossp_uuid={makefile_pin('OSSP_UUID_TAG')}:{makefile_pin('OSSP_UUID_SHA256')}" in text
    assert "contrib_install=v1" in text
    assert f"recipe=pgembed-postgresql-{makefile_pin('POSTGRES_MAJOR')}-bundle-v2" in text
    assert "postgres_configure=--without-readline --without-icu --with-libxml --with-ssl=openssl" in text
    assert "pg_duckdb" not in text
    assert "pg_textsearch=" not in text


def test_pgmq_install_uses_two_pgxs_invocations() -> None:
    makefile = MAKEFILE.read_text()
    assert makefile.count("$(MAKE) -C $(PGMQ_DIR)/pgmq-extension") == 2
    assert makefile.count("$(MAKE) -C $(PG_PARTMAN_DIR)") == 2
    assert "NO_BGW=1" in makefile
    assert makefile.count("$(MAKE) -C $(PGTAP_DIR)") == 2
    # gnomon installs both extensions from one tree: two invocations each.
    assert makefile.count("$(MAKE) -C $(GNOMON_DIR) PG_CONFIG") == 2
    assert makefile.count("$(MAKE) -C $(GNOMON_DIR)/src/c PG_CONFIG") == 2
    assert "$(MAKE) -C $(POSTGRES_BLD)/contrib" in makefile
    assert "--with-ssl=openssl" in makefile


def test_pgvector_builds_without_native_cpu_tuning() -> None:
    """pgvector's Makefile defaults to -march=native, which compiles vector.so
    for the *build* host's CPU. The x86_64 wheel then dies with SIGILL on any
    machine without those instructions (GitHub's runner fleet mixes CPU
    generations, and so do end users), so both pgvector invocations must pass
    pgvector's documented portability override: an empty OPTFLAGS.
    """
    makefile = MAKEFILE.read_text()
    rule = next(
        line
        for line in makefile.splitlines()
        if line.startswith("$(INSTALL_PREFIX)/lib/postgresql/vector.$(PG_DLSUFFIX):")
    )
    body = makefile.splitlines()[makefile.splitlines().index(rule) + 1]
    assert body.count("OPTFLAGS=") == 2
    assert body.count("$(MAKE) -C $(PGVECTOR_DIR)") == 2


def test_all_git_sources_use_verification_markers() -> None:
    makefile = MAKEFILE.read_text()
    markers = (
        "POSTGRES_SOURCE_VERIFIED",
        "PSQL_BM25S_SOURCE_VERIFIED",
        "PG_CRON_SOURCE_VERIFIED",
        "PG_NET_SOURCE_VERIFIED",
        "PLSH_SOURCE_VERIFIED",
        "PG_JSONSCHEMA_SOURCE_VERIFIED",
        "PG_TYPESAFE_SOURCE_VERIFIED",
        "STANNUM_SOURCE_VERIFIED",
        "KYBER_SOURCE_VERIFIED",
        "PGGQL_SOURCE_VERIFIED",
        "PG_SEXP_SOURCE_VERIFIED",
    )
    for marker in markers:
        assert f"$({marker}): $(POSTGRES_BUNDLE_CONFIG_STAMP)" in makefile
    assert "$(POSTGRES_SRC)/configure: $(POSTGRES_BUNDLE_CONFIG_STAMP)" not in makefile
    assert "AGE_" not in makefile


def test_failed_source_verification_is_retried(tmp_path: Path) -> None:
    checksum_command = "shasum" if platform.system() == "Darwin" else "sha256sum"
    if shutil.which(checksum_command) is None:
        pytest.skip(f"{checksum_command} is unavailable")
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    download_count = tmp_path / "download-count"
    download_count.write_text("0\n")
    # PostgreSQL is fetched as a checksummed tarball, not cloned. A fake curl
    # serves bytes that cannot match POSTGRES_TARBALL_SHA256, so every attempt
    # fails at the checksum, before the source tree is replaced or verified.
    fake_curl = fake_bin / "curl"
    fake_curl.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        "output=\n"
        "while [ \"$#\" -gt 0 ]; do\n"
        "  if [ \"$1\" = -o ]; then output=$2; shift 2; else shift; fi\n"
        "done\n"
        "test -n \"$output\"\n"
        "printf '%s\\n' corrupt > \"$output\"\n"
        "count=$(cat \"$FAKE_CURL_COUNT\")\n"
        "printf '%s\\n' \"$((count + 1))\" > \"$FAKE_CURL_COUNT\"\n"
    )
    fake_curl.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}{os.pathsep}{env['PATH']}"
    env["FAKE_CURL_COUNT"] = str(download_count)
    marker = Path("postgres-source") / ".pgembed-source-verified"
    command = [
        shutil.which("make") or "make",
        "-f", str(MAKEFILE), str(marker),
        f"INSTALL_PREFIX={tmp_path / 'prefix'}",
        f"POSTGRES_BUNDLE_CONFIG_STAMP={tmp_path / 'bundle.stamp'}",
        "POSTGRES_SRC=postgres-source",
        "EXTENSIONS=",
        f"HOST_OS={'Darwin' if platform.system() == 'Darwin' else 'Linux'}",
    ]

    first = subprocess.run(command, cwd=tmp_path, env=env, text=True, capture_output=True)
    second = subprocess.run(command, cwd=tmp_path, env=env, text=True, capture_output=True)

    assert first.returncode != 0
    assert second.returncode != 0
    # No marker means the next invocation retries instead of trusting a source
    # tree that was never verified.
    assert download_count.read_text().strip() == "2"
    assert not (tmp_path / marker).exists()
    assert not (tmp_path / "postgres-source").exists()


def test_failed_archive_checksum_never_publishes_final_archive(tmp_path: Path) -> None:
    checksum_command = "shasum" if platform.system() == "Darwin" else "sha256sum"
    if shutil.which(checksum_command) is None:
        pytest.skip(f"{checksum_command} is unavailable")
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_curl = fake_bin / "curl"
    fake_curl.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        "output=\n"
        "while [ \"$#\" -gt 0 ]; do\n"
        "  if [ \"$1\" = -o ]; then output=$2; shift 2; else shift; fi\n"
        "done\n"
        "printf '%s\\n' corrupt > \"$output\"\n"
    )
    fake_curl.chmod(0o755)
    env = os.environ.copy()
    env["PATH"] = f"{fake_bin}{os.pathsep}{env['PATH']}"
    archive = Path("pgvector-v0.8.2.tar.gz")
    command = [
        shutil.which("make") or "make",
        "-f", str(MAKEFILE), str(archive),
        "PGVECTOR_SHA256=" + "0" * 64,
        "EXTENSIONS=",
        f"HOST_OS={'Darwin' if platform.system() == 'Darwin' else 'Linux'}",
    ]

    result = subprocess.run(command, cwd=tmp_path, env=env, text=True, capture_output=True)

    assert result.returncode != 0
    assert not (tmp_path / archive).exists()
    assert not list(tmp_path.glob(f"{archive}.tmp.*"))


@pytest.mark.skipif(platform.system() != "Darwin", reason="system GNU Make 3.81 gate is macOS-specific")
def test_bundle_stamp_works_with_system_gnu_make_381(tmp_path: Path) -> None:
    make = Path("/usr/bin/make")
    if not make.exists():
        pytest.skip("/usr/bin/make is unavailable")
    version = subprocess.run([str(make), "--version"], capture_output=True, text=True, check=True)
    assert "GNU Make 3.81" in version.stdout
    build = BundleStamp(tmp_path)
    command = [
        str(make), "-f", str(MAKEFILE), str(build.stamp),
        f"INSTALL_PREFIX={build.prefix}",
        f"POSTGRES_BUNDLE_CONFIG_STAMP={build.stamp}",
        "EXTENSIONS=pgvector", "HOST_OS=Darwin", "HOST_ARCH=arm64",
    ]
    subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True)
