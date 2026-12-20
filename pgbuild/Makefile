SHELL := /bin/bash
INSTALL_PREFIX ?= $(shell pwd)/../src/pgembed/pginstall
POSTGRES_BUNDLE_CONFIG_STAMP ?= .postgres-bundle-config.stamp
TIGERFS_CONFIG_STAMP ?= .tigerfs-config.stamp
BUNDLE_COMPLETION_MARKER ?= $(INSTALL_PREFIX)/share/pgembed/.bundle-complete
BUNDLE_COMPLETION_REQUIRED ?= $(if $(filter all bundle-metadata,$(MAKECMDGOALS)),1,0)

HOST_OS ?= $(shell uname -s)
HOST_ARCH ?= $(shell uname -m)
SUPPORTED_HOST_OSES := Darwin Linux
ifeq ($(filter $(HOST_OS),$(SUPPORTED_HOST_OSES)),)
$(error unsupported build host $(HOST_OS); supported hosts are Darwin and Linux)
endif

IS_MUSL ?= $(shell if command -v ldd >/dev/null 2>&1 && ldd --version 2>&1 | grep -qi musl; then echo 1; else echo 0; fi)
HAS_LIBCURL ?= $(shell if command -v curl-config >/dev/null 2>&1 || [ "$(HOST_OS)" = "Darwin" ]; then echo 1; else echo 0; fi)
LIBC_NAME := $(if $(filter 1,$(IS_MUSL)),musl,$(if $(filter Linux,$(HOST_OS)),glibc,system))
PG_DLSUFFIX := $(if $(filter Darwin,$(HOST_OS)),dylib,so)
SHA256_CMD := $(if $(filter Darwin,$(HOST_OS)),shasum -a 256,sha256sum)
POSTGRES_CONFIGURE_FLAGS := --without-readline --without-icu --with-libxml --with-ssl=openssl
MACOSX_DEPLOYMENT_TARGET ?=
# pgcrypto (and libpq SSL) need OpenSSL. Linux uses the distro library
# (manylinux-whitelisted). macOS has no /usr/lib/libssl, so we link
# Homebrew openssl@3 and copy the dylibs into the prefix; relativize then
# rewrites the absolute Homebrew install names to @loader_path.
ifeq ($(HOST_OS),Darwin)
OPENSSL_PREFIX ?= $(shell if [ -d /opt/homebrew/opt/openssl@3 ]; then echo /opt/homebrew/opt/openssl@3; elif [ -d /usr/local/opt/openssl@3 ]; then echo /usr/local/opt/openssl@3; elif [ -d /opt/homebrew/opt/openssl ]; then echo /opt/homebrew/opt/openssl; elif [ -d /usr/local/opt/openssl ]; then echo /usr/local/opt/openssl; fi)
POSTGRES_OPENSSL_CFLAGS := $(if $(OPENSSL_PREFIX),-I$(OPENSSL_PREFIX)/include,)
POSTGRES_OPENSSL_LIBS := $(if $(OPENSSL_PREFIX),-L$(OPENSSL_PREFIX)/lib -lssl -lcrypto,)
# AC_CHECK_LIB uses LDFLAGS, not OPENSSL_LIBS; Homebrew openssl@3 is keg-only.
POSTGRES_OPENSSL_ENV := $(if $(OPENSSL_PREFIX),PKG_CONFIG_PATH="$(OPENSSL_PREFIX)/lib/pkgconfig" CPPFLAGS="$(POSTGRES_OPENSSL_CFLAGS)" LDFLAGS="-L$(OPENSSL_PREFIX)/lib",)
else
OPENSSL_PREFIX :=
POSTGRES_OPENSSL_CFLAGS :=
POSTGRES_OPENSSL_LIBS :=
POSTGRES_OPENSSL_ENV :=
endif

RUST_TOOLCHAIN := 1.100.0
CARGO_PGRX_VERSION := 0.20.1
RUST_EXTENSIONS_SUPPORTED := $(if $(filter 1,$(IS_MUSL)),0,1)

# Bounded parallelism. A bare `make -j` spawns an unbounded compiler fleet and
# exhausts posix_spawn on constrained CI hosts ("Resource temporarily
# unavailable"); cap every recursive native build at the CPU count (max 8).
BUILD_JOBS ?= $(shell n=$$(sysctl -n hw.ncpu 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4); if [ $$n -gt 8 ]; then echo 8; else echo $$n; fi)

ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
EXTENSIONS ?= pgvector vectorchord psql_bm25s timescaledb pg_cron pg_net pgsql_http plsh firebird_fdw pgmq pg_partman pgtap gnomon gnomon_c pg_jsonschema pg_typesafe stannum tigerfs kyber pggql pg_sexp uuid-ossp provsql
else
EXTENSIONS ?= pgvector psql_bm25s timescaledb pg_cron pg_net pgsql_http plsh firebird_fdw pgmq pg_partman pgtap gnomon gnomon_c pg_jsonschema pg_typesafe tigerfs kyber pggql pg_sexp uuid-ossp provsql
endif
REQUESTED_EXTENSIONS := $(strip $(EXTENSIONS))
# provsql.control declares `requires = 'uuid-ossp'`; keep the dependency in the
# requested/attested set even when the caller asks for provsql alone, so the
# generated metadata can describe the extension provsql needs at CREATE time.
REQUESTED_EXTENSIONS += $(if $(filter provsql,$(REQUESTED_EXTENSIONS)),$(if $(filter uuid-ossp,$(REQUESTED_EXTENSIONS)),,uuid-ossp))
UNSUPPORTED_EXTENSIONS :=
ifeq ($(HAS_LIBCURL),0)
UNSUPPORTED_EXTENSIONS += pg_net pgsql_http pg_typesafe
endif
ifeq ($(RUST_EXTENSIONS_SUPPORTED),0)
UNSUPPORTED_EXTENSIONS += vectorchord pg_jsonschema stannum
endif
ifeq ($(IS_MUSL),1)
UNSUPPORTED_EXTENSIONS += firebird_fdw
endif
SKIPPED_EXTENSIONS := $(sort $(filter $(UNSUPPORTED_EXTENSIONS),$(REQUESTED_EXTENSIONS)))
FINAL_EXTENSIONS := $(filter-out $(UNSUPPORTED_EXTENSIONS),$(REQUESTED_EXTENSIONS))
EXTENSIONS := $(FINAL_EXTENSIONS)
ifneq ($(strip $(SKIPPED_EXTENSIONS)),)
$(warning Skipping unsupported extensions on this platform: $(SKIPPED_EXTENSIONS))
endif

POSTGRES_MAJOR := 19
POSTGRES_VERSION := 19.0
POSTGRES_SRC_REF := REL_19_0
POSTGRES_SOURCE_COMMIT := 5c839a2a08b9b87a349be97371fac6c5a2873b10
# Fetch the source as a tarball pinned by commit, not by branch: codeload serves
# it over plain HTTPS at roughly 20x the throughput of the git smart-HTTP
# protocol here, and a commit URL is immutable while a tag can be moved.
POSTGRES_TARBALL_URL := https://codeload.github.com/postgres/postgres/tar.gz/$(POSTGRES_SOURCE_COMMIT)
POSTGRES_TARBALL_SHA256 := 7b31aad7c9c2b4b1c51dd1e50b421eb0db4e0a7b598122eabd3dad1e85c266cf
POSTGRES_SRC := postgres-$(POSTGRES_SRC_REF)
POSTGRES_BLD := postgres-build-$(POSTGRES_SRC_REF)
POSTGRES_SOURCE_VERIFIED := $(POSTGRES_SRC)/.pgembed-source-verified

PGVECTOR_TAG := v0.8.7
PGVECTOR_SHA256 := cac0b10c360f05b2d521200105ba3697e773d4cd3731f5a915a7e37ebe0bea85
PGVECTOR_URL := https://github.com/pgvector/pgvector/archive/refs/tags/$(PGVECTOR_TAG).tar.gz
PGVECTOR_DIR := pgvector-$(PGVECTOR_TAG)

# ProvSQL is pinned to the release tag, not to the 1.14.0-dev snapshot the
# local spike used: a bundled extension must name an immutable upstream
# release. 1.14.1 supports PostgreSQL 19, and its control file requires
# uuid-ossp, so the bundle also ships contrib/uuid-ossp (see below).
PROVSQL_TAG := v1.14.1
PROVSQL_SHA256 := d3fe4f3ffa6a5219a99ba06680ed63453c22b79b63dcb87268dc8117ff053963
PROVSQL_URL := https://github.com/PierreSenellart/provsql/archive/refs/tags/$(PROVSQL_TAG).tar.gz
PROVSQL_DIR := provsql-$(PROVSQL_TAG)
# ProvSQL links boost_serialization. Link the static archive into provsql.so
# instead of recording a Homebrew/Manylinux dylib: the shared Homebrew build
# pulls in a six-dylib chain (thread/date_time/container/chrono/atomic) whose
# absolute install names the wheel audit rejects. BOOST_INSTALL_PATH is what
# ProvSQL's Makefile.internal consumes on Darwin; on Linux the system -L path
# is used, so the same archive comes from boost-devel.
ifeq ($(HOST_OS),Darwin)
PROVSQL_BOOST_PREFIX ?= $(shell brew --prefix boost 2>/dev/null)
else
PROVSQL_BOOST_PREFIX ?=
endif
PROVSQL_BOOST_DIR := $(abspath $(PROVSQL_DIR))/.boost-static
PROVSQL_BOOST_ARCHIVE := $(PROVSQL_BOOST_DIR)/lib/libboost_serialization.a

# uuid-ossp is a PostgreSQL contrib module, not a separate upstream pin: it is
# built from the already-pinned PostgreSQL source against a private static
# OSSP UUID. Static linking keeps uuid-ossp.dylib/so free of a libossp-uuid
# runtime dependency (and of the Homebrew absolute path a shared build would
# record). The OSSP tarball is the Debian orig tarball Homebrew also uses.
OSSP_UUID_TAG := 1.6.2
OSSP_UUID_SHA256 := 11a615225baa5f8bb686824423f50e4427acd3f70d394765bdff32801f0fd5b0
OSSP_UUID_URL := https://deb.debian.org/debian/pool/main/o/ossp-uuid/ossp-uuid_$(OSSP_UUID_TAG).orig.tar.gz
OSSP_UUID_DIR := uuid-$(OSSP_UUID_TAG)
OSSP_UUID_PREFIX := $(abspath $(OSSP_UUID_DIR))/.prefix
OSSP_UUID_INSTALLED := $(OSSP_UUID_DIR)/.pgembed-installed
# OSSP's 2007 config.guess does not know aarch64; Homebrew passes the same
# --build override for arm64 Linux.
OSSP_UUID_BUILD_ARGS := --disable-shared --enable-static --without-perl --without-php --without-pgsql
ifneq ($(filter Linux,$(HOST_OS)),)
ifneq ($(filter aarch64 arm64,$(HOST_ARCH)),)
OSSP_UUID_BUILD_ARGS += --build=aarch64-unknown-linux-gnu
endif
endif
UUID_OSSP_DIR := uuid-ossp-$(POSTGRES_SRC_REF)

# tensorchord/VectorChord stopped at 1.1.1 (PostgreSQL 14-18). Development
# continues in pgsty/vchord, a drop-in fork (same `vchord` extension, AGPL-3.0)
# whose 1.5.0 release supports PostgreSQL 15-19 on pgrx 0.20.1.
VECTORCHORD_TAG := 1.5.0
VECTORCHORD_SHA256 := 38c3beb9b7577c9846b025ef715534ca5b6956b7ff87f6caee05724422bf700d
VECTORCHORD_URL := https://github.com/wuxianliang/vchord/archive/refs/tags/$(VECTORCHORD_TAG).tar.gz
VECTORCHORD_DIR := vectorchord-$(VECTORCHORD_TAG)

# wuxianliang/psql_bm25s main: upstream d1c1db7 plus the PostgreSQL 19 port
# (flags argument of table_beginscan() and table_index_fetch_begin(), guarded by
# PG_VERSION_NUM). Upstream's later commits rename the project to Evoke.
PSQL_BM25S_COMMIT := 3af1701d8b4ed9dd1629730528a4450637035d77
PSQL_BM25S_REPO := https://github.com/wuxianliang/psql_bm25s.git
PSQL_BM25S_DIR := psql_bm25s-$(PSQL_BM25S_COMMIT)
PSQL_BM25S_SOURCE_VERIFIED := $(PSQL_BM25S_DIR)/.pgembed-source-verified
PSQL_BM25S_ICU_PREFIX ?= $(shell if [ -d /opt/homebrew/opt/icu4c@78 ]; then echo /opt/homebrew/opt/icu4c@78; elif [ -d /usr/local/opt/icu4c@78 ]; then echo /usr/local/opt/icu4c@78; fi)
PSQL_BM25S_ICU_MAJOR := $(lastword $(subst @, ,$(PSQL_BM25S_ICU_PREFIX)))
PSQL_BM25S_LDFLAGS := $(if $(PSQL_BM25S_ICU_PREFIX),-L$(PSQL_BM25S_ICU_PREFIX)/lib,) -licui18n -licuuc -licudata
# The macOS SDK has no icu4c, so psql_bm25s links the Homebrew copy there.
# Homebrew dylibs carry absolute install names, which the wheel dependency
# audit rejects; after installing, copy the three ICU dylibs next to the
# extension and rewrite the references to @loader_path (a hand-rolled
# delocate). ICU's own cross-references already use @loader_path.
PSQL_BM25S_RELOCATE_ICU := $(if $(filter Darwin,$(HOST_OS))$(PSQL_BM25S_ICU_PREFIX),1,)

# pg_textsearch is the stannum benchmark comparison target, not a bundled
# extension. Do not add it to EXTENSIONS or `all`. To run
# tools/bench_stannum_vs_pg_textsearch.py, provision an external PG18.4 build
# into this server prefix (prefix-scoped install, not a .PHONY recipe).
# See tests/test_stannum_vs_pg_textsearch.py.

# No TimescaleDB release supports PostgreSQL 19 yet (2.32.3 stops at 18); pin
# the main commit (2.33.0-dev) that does, and move to the first 2.33 tag.
TIMESCALEDB_TAG := dc8715d7935b10f9dd552bc48757a0d93b2113e6
TIMESCALEDB_SHA256 := 150333dbc23c25aeddec8a9491f70ca63ad59c3d134c550344f87b135be14242
TIMESCALEDB_URL := https://codeload.github.com/wuxianliang/timescaledb/tar.gz/$(TIMESCALEDB_TAG)
TIMESCALEDB_DIR := timescaledb-$(TIMESCALEDB_TAG)

PG_CRON_TAG := v1.6.8
PG_CRON_COMMIT := 5cedfa472ccc83567aa23ec645925ed8489a7797
PG_CRON_REPO := https://github.com/citusdata/pg_cron.git
PG_CRON_DIR := pg_cron-$(PG_CRON_TAG)
PG_CRON_SOURCE_VERIFIED := $(PG_CRON_DIR)/.pgembed-source-verified

PG_NET_TAG := v0.20.5
PG_NET_COMMIT := a8299b11182ea5c974f5e89ae83e70e9e44e9e8f
PG_NET_REPO := https://github.com/supabase/pg_net.git
PG_NET_DIR := pg_net-$(PG_NET_TAG)
PG_NET_SOURCE_VERIFIED := $(PG_NET_DIR)/.pgembed-source-verified
# pg_net >= 0.20 requires the libcurl 7.83+ API, so the prefix must point at a
# curl new enough (the SDK/system libcurl on macOS, or the tree produced by
# tools/build_curl.sh in CI containers). Empty means the toolchain defaults.
PG_NET_CURL_PREFIX ?=
PG_NET_CURL_CPPFLAGS := $(if $(PG_NET_CURL_PREFIX),-I$(PG_NET_CURL_PREFIX)/include,) -D_GNU_SOURCE
PG_NET_CURL_LDFLAGS := $(if $(PG_NET_CURL_PREFIX),-L$(PG_NET_CURL_PREFIX)/lib,)

# On Linux the private curl must ship inside the install prefix: if the wheel
# only references it, auditwheel vendors whatever libcurl.so.4 the container
# resolves by default (7.61 on AlmaLinux 8), which lacks the
# curl_url_strerror/curl_easy_nextheader symbols pg_net needs at load time.
# macOS links the system libcurl straight into the white-listed /usr/lib.
PGEMBED_BUNDLES_CURL := 0
ifeq ($(HOST_OS),Linux)
ifneq ($(PG_NET_CURL_PREFIX),)
PGEMBED_BUNDLES_CURL := 1
endif
endif
ifneq ($(PGEMBED_BUNDLES_CURL),0)
$(INSTALL_PREFIX)/lib/libcurl.so.4: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_NET_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	@set -eu; \
	mkdir -p "$(INSTALL_PREFIX)/lib"; \
	cp -P "$(PG_NET_CURL_PREFIX)/lib/libcurl.so.4"* "$(INSTALL_PREFIX)/lib/"
CURL_BUNDLE_DEP := $(INSTALL_PREFIX)/lib/libcurl.so.4
PG_NET_CURL_LDFLAGS := -L$(INSTALL_PREFIX)/lib $(PG_NET_CURL_LDFLAGS)
else
CURL_BUNDLE_DEP :=
endif

PGSQL_HTTP_TAG := v1.7.0
PGSQL_HTTP_SHA256 := d0330cbf32b37be3bd7ce52919439c903a6f4e88e99e359de2db4050bc3ef726
PGSQL_HTTP_URL := https://github.com/pramsey/pgsql-http/archive/refs/tags/$(PGSQL_HTTP_TAG).tar.gz
PGSQL_HTTP_DIR := pgsql-http-$(PGSQL_HTTP_TAG)
# pgsql-http shells out to curl-config itself; keep the resolved path in the
# bundle identity so switching libcurl providers rebuilds the extension.
# Homebrew curl is keg-only, so on macOS this resolves to the SDK's
# /usr/bin/curl-config and links the system libcurl.
PGSQL_HTTP_CURL_CONFIG ?= $(shell command -v curl-config 2>/dev/null || echo curl-config)

# Pinned to our fork, which 0.1.0 (native jev_* predicates) published
# from: the upstream repo stopped at 93a5acb, a PG16/17-only 0.0.1 that needed
# patches/pg_typesafe-pg18-noreturn.patch to build at all. 0.1.0 declares the
# noreturn specifier PostgreSQL 18 wants, so the patch is gone — it was dropped
# after building 0.1.0 against PostgreSQL 18.4 with no changes. The Makefile
# resolves libcurl via pkg-config; point PKG_CONFIG_PATH at the private curl
# prefix when one is configured so every curl consumer links the same provider
# (empty: toolchain defaults, which on macOS falls back to -lcurl and links the
# SDK/system libcurl).
#
# The pin is the fork's main, not the local checkout's tip: their trees are
# identical, but only the pushed commit can be fetched by SHA.
PG_TYPESAFE_COMMIT := 11d9358b7f82e3af026e8f706177fa3fda1e6bb5
PG_TYPESAFE_VERSION := 0.1.0
PG_TYPESAFE_REPO := https://github.com/wuxianliang/pg_typesafe.git
PG_TYPESAFE_DIR := pg_typesafe-$(PG_TYPESAFE_COMMIT)
PG_TYPESAFE_SOURCE_VERIFIED := $(PG_TYPESAFE_DIR)/.pgembed-source-verified
PG_TYPESAFE_PKG_CONFIG_PATH := $(if $(PG_NET_CURL_PREFIX),$(PG_NET_CURL_PREFIX)/lib/pkgconfig,)

# Pinned to upstream master (not the 1.20220917 tag): commits after the tag fix a
# shadowed-variable bug in the trigger OLD-tuple path (5d538a9). No local patches;
# if one becomes necessary, vendor the tree in-repo instead of cloning.
PLSH_COMMIT := 8bcfab5a0f483fc7eda2ae93b6ef64d10565785c
PLSH_REPO := https://github.com/petere/plsh.git
PLSH_DIR := plsh-$(PLSH_COMMIT)
PLSH_SOURCE_VERIFIED := $(PLSH_DIR)/.pgembed-source-verified

# firebird_fdw is PGXS and needs libfq plus a Firebird client. Official
# Firebird platform archives supply libfbclient (TigerFS-style prebuilts);
# Linux tarballs omit libtommath.so.1, which we build privately.
FIREBIRD_FDW_TAG := 1.4.2
FIREBIRD_FDW_SHA256 := 0e76750b4b6ef1ebc125d0ed3d2b204e6e545bc7c1b1a8c6b3f712497138518b
FIREBIRD_FDW_URL := https://github.com/ibarwick/firebird_fdw/archive/refs/tags/$(FIREBIRD_FDW_TAG).tar.gz
FIREBIRD_FDW_DIR := firebird_fdw-$(FIREBIRD_FDW_TAG)
LIBFQ_TAG := 0.6.2
LIBFQ_SHA256 := d27fa0e0d1c58ee99e6344227067e6e96f81b98675ded631d10e32a69887e1b2
LIBFQ_URL := https://github.com/ibarwick/libfq/archive/refs/tags/$(LIBFQ_TAG).tar.gz
LIBFQ_DIR := libfq-$(LIBFQ_TAG)
LIBTOMMATH_TAG := v1.2.1
LIBTOMMATH_SHA256 := 068adaf5155d28d4ac976eb95ea0df1ecb362f20d777287154c22a24fdb35faa
LIBTOMMATH_URL := https://github.com/libtom/libtommath/archive/refs/tags/$(LIBTOMMATH_TAG).tar.gz
LIBTOMMATH_DIR := libtommath-1.2.1
FIREBIRD_CLIENT_VERSION := 5.0.3.1683-0
FIREBIRD_CLIENT_BASE := https://github.com/FirebirdSQL/firebird/releases/download/v5.0.3
FIREBIRD_CLIENT_SHA256_Darwin_arm64 := 07e06ba4c0f13c9c39b65b854d1e66b59bfcfbd1513c22e753f2d32421cc7fad
FIREBIRD_CLIENT_SHA256_Linux_x86_64 := ef281c53f85756288151a86831375c9ae668caaeccd1b18103d523ba8f444779
FIREBIRD_CLIENT_SHA256_Linux_arm64 := e375341466e625bf17e4416723c1465a646d44903011ac4b89f84afe1df3633e
ifeq ($(HOST_OS),Darwin)
FIREBIRD_CLIENT_OS_ARCH := macos-$(if $(filter arm64 aarch64,$(HOST_ARCH)),arm64,x64)
FIREBIRD_CLIENT_ARCHIVE := Firebird-$(FIREBIRD_CLIENT_VERSION)-$(FIREBIRD_CLIENT_OS_ARCH).pkg
FIREBIRD_CLIENT_SHA256 := $(FIREBIRD_CLIENT_SHA256_Darwin_$(if $(filter arm64 aarch64,$(HOST_ARCH)),arm64,x86_64))
else
FIREBIRD_CLIENT_OS_ARCH := linux-$(if $(filter arm64 aarch64,$(HOST_ARCH)),arm64,x64)
FIREBIRD_CLIENT_ARCHIVE := Firebird-$(FIREBIRD_CLIENT_VERSION)-$(FIREBIRD_CLIENT_OS_ARCH).tar.gz
FIREBIRD_CLIENT_SHA256 := $(FIREBIRD_CLIENT_SHA256_Linux_$(if $(filter arm64 aarch64,$(HOST_ARCH)),arm64,x86_64))
endif
FIREBIRD_CLIENT_URL := $(FIREBIRD_CLIENT_BASE)/$(FIREBIRD_CLIENT_ARCHIVE)
FIREBIRD_FDW_DEPS_DIR := firebird-fdw-deps
FIREBIRD_FDW_DEPS_PREFIX ?= $(abspath $(FIREBIRD_FDW_DEPS_DIR))
FIREBIRD_FDW_DEPS_STAMP := $(FIREBIRD_FDW_DEPS_PREFIX)/.pgembed-deps-complete
FIREBIRD_FDW_DEPS_SCRIPT := ../tools/build_firebird_fdw_deps.sh
FIREBIRD_FDW_DEPS_RECIPE := v2

# pgmq is a SQL-only PGXS extension (PL/pgSQL, no shared library). Partitioned
# queues need pg_partman, which is bundled without its optional background worker
# (agent maintenance uses pg_cron instead of pg_partman_bgw).
PGMQ_TAG := v1.12.0
PGMQ_SHA256 := e6bdbb2311a3bbf34439871a99ee1e5e87c79fdca2b1e6784411a51b079314d1
PGMQ_URL := https://github.com/pgmq/pgmq/archive/refs/tags/$(PGMQ_TAG).tar.gz
PGMQ_DIR := pgmq-$(PGMQ_TAG)

PG_PARTMAN_TAG := v5.5.0
PG_PARTMAN_SHA256 := a3f100ae871677f0012579f58542c174900297f664a4ad2be0256e7ee5e33502
PG_PARTMAN_URL := https://github.com/pgpartman/pg_partman/archive/refs/tags/$(PG_PARTMAN_TAG).tar.gz
PG_PARTMAN_DIR := pg_partman-$(PG_PARTMAN_TAG)

# SQL-only TAP suite. The control file's module_pathname is substitution-only;
# there is no shared library.
PGTAP_TAG := v1.3.4
PGTAP_SHA256 := d2c951afb296a001d21785611a8e966e3f8fa3f5bfbd929396a5130c0152f314
PGTAP_URL := https://github.com/theory/pgtap/archive/refs/tags/$(PGTAP_TAG).tar.gz
PGTAP_DIR := pgtap-$(PGTAP_TAG)

# gnomon is two PGXS extensions from one tree: a SQL-only core (`gnomon`) and
# an optional C module (`gnomon_c`). The core is what CREATE EXTENSION gnomon
# installs; the C module adds routing, locks, a faster write path and the
# heartbeat worker, and needs shared_preload_libraries = 'gnomon_c'.
#
# v1.0.2 is tagged upstream (4c16655), but the pinned commit sits 2 commits ahead
# of it: it carries the _stamp_fresh history-write ordering fix for concurrent key
# reuse. Pin that commit (the local checkout's HEAD) so the bundle ships the fix;
# GNOMON_VERSION makes reattestation fail if the installed payload ever comes from
# a different tree.
# wuxianliang/gnomon main: upstream bc06431 plus the PostgreSQL 19 port of
# gnomon_c (scan flags, ExecInsertIndexTuples, ShmemInitHash, JsonbInState,
# planner and post_parse_analyze hooks, replorigin_xact_state), every change
# guarded by PG_VERSION_NUM.
GNOMON_COMMIT := f60d5be8e2af7b3a37b54867736be34999b3e97f
GNOMON_VERSION := 1.0.2
GNOMON_REPO := https://github.com/wuxianliang/gnomon.git
GNOMON_SHA256 := b3bfc7ccd2dd7be7022a93babcb02aab5e8c2d55a3b8f7726cf82c31db393993
GNOMON_URL := https://codeload.github.com/wuxianliang/gnomon/tar.gz/$(GNOMON_COMMIT)
GNOMON_DIR := gnomon-$(GNOMON_COMMIT)

# pgrx extension. supabase/pg_jsonschema has no PostgreSQL 19 build yet; pin
# the head of supabase/pg_jsonschema#111 (pgsty's port: pgrx 0.20.1 and a
# pg19 feature), which Pigsty ships for PostgreSQL 19. cargo-pgrx is installed
# into the source tree so it never collides with another CLI on the host.
# wuxianliang/pg_jsonschema main: that port (a49dfe7) plus the two helpers that
# left pgrx in 0.20.
PG_JSONSCHEMA_COMMIT := c4126575a2e44fff092cf3c636d8a66b85f1779a
PG_JSONSCHEMA_REPO := https://github.com/wuxianliang/pg_jsonschema.git
PG_JSONSCHEMA_DIR := pg_jsonschema-$(PG_JSONSCHEMA_COMMIT)
PG_JSONSCHEMA_SOURCE_VERIFIED := $(PG_JSONSCHEMA_DIR)/.pgembed-source-verified
PG_JSONSCHEMA_PGRX_VERSION := 0.20.1
PG_JSONSCHEMA_PGRX_ROOT := $(PG_JSONSCHEMA_DIR)/.pgrx-cli
PG_JSONSCHEMA_PGRX_HOME := $(PG_JSONSCHEMA_DIR)/.pgrx-home

TIGERFS_TAG ?= v0.7.0
TIGERFS_OS ?= $(HOST_OS)
TIGERFS_ARCH ?= $(if $(filter arm64 aarch64,$(HOST_ARCH)),arm64,$(if $(filter x86_64 amd64,$(HOST_ARCH)),x86_64,$(error unsupported TIGERFS_ARCH for tigerfs: $(HOST_ARCH))))
TIGERFS_ARCHIVE := tigerfs_$(TIGERFS_OS)_$(TIGERFS_ARCH).tar.gz
TIGERFS_BASE := https://github.com/timescale/tigerfs/releases/download/$(TIGERFS_TAG)
TIGERFS_SHA256_Linux_x86_64 := fe30c217a5467003d4a9c8602d0f46ce2a59fe14ba142934137bffb36f965a7d
TIGERFS_SHA256_Linux_arm64 := 3527c554203f8bacc0a2104c1a6905ac60233e980dfa488cb03693ad061e1033
TIGERFS_SHA256_Darwin_arm64 := 5093a167654626d6d04b9dbe78cb29c385f1621a1c68160a1cbd75014afcc78d
TIGERFS_SHA256_Darwin_x86_64 := c62f7017e63750de4ae9375fb9becb1a50f0006ed44dfaee23d697f806094df9
TIGERFS_EXPECTED_SHA256 := $(TIGERFS_SHA256_$(TIGERFS_OS)_$(TIGERFS_ARCH))
TIGERFS_SELECTED := $(filter tigerfs,$(EXTENSIONS) $(MAKECMDGOALS))

# pgrx extension (Rust). Pinned by commit to our fork (wuxianliang/stannum),
# which carries the optional jieba tokenizer for word-level Chinese
# segmentation; never push to the upstream TeamSpringbird repository. The
# extension crate lives in the postgres/ workspace member, so the build runs
# there. cargo-pgrx is installed into the source tree so it does not collide
# with pg_jsonschema's CLI. The pin is the fork's pg19 branch (pgrx 0.20.1).
#
# This pin is the identity of the stannum release build this bundle ships, so
# it must name the candidate being measured, never a nearby tree. It is the
# `v0.5.1` tag, the patch release that makes the planner hook tolerate a
# database with no stannum access method yet — the state an extension script
# leaves between creating the amhandler function and creating the method.
# 0.5.0 fails planning any query in that window, which is what stopped the
# pg-agent v13 baseline, so 0.5.0 is not a candidate: 0.5.1 is the first
# release that behaves. No catalog object changes between them, so the upgrade
# is a no-op and object identities survive it.
#
# STANNUM_VERSION is the version that commit ships, declared here because it is
# the other half of the identity: the release-gate job and tests/test_bundled_tools.py
# both read it instead of carrying their own copy, so a stannum release moves one
# line rather than three. Both came from literals that went stale — 0.5.0 was
# still expected after 0.5.1 shipped, twice in the tests and once in the gate
# job's own check.
STANNUM_COMMIT := fe4d352873084bd1e2fad9393fb4feebf6a1e395
STANNUM_VERSION := 0.5.1
STANNUM_REPO := https://github.com/wuxianliang/stannum.git
STANNUM_DIR := stannum-$(STANNUM_COMMIT)
STANNUM_SOURCE_VERIFIED := $(STANNUM_DIR)/.pgembed-source-verified
STANNUM_PGRX_VERSION := 0.20.1
STANNUM_PGRX_ROOT := $(STANNUM_DIR)/.pgrx-cli
STANNUM_PGRX_HOME := $(STANNUM_DIR)/.pgrx-home

# Kyber is a plain C/PGXS extension. Pin main rather than the v0.1.1 tag:
# main keeps the same 0.1.1 catalog version while carrying the post-release
# worker fixes the live-query path needs. KYBER_VERSION is still the control
# file's expected default_version, so reattestation fails if the pin and the
# installed payload drift apart.
KYBER_COMMIT := d53dec23785d5b3c405b40b241ae8f265398016c
KYBER_VERSION := 0.1.1
KYBER_REPO := https://github.com/wuxianliang/kyber.git
KYBER_DIR := kyber-$(KYBER_COMMIT)
KYBER_SOURCE_VERIFIED := $(KYBER_DIR)/.pgembed-source-verified

# pggql (CREATE EXTENSION pg_gql) is a C/PGXS graph extension whose native
# table AMs adapt PostgreSQL 18.7 heap code; it refuses to load on any other
# server minor than the one it was built against. Pin the wuxianliang/pggql
# commit whose native AMs write logical-decodable tuples at wal_level=logical,
# so graph writes and Kyber live queries can share one cluster. It links ICU
# the same way psql_bm25s does.
PGGQL_COMMIT := ddc189ce919d101278e21a9d95dc6228fcf52ddf
PGGQL_VERSION := 1.0.0
PGGQL_REPO := https://github.com/wuxianliang/pggql.git
PGGQL_DIR := pggql-$(PGGQL_COMMIT)
PGGQL_SOURCE_VERIFIED := $(PGGQL_DIR)/.pgembed-source-verified
PGGQL_ICU_LIBS := $(PSQL_BM25S_LDFLAGS)
PGGQL_COPT := $(if $(PSQL_BM25S_ICU_PREFIX),-I$(PSQL_BM25S_ICU_PREFIX)/include,)

# pg_sexp is a plain C/PGXS S-expression type (jsonb-like, GIN/hash indexes).
# Upstream gdiazlo/pg_sexp has no release tags; pin the wuxianliang mirror, which
# adds fixes for binary input, number range/round-trip and cdr hashing.
PG_SEXP_COMMIT := ef253623b6d2afec04a6dcfdd19caf19c8e36345
PG_SEXP_VERSION := 0.1.0
PG_SEXP_REPO := https://github.com/wuxianliang/pg_sexp.git
PG_SEXP_DIR := pg_sexp-$(PG_SEXP_COMMIT)
PG_SEXP_SOURCE_VERIFIED := $(PG_SEXP_DIR)/.pgembed-source-verified

NATIVE_BUILD_DIRS := $(POSTGRES_SRC) $(POSTGRES_BLD) $(PGVECTOR_DIR) $(VECTORCHORD_DIR) $(PSQL_BM25S_DIR) $(TIMESCALEDB_DIR) $(PG_CRON_DIR) $(PG_NET_DIR) $(PGSQL_HTTP_DIR) $(PLSH_DIR) $(FIREBIRD_FDW_DIR) $(LIBFQ_DIR) $(LIBTOMMATH_DIR) $(FIREBIRD_FDW_DEPS_DIR) $(PGMQ_DIR) $(PG_PARTMAN_DIR) $(PGTAP_DIR) $(GNOMON_DIR) $(PG_JSONSCHEMA_DIR) $(PG_TYPESAFE_DIR) $(STANNUM_DIR) $(KYBER_DIR) $(PGGQL_DIR) $(PG_SEXP_DIR) $(OSSP_UUID_DIR) $(PROVSQL_DIR) $(UUID_OSSP_DIR)

.PHONY: FORCE
FORCE:

# Stable, content-checked bundle identity. A changed recipe removes the entire
# native prefix and every unpacked source/build tree before any target is tested.
$(POSTGRES_BUNDLE_CONFIG_STAMP): FORCE
	@set -eu; \
	stamp_dir=$$(dirname "$@"); mkdir -p "$$stamp_dir"; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	printf '%s\n' \
		'schema=1' \
		'recipe=pgembed-postgresql-$(POSTGRES_MAJOR)-bundle-v2' \
		'postgres_major=$(POSTGRES_MAJOR)' \
		'postgres_version=$(POSTGRES_VERSION)' \
		'postgres_ref=$(POSTGRES_SRC_REF)' \
		'postgres_commit=$(POSTGRES_SOURCE_COMMIT)' \
		'postgres_configure=$(POSTGRES_CONFIGURE_FLAGS)' \
		'install_relativize=v1' \
		'install_prefix=$(abspath $(INSTALL_PREFIX))' \
		'host_os=$(HOST_OS)' \
		'host_arch=$(HOST_ARCH)' \
		'libc=$(LIBC_NAME)' \
		'dlsuffix=$(PG_DLSUFFIX)' \
		'macosx_deployment_target=$(MACOSX_DEPLOYMENT_TARGET)' \
		'is_musl=$(IS_MUSL)' \
		'has_libcurl=$(HAS_LIBCURL)' \
		'requested_extensions=$(REQUESTED_EXTENSIONS)' \
		'final_extensions=$(FINAL_EXTENSIONS)' \
		'skipped_extensions=$(SKIPPED_EXTENSIONS)' \
		'pgvector=$(PGVECTOR_TAG):$(PGVECTOR_SHA256)' \
		'provsql=$(PROVSQL_TAG):$(PROVSQL_SHA256)' \
		'provsql_boost_prefix=$(PROVSQL_BOOST_PREFIX)' \
		'uuid-ossp=$(POSTGRES_SOURCE_COMMIT)' \
		'ossp_uuid=$(OSSP_UUID_TAG):$(OSSP_UUID_SHA256)' \
		'vectorchord=$(VECTORCHORD_TAG):$(VECTORCHORD_SHA256)' \
		'psql_bm25s=$(PSQL_BM25S_COMMIT)' \
		'psql_bm25s_icu_prefix=$(PSQL_BM25S_ICU_PREFIX)' \
		'psql_bm25s_ldflags=$(PSQL_BM25S_LDFLAGS)' \
		'timescaledb=$(TIMESCALEDB_TAG):$(TIMESCALEDB_SHA256)' \
		'pg_cron=$(PG_CRON_TAG):$(PG_CRON_COMMIT)' \
		'pg_net=$(PG_NET_TAG):$(PG_NET_COMMIT)' \
		'pg_net_curl_prefix=$(PG_NET_CURL_PREFIX)' \
		'curl_bundled_in_prefix=$(PGEMBED_BUNDLES_CURL)' \
		'pg_net_curl_cppflags=$(PG_NET_CURL_CPPFLAGS)' \
		'pg_net_curl_ldflags=$(PG_NET_CURL_LDFLAGS)' \
		'pgsql_http=$(PGSQL_HTTP_TAG):$(PGSQL_HTTP_SHA256)' \
		'pgsql_http_curl_config=$(PGSQL_HTTP_CURL_CONFIG)' \
		'plsh=$(PLSH_COMMIT)' \
		'firebird_fdw=$(FIREBIRD_FDW_TAG):$(FIREBIRD_FDW_SHA256)' \
		'libfq=$(LIBFQ_TAG):$(LIBFQ_SHA256)' \
		'libtommath=$(LIBTOMMATH_TAG):$(LIBTOMMATH_SHA256)' \
		'firebird_client=$(FIREBIRD_CLIENT_VERSION):$(FIREBIRD_CLIENT_OS_ARCH):$(FIREBIRD_CLIENT_SHA256)' \
		'firebird_fdw_deps_prefix=$(abspath $(FIREBIRD_FDW_DEPS_PREFIX))' \
		'firebird_fdw_deps_recipe=$(FIREBIRD_FDW_DEPS_RECIPE)' \
		'pgmq=$(PGMQ_TAG):$(PGMQ_SHA256)' \
		'pg_partman=$(PG_PARTMAN_TAG):$(PG_PARTMAN_SHA256)' \
		'pgtap=$(PGTAP_TAG):$(PGTAP_SHA256)' \
		'gnomon=$(GNOMON_COMMIT)' \
		'gnomon_c=$(GNOMON_COMMIT)' \
		'gnomon_version=$(GNOMON_VERSION)' \
		'pg_jsonschema=$(PG_JSONSCHEMA_COMMIT)' \
		'pg_jsonschema_pgrx=$(PG_JSONSCHEMA_PGRX_VERSION)' \
		'pg_typesafe=$(PG_TYPESAFE_COMMIT)' \
		'stannum=$(STANNUM_COMMIT)' \
		'stannum_pgrx=$(STANNUM_PGRX_VERSION)' \
		'kyber=$(KYBER_COMMIT)' \
		'kyber_version=$(KYBER_VERSION)' \
		'pggql=$(PGGQL_COMMIT)' \
		'pggql_version=$(PGGQL_VERSION)' \
		'pggql_icu_libs=$(PGGQL_ICU_LIBS)' \
		'pg_sexp=$(PG_SEXP_COMMIT)' \
		'pg_sexp_version=$(PG_SEXP_VERSION)' \
		'contrib_install=v1' \
		'openssl_prefix=$(OPENSSL_PREFIX)' \
		'tigerfs=$(TIGERFS_TAG):$(TIGERFS_OS):$(TIGERFS_ARCH):$(TIGERFS_EXPECTED_SHA256)' \
		'rust_toolchain=$(RUST_TOOLCHAIN)' \
		'cargo_pgrx_version=$(CARGO_PGRX_VERSION)' > "$$tmp"; \
	if cmp -s "$$tmp" "$@"; then \
		if test -d "$(INSTALL_PREFIX)" && { ! test -x "$(INSTALL_PREFIX)/bin/postgres" || ! test -x "$(INSTALL_PREFIX)/bin/pg_config" || ! test -x "$(INSTALL_PREFIX)/bin/pg_ctl" || ! test -x "$(INSTALL_PREFIX)/bin/psql"; }; then rm -rf "$(INSTALL_PREFIX)"; fi; \
		if test "$(BUNDLE_COMPLETION_REQUIRED)" = 1 && test -d "$(INSTALL_PREFIX)" && { ! test -f "$(BUNDLE_COMPLETION_MARKER)" || ! test -f "$(INSTALL_PREFIX)/share/pgembed/build-metadata.json"; }; then rm -rf "$(INSTALL_PREFIX)"; fi; \
		exit 0; \
	fi; \
	rm -rf "$(INSTALL_PREFIX)" $(NATIVE_BUILD_DIRS); \
	mv -f "$$tmp" "$@"

.PHONY: all postgres pgvector provsql uuid-ossp vectorchord psql_bm25s timescaledb pg_cron pg_net pgsql_http plsh firebird_fdw pgmq pg_partman pgtap gnomon gnomon_c pg_jsonschema pg_typesafe tigerfs stannum kyber pggql pg_sexp relativize bundle-metadata reattest
all: postgres $(EXTENSIONS) relativize bundle-metadata
postgres: $(INSTALL_PREFIX)/bin/postgres
pgvector: postgres $(INSTALL_PREFIX)/lib/postgresql/vector.$(PG_DLSUFFIX)
provsql: postgres $(INSTALL_PREFIX)/lib/postgresql/provsql.$(PG_DLSUFFIX)
uuid-ossp: postgres $(INSTALL_PREFIX)/lib/postgresql/uuid-ossp.$(PG_DLSUFFIX)
vectorchord: postgres $(INSTALL_PREFIX)/lib/postgresql/vchord.$(PG_DLSUFFIX)
psql_bm25s: postgres $(INSTALL_PREFIX)/lib/postgresql/psql_bm25s.$(PG_DLSUFFIX)
timescaledb: postgres $(INSTALL_PREFIX)/lib/postgresql/timescaledb.$(PG_DLSUFFIX)
pg_cron: postgres $(INSTALL_PREFIX)/lib/postgresql/pg_cron.$(PG_DLSUFFIX)
pg_net: postgres $(INSTALL_PREFIX)/lib/postgresql/pg_net.$(PG_DLSUFFIX)
pgsql_http: postgres $(INSTALL_PREFIX)/lib/postgresql/http.$(PG_DLSUFFIX)
plsh: postgres $(INSTALL_PREFIX)/lib/postgresql/plsh.$(PG_DLSUFFIX)
ifeq ($(IS_MUSL),1)
firebird_fdw:
	$(error firebird_fdw is unsupported on musl)
else
firebird_fdw: postgres $(INSTALL_PREFIX)/lib/postgresql/firebird_fdw.$(PG_DLSUFFIX)
endif
pgmq: postgres $(INSTALL_PREFIX)/share/postgresql/extension/pgmq.control
pg_partman: postgres $(INSTALL_PREFIX)/share/postgresql/extension/pg_partman.control
pgtap: postgres $(INSTALL_PREFIX)/share/postgresql/extension/pgtap.control
# One recipe installs both gnomon extensions; `gnomon_c` depends on it so
# `all` can list the pair without racing two builds in the same source tree.
gnomon: postgres $(INSTALL_PREFIX)/share/postgresql/extension/gnomon.control
gnomon_c: gnomon
ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
pg_jsonschema: postgres $(INSTALL_PREFIX)/lib/postgresql/pg_jsonschema.$(PG_DLSUFFIX)
else
pg_jsonschema:
	$(error pg_jsonschema is unsupported on musl)
endif
pg_typesafe: postgres $(INSTALL_PREFIX)/lib/postgresql/typesafe.$(PG_DLSUFFIX)
tigerfs: postgres $(INSTALL_PREFIX)/bin/tigerfs
ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
stannum: postgres $(INSTALL_PREFIX)/lib/postgresql/stannum.$(PG_DLSUFFIX)
else
stannum:
	$(error stannum is unsupported on musl)
endif
kyber: postgres $(INSTALL_PREFIX)/lib/postgresql/kyber.$(PG_DLSUFFIX)
pggql: postgres $(INSTALL_PREFIX)/lib/postgresql/pg_gql.$(PG_DLSUFFIX)
pg_sexp: postgres $(INSTALL_PREFIX)/lib/postgresql/pg_sexp.$(PG_DLSUFFIX)

$(POSTGRES_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	tmpdir="$$(mktemp -d)"; \
	trap 'rm -rf "$$tmpdir"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 \
		-o "$$tmpdir/postgres.tar.gz" "$(POSTGRES_TARBALL_URL)"; \
	printf '%s  %s\n' '$(POSTGRES_TARBALL_SHA256)' "$$tmpdir/postgres.tar.gz" | $(SHA256_CMD) -c -; \
	rm -rf "$(POSTGRES_SRC)"; \
	mkdir -p "$(POSTGRES_SRC)"; \
	tar -xzf "$$tmpdir/postgres.tar.gz" -C "$(POSTGRES_SRC)" --strip-components=1; \
	test -f "$(POSTGRES_SRC)/configure"; \
	touch "$@"

$(POSTGRES_BLD)/config.status: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(POSTGRES_SOURCE_VERIFIED)
	mkdir -p $(POSTGRES_BLD)
	cd $(POSTGRES_BLD) && $(POSTGRES_OPENSSL_ENV) OPENSSL_CFLAGS="$(POSTGRES_OPENSSL_CFLAGS)" OPENSSL_LIBS="$(POSTGRES_OPENSSL_LIBS)" ../$(POSTGRES_SRC)/configure --prefix=$(INSTALL_PREFIX) $(POSTGRES_CONFIGURE_FLAGS)

$(POSTGRES_BLD)/src/bin/initdb/initdb: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(POSTGRES_BLD)/config.status
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(POSTGRES_BLD) -j$(BUILD_JOBS)

$(INSTALL_PREFIX)/bin/postgres: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(POSTGRES_BLD)/src/bin/initdb/initdb
	mkdir -p $(INSTALL_PREFIX)
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(POSTGRES_BLD) install
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(POSTGRES_BLD)/contrib -j$(BUILD_JOBS)
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(POSTGRES_BLD)/contrib install
ifeq ($(HOST_OS),Darwin)
	@set -eu; \
	if test -z "$(OPENSSL_PREFIX)" || test ! -f "$(OPENSSL_PREFIX)/lib/libssl.3.dylib"; then \
		echo "pgcrypto requires OpenSSL; install Homebrew openssl@3" >&2; \
		exit 1; \
	fi; \
	mkdir -p "$(INSTALL_PREFIX)/lib"; \
	cp "$(OPENSSL_PREFIX)/lib/libssl.3.dylib" "$(INSTALL_PREFIX)/lib/"; \
	cp "$(OPENSSL_PREFIX)/lib/libcrypto.3.dylib" "$(INSTALL_PREFIX)/lib/"
endif

$(PGVECTOR_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PGVECTOR_URL)"; \
	printf '%s  %s\n' '$(PGVECTOR_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PGVECTOR_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGVECTOR_DIR).tar.gz
	printf '%s  %s\n' '$(PGVECTOR_SHA256)' '$(PGVECTOR_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(PGVECTOR_DIR)
	tar xzf $(PGVECTOR_DIR).tar.gz -C $(PGVECTOR_DIR) --strip-components=1
	touch $@

$(INSTALL_PREFIX)/lib/postgresql/vector.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGVECTOR_DIR)/Makefile $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PGVECTOR_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) OPTFLAGS= && $(MAKE) -C $(PGVECTOR_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config OPTFLAGS= install

# --- ProvSQL and its uuid-ossp dependency -------------------------------
#
# ProvSQL's control file requires uuid-ossp, and the bundle's PostgreSQL was
# configured without --with-uuid, so contrib/uuid-ossp is built out of tree
# from the pinned PostgreSQL source against a private static OSSP UUID. That
# keeps both artifacts free of a libossp-uuid runtime dependency.
ifeq ($(HOST_OS),Darwin)
PROVSQL_BOOST_DEP := $(PROVSQL_BOOST_ARCHIVE)
PROVSQL_BOOST_MAKE_ARGS := BOOST_INSTALL_PATH=$(PROVSQL_BOOST_DIR)
else
PROVSQL_BOOST_DEP :=
PROVSQL_BOOST_MAKE_ARGS :=
endif

$(OSSP_UUID_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(OSSP_UUID_URL)"; \
	printf '%s  %s\n' '$(OSSP_UUID_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(OSSP_UUID_DIR)/configure: $(OSSP_UUID_DIR).tar.gz
	printf '%s  %s\n' '$(OSSP_UUID_SHA256)' '$(OSSP_UUID_DIR).tar.gz' | $(SHA256_CMD) -c -
	rm -rf "$(OSSP_UUID_DIR)"
	mkdir -p "$(OSSP_UUID_DIR)"
	tar xzf "$(OSSP_UUID_DIR).tar.gz" -C "$(OSSP_UUID_DIR)" --strip-components=1
	touch $@

# -fPIC: the static archive is linked into a shared object (uuid-ossp.so).
# Without it x86_64 ld rejects the archive with "relocation R_X86_64_32
# against .rodata.str1.8 can not be used when making a shared object";
# aarch64 happens to tolerate the non-PIC objects, x86_64 does not.
$(OSSP_UUID_INSTALLED): $(OSSP_UUID_DIR)/configure
	cd "$(OSSP_UUID_DIR)" && ./configure \
		--prefix="$(OSSP_UUID_PREFIX)" \
		--includedir="$(OSSP_UUID_PREFIX)/include/ossp" \
		$(OSSP_UUID_BUILD_ARGS) \
		CFLAGS="-O2 -fcommon -fPIC -Wno-implicit-function-declaration"
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C "$(OSSP_UUID_DIR)" -j$(BUILD_JOBS)
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C "$(OSSP_UUID_DIR)" install
	touch $@

$(UUID_OSSP_DIR)/Makefile: $(POSTGRES_SOURCE_VERIFIED)
	rm -rf "$(UUID_OSSP_DIR)"
	mkdir -p "$(UUID_OSSP_DIR)"
	cp -R "$(POSTGRES_SRC)/contrib/uuid-ossp/." "$(UUID_OSSP_DIR)/"
	touch $@

$(INSTALL_PREFIX)/lib/postgresql/uuid-ossp.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(UUID_OSSP_DIR)/Makefile $(OSSP_UUID_INSTALLED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C "$(UUID_OSSP_DIR)" USE_PGXS=1 PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config PG_CPPFLAGS="-DHAVE_UUID_OSSP -DHAVE_OSSP_UUID_H -I$(OSSP_UUID_PREFIX)/include" UUID_LIBS="$(OSSP_UUID_PREFIX)/lib/libuuid.a" -j$(BUILD_JOBS) && $(MAKE) -C "$(UUID_OSSP_DIR)" USE_PGXS=1 PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config PG_CPPFLAGS="-DHAVE_UUID_OSSP -DHAVE_OSSP_UUID_H -I$(OSSP_UUID_PREFIX)/include" UUID_LIBS="$(OSSP_UUID_PREFIX)/lib/libuuid.a" install

$(PROVSQL_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PROVSQL_URL)"; \
	printf '%s  %s\n' '$(PROVSQL_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PROVSQL_DIR)/Makefile: $(PROVSQL_DIR).tar.gz
	printf '%s  %s\n' '$(PROVSQL_SHA256)' '$(PROVSQL_DIR).tar.gz' | $(SHA256_CMD) -c -
	rm -rf "$(PROVSQL_DIR)"
	mkdir -p "$(PROVSQL_DIR)"
	tar xzf "$(PROVSQL_DIR).tar.gz" -C "$(PROVSQL_DIR)" --strip-components=1
	touch $@

$(PROVSQL_BOOST_ARCHIVE): $(PROVSQL_DIR)/Makefile
	@set -eu; \
	if test -z "$(PROVSQL_BOOST_PREFIX)" || test ! -f "$(PROVSQL_BOOST_PREFIX)/lib/libboost_serialization.a"; then \
		echo "provsql requires Boost: install it (brew install boost) or set PROVSQL_BOOST_PREFIX" >&2; \
		exit 1; \
	fi; \
	mkdir -p "$(PROVSQL_BOOST_DIR)/lib"; \
	cp "$(PROVSQL_BOOST_PREFIX)/lib/libboost_serialization.a" "$(PROVSQL_BOOST_ARCHIVE)"; \
	ln -sfn "$(PROVSQL_BOOST_PREFIX)/include" "$(PROVSQL_BOOST_DIR)/include"

$(INSTALL_PREFIX)/lib/postgresql/provsql.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PROVSQL_DIR)/Makefile $(PROVSQL_BOOST_DEP) $(INSTALL_PREFIX)/lib/postgresql/uuid-ossp.$(PG_DLSUFFIX) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C "$(PROVSQL_DIR)" PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config $(PROVSQL_BOOST_MAKE_ARGS) -j$(BUILD_JOBS) && $(MAKE) -C "$(PROVSQL_DIR)" PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config $(PROVSQL_BOOST_MAKE_ARGS) install

$(VECTORCHORD_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(VECTORCHORD_URL)"; \
	printf '%s  %s\n' '$(VECTORCHORD_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(VECTORCHORD_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(VECTORCHORD_DIR).tar.gz
	printf '%s  %s\n' '$(VECTORCHORD_SHA256)' '$(VECTORCHORD_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(VECTORCHORD_DIR)
	tar xzf $(VECTORCHORD_DIR).tar.gz -C $(VECTORCHORD_DIR) --strip-components=1
	touch $@

$(INSTALL_PREFIX)/lib/postgresql/vchord.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(VECTORCHORD_DIR)/Makefile $(INSTALL_PREFIX)/bin/postgres
ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
	unset MAKELEVEL MAKEFLAGS MFLAGS && export PATH="$$HOME/.cargo/bin:$$PATH" RUSTUP_TOOLCHAIN=$(RUST_TOOLCHAIN) && PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config $(MAKE) -C $(VECTORCHORD_DIR) build && PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config $(MAKE) -C $(VECTORCHORD_DIR) install
else
	$(error vectorchord is unsupported on musl)
endif

$(PSQL_BM25S_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PSQL_BM25S_DIR)"; \
	git init "$(PSQL_BM25S_DIR)"; \
	git -C "$(PSQL_BM25S_DIR)" remote add origin "$(PSQL_BM25S_REPO)"; \
	git -C "$(PSQL_BM25S_DIR)" fetch --depth 1 origin "$(PSQL_BM25S_COMMIT)"; \
	git -C "$(PSQL_BM25S_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PSQL_BM25S_DIR)" rev-parse HEAD)" = "$(PSQL_BM25S_COMMIT)"; \
	test -f "$(PSQL_BM25S_DIR)/Makefile"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/psql_bm25s.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PSQL_BM25S_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PSQL_BM25S_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config MAKEOVERRIDES= LDFLAGS="$(PSQL_BM25S_LDFLAGS)" -j$(BUILD_JOBS) && $(MAKE) -C $(PSQL_BM25S_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config MAKEOVERRIDES= LDFLAGS="$(PSQL_BM25S_LDFLAGS)" install
ifeq ($(PSQL_BM25S_RELOCATE_ICU),1)
	@set -eu; \
	for name in libicui18n libicuuc libicudata; do \
		dylib="$(PSQL_BM25S_ICU_PREFIX)/lib/$$name.$(PSQL_BM25S_ICU_MAJOR).dylib"; \
		base=$$(basename "$$dylib"); \
		cp "$$dylib" "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
		install_name_tool -id "@loader_path/$$base" "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
		install_name_tool -change "$$dylib" "@loader_path/$$base" "$(INSTALL_PREFIX)/lib/postgresql/psql_bm25s.$(PG_DLSUFFIX)"; \
		codesign --force --sign - --timestamp=none "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
		codesign --force --sign - --timestamp=none "$(INSTALL_PREFIX)/lib/postgresql/psql_bm25s.$(PG_DLSUFFIX)"; \
	done
endif

$(TIMESCALEDB_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(TIMESCALEDB_URL)"; \
	printf '%s  %s\n' '$(TIMESCALEDB_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(TIMESCALEDB_DIR)/bootstrap: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(TIMESCALEDB_DIR).tar.gz
	printf '%s  %s\n' '$(TIMESCALEDB_SHA256)' '$(TIMESCALEDB_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(TIMESCALEDB_DIR)
	tar xzf $(TIMESCALEDB_DIR).tar.gz -C $(TIMESCALEDB_DIR) --strip-components=1
	touch $@

$(INSTALL_PREFIX)/lib/postgresql/timescaledb.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(TIMESCALEDB_DIR)/bootstrap $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && export PATH="$(INSTALL_PREFIX)/bin:$$PATH" && cd $(TIMESCALEDB_DIR) && BUILD_FORCE_REMOVE=true ./bootstrap -DUSE_OPENSSL=0 && $(MAKE) -C build -j$(BUILD_JOBS) && $(MAKE) -C build install

$(PG_CRON_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PG_CRON_DIR)"; \
	git clone --depth 1 --branch "$(PG_CRON_TAG)" --single-branch "$(PG_CRON_REPO)" "$(PG_CRON_DIR)"; \
	test "$$(git -C "$(PG_CRON_DIR)" rev-parse HEAD)" = "$(PG_CRON_COMMIT)"; \
	test -f "$(PG_CRON_DIR)/Makefile"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/pg_cron.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_CRON_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PG_CRON_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(PG_CRON_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(PG_NET_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PG_NET_DIR)"; \
	git clone --depth 1 --branch "$(PG_NET_TAG)" --single-branch "$(PG_NET_REPO)" "$(PG_NET_DIR)"; \
	test "$$(git -C "$(PG_NET_DIR)" rev-parse HEAD)" = "$(PG_NET_COMMIT)"; \
	test -f "$(PG_NET_DIR)/Makefile"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/pg_net.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_NET_SOURCE_VERIFIED) $(CURL_BUNDLE_DEP) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PG_NET_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config CPPFLAGS="$(PG_NET_CURL_CPPFLAGS)" LDFLAGS="$(PG_NET_CURL_LDFLAGS)" -j$(BUILD_JOBS) && $(MAKE) -C $(PG_NET_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config CPPFLAGS="$(PG_NET_CURL_CPPFLAGS)" LDFLAGS="$(PG_NET_CURL_LDFLAGS)" install

$(PGSQL_HTTP_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PGSQL_HTTP_URL)"; \
	printf '%s  %s\n' '$(PGSQL_HTTP_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PGSQL_HTTP_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGSQL_HTTP_DIR).tar.gz
	printf '%s  %s\n' '$(PGSQL_HTTP_SHA256)' '$(PGSQL_HTTP_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(PGSQL_HTTP_DIR)
	tar xzf $(PGSQL_HTTP_DIR).tar.gz -C $(PGSQL_HTTP_DIR) --strip-components=1
	touch $@

$(INSTALL_PREFIX)/lib/postgresql/http.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGSQL_HTTP_DIR)/Makefile $(CURL_BUNDLE_DEP) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PGSQL_HTTP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config CURL_CONFIG="$(PGSQL_HTTP_CURL_CONFIG)" LDFLAGS="$(if $(CURL_BUNDLE_DEP),-L$(INSTALL_PREFIX)/lib,)" -j$(BUILD_JOBS) && $(MAKE) -C $(PGSQL_HTTP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config CURL_CONFIG="$(PGSQL_HTTP_CURL_CONFIG)" LDFLAGS="$(if $(CURL_BUNDLE_DEP),-L$(INSTALL_PREFIX)/lib,)" install

$(PLSH_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PLSH_DIR)"; \
	git init "$(PLSH_DIR)"; \
	git -C "$(PLSH_DIR)" remote add origin "$(PLSH_REPO)"; \
	git -C "$(PLSH_DIR)" fetch --depth 1 origin "$(PLSH_COMMIT)"; \
	git -C "$(PLSH_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PLSH_DIR)" rev-parse HEAD)" = "$(PLSH_COMMIT)"; \
	test -f "$(PLSH_DIR)/Makefile"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/plsh.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PLSH_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PLSH_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(PLSH_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(FIREBIRD_FDW_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(FIREBIRD_FDW_URL)"; \
	printf '%s  %s\n' '$(FIREBIRD_FDW_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(FIREBIRD_FDW_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(FIREBIRD_FDW_DIR).tar.gz
	printf '%s  %s\n' '$(FIREBIRD_FDW_SHA256)' '$(FIREBIRD_FDW_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(FIREBIRD_FDW_DIR)
	tar xzf $(FIREBIRD_FDW_DIR).tar.gz -C $(FIREBIRD_FDW_DIR) --strip-components=1
	touch $@

$(LIBFQ_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(LIBFQ_URL)"; \
	printf '%s  %s\n' '$(LIBFQ_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(LIBFQ_DIR)/configure: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(LIBFQ_DIR).tar.gz
	printf '%s  %s\n' '$(LIBFQ_SHA256)' '$(LIBFQ_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(LIBFQ_DIR)
	tar xzf $(LIBFQ_DIR).tar.gz -C $(LIBFQ_DIR) --strip-components=1
	touch $@

$(LIBTOMMATH_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(LIBTOMMATH_URL)"; \
	printf '%s  %s\n' '$(LIBTOMMATH_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(LIBTOMMATH_DIR)/makefile.unix: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(LIBTOMMATH_DIR).tar.gz
	printf '%s  %s\n' '$(LIBTOMMATH_SHA256)' '$(LIBTOMMATH_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(LIBTOMMATH_DIR)
	tar xzf $(LIBTOMMATH_DIR).tar.gz -C $(LIBTOMMATH_DIR) --strip-components=1
	touch $@

$(FIREBIRD_CLIENT_ARCHIVE):
	@set -eu; \
	if test -z "$(FIREBIRD_CLIENT_SHA256)"; then echo "no pinned SHA-256 for Firebird client $(FIREBIRD_CLIENT_OS_ARCH)" >&2; exit 1; fi; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(FIREBIRD_CLIENT_URL)"; \
	printf '%s  %s\n' '$(FIREBIRD_CLIENT_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(FIREBIRD_FDW_DEPS_STAMP): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(FIREBIRD_CLIENT_ARCHIVE) $(LIBFQ_DIR)/configure $(LIBTOMMATH_DIR)/makefile.unix $(FIREBIRD_FDW_DEPS_SCRIPT) $(INSTALL_PREFIX)/bin/postgres
	@set -eu; \
	printf '%s  %s\n' '$(FIREBIRD_CLIENT_SHA256)' '$(FIREBIRD_CLIENT_ARCHIVE)' | $(SHA256_CMD) -c -; \
	bash ../tools/build_firebird_fdw_deps.sh \
		--firebird-archive "$(abspath $(FIREBIRD_CLIENT_ARCHIVE))" \
		--libfq-src "$(abspath $(LIBFQ_DIR))" \
		--tommath-src "$(abspath $(LIBTOMMATH_DIR))" \
		--deps-prefix "$(FIREBIRD_FDW_DEPS_PREFIX)" \
		--install-prefix "$(abspath $(INSTALL_PREFIX))" \
		--jobs "$(BUILD_JOBS)"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/firebird_fdw.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(FIREBIRD_FDW_DIR)/Makefile $(FIREBIRD_FDW_DEPS_STAMP) $(INSTALL_PREFIX)/bin/postgres
ifeq ($(IS_MUSL),1)
	$(error firebird_fdw is unsupported on musl)
else
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(FIREBIRD_FDW_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config PG_CPPFLAGS="-I$(FIREBIRD_FDW_DEPS_PREFIX)/include" LDFLAGS="-L$(INSTALL_PREFIX)/lib" -j$(BUILD_JOBS) && $(MAKE) -C $(FIREBIRD_FDW_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config PG_CPPFLAGS="-I$(FIREBIRD_FDW_DEPS_PREFIX)/include" LDFLAGS="-L$(INSTALL_PREFIX)/lib" install
	mkdir -p $(INSTALL_PREFIX)/share/licenses/firebird_fdw
	cp $(FIREBIRD_FDW_DIR)/License $(INSTALL_PREFIX)/share/licenses/firebird_fdw/
endif

$(PGMQ_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PGMQ_URL)"; \
	printf '%s  %s\n' '$(PGMQ_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PGMQ_DIR)/pgmq-extension/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGMQ_DIR).tar.gz
	printf '%s  %s\n' '$(PGMQ_SHA256)' '$(PGMQ_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(PGMQ_DIR)
	tar xzf $(PGMQ_DIR).tar.gz -C $(PGMQ_DIR) --strip-components=1
	touch $@

# Two make invocations: pgmq copies sql/pgmq.sql to sql/pgmq--$(EXTVERSION).sql
# during `all`, and DATA=$(wildcard sql/*--*.sql) is expanded at parse time.
$(INSTALL_PREFIX)/share/postgresql/extension/pgmq.control: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGMQ_DIR)/pgmq-extension/Makefile $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PGMQ_DIR)/pgmq-extension PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(PGMQ_DIR)/pgmq-extension PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(PG_PARTMAN_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PG_PARTMAN_URL)"; \
	printf '%s  %s\n' '$(PG_PARTMAN_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PG_PARTMAN_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_PARTMAN_DIR).tar.gz
	printf '%s  %s\n' '$(PG_PARTMAN_SHA256)' '$(PG_PARTMAN_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(PG_PARTMAN_DIR)
	tar xzf $(PG_PARTMAN_DIR).tar.gz -C $(PG_PARTMAN_DIR) --strip-components=1
	touch $@

# SQL-only: NO_BGW=1 skips src/pg_partman_bgw. Two invocations because DATA
# includes the concatenated sql/pg_partman--$(EXTVERSION).sql produced by `all`.
$(INSTALL_PREFIX)/share/postgresql/extension/pg_partman.control: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_PARTMAN_DIR)/Makefile $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PG_PARTMAN_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config NO_BGW=1 -j$(BUILD_JOBS) && $(MAKE) -C $(PG_PARTMAN_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config NO_BGW=1 install

$(PGTAP_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(PGTAP_URL)"; \
	printf '%s  %s\n' '$(PGTAP_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(PGTAP_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGTAP_DIR).tar.gz
	printf '%s  %s\n' '$(PGTAP_SHA256)' '$(PGTAP_DIR).tar.gz' | $(SHA256_CMD) -c -
	mkdir -p $(PGTAP_DIR)
	tar xzf $(PGTAP_DIR).tar.gz -C $(PGTAP_DIR) --strip-components=1
	touch $@

# Two invocations: DATA includes sql/pgtap--$(EXTVERSION).sql generated by `all`.
$(INSTALL_PREFIX)/share/postgresql/extension/pgtap.control: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGTAP_DIR)/Makefile $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PGTAP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(PGTAP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(GNOMON_DIR).tar.gz:
	@set -eu; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp" "$(GNOMON_URL)"; \
	printf '%s  %s\n' '$(GNOMON_SHA256)' "$$tmp" | $(SHA256_CMD) -c -; \
	mv -f "$$tmp" "$@"

$(GNOMON_DIR)/Makefile: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(GNOMON_DIR).tar.gz
	printf '%s  %s\n' '$(GNOMON_SHA256)' '$(GNOMON_DIR).tar.gz' | $(SHA256_CMD) -c -
	rm -rf $(GNOMON_DIR)
	mkdir -p $(GNOMON_DIR)
	tar xzf $(GNOMON_DIR).tar.gz -C $(GNOMON_DIR) --strip-components=1
	grep -q "^default_version = '$(GNOMON_VERSION)'" $(GNOMON_DIR)/gnomon.control
	grep -q "^default_version = '$(GNOMON_VERSION)'" $(GNOMON_DIR)/src/c/gnomon_c.control
	touch $@

# The C module is optional at CREATE EXTENSION time, but its routing hooks and
# heartbeat worker only work when preloaded. Both extensions are installed here
# so a bundle-level `CREATE EXTENSION gnomon_c` never precedes its dependency.
$(INSTALL_PREFIX)/share/postgresql/extension/gnomon.control: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(GNOMON_DIR)/Makefile $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(GNOMON_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(GNOMON_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(GNOMON_DIR)/src/c PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(GNOMON_DIR)/src/c PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install
	test -f $(INSTALL_PREFIX)/lib/postgresql/gnomon_c.$(PG_DLSUFFIX)
	test -f $(INSTALL_PREFIX)/share/postgresql/extension/gnomon_c.control

$(PG_JSONSCHEMA_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PG_JSONSCHEMA_DIR)"; \
	git init "$(PG_JSONSCHEMA_DIR)"; \
	git -C "$(PG_JSONSCHEMA_DIR)" remote add origin "$(PG_JSONSCHEMA_REPO)"; \
	git -C "$(PG_JSONSCHEMA_DIR)" fetch --depth 1 origin "$(PG_JSONSCHEMA_COMMIT)"; \
	git -C "$(PG_JSONSCHEMA_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PG_JSONSCHEMA_DIR)" rev-parse HEAD)" = "$(PG_JSONSCHEMA_COMMIT)"; \
	test -f "$(PG_JSONSCHEMA_DIR)/Cargo.toml"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/pg_jsonschema.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_JSONSCHEMA_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
	@set -eu; \
	export PATH="$$HOME/.cargo/bin:$$PATH" RUSTUP_TOOLCHAIN="$(RUST_TOOLCHAIN)"; \
	pgrx_bin="$$(sh '$(abspath scripts/ensure-cargo-pgrx.sh)' '$(PG_JSONSCHEMA_PGRX_VERSION)' '$(abspath $(PG_JSONSCHEMA_PGRX_ROOT))')"; \
	export PATH="$$pgrx_bin:$$PATH" PGRX_HOME="$(abspath $(PG_JSONSCHEMA_PGRX_HOME))"; \
	unset MAKELEVEL MAKEFLAGS MFLAGS; \
	cargo pgrx init --pg$(POSTGRES_MAJOR)="$(INSTALL_PREFIX)/bin/pg_config"; \
	cd "$(PG_JSONSCHEMA_DIR)" && cargo pgrx install --release --no-default-features --features pg$(POSTGRES_MAJOR) --pg-config "$(INSTALL_PREFIX)/bin/pg_config"
else
	$(error pg_jsonschema is unsupported on musl)
endif

$(PG_TYPESAFE_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PG_TYPESAFE_DIR)"; \
	git init "$(PG_TYPESAFE_DIR)"; \
	git -C "$(PG_TYPESAFE_DIR)" remote add origin "$(PG_TYPESAFE_REPO)"; \
	git -C "$(PG_TYPESAFE_DIR)" fetch --depth 1 origin "$(PG_TYPESAFE_COMMIT)"; \
	git -C "$(PG_TYPESAFE_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PG_TYPESAFE_DIR)" rev-parse HEAD)" = "$(PG_TYPESAFE_COMMIT)"; \
	test -f "$(PG_TYPESAFE_DIR)/Makefile"; \
	touch "$@"
# libcurl comes from the extension Makefile's own pkg-config lookup; the
# recipe only steers it at the private curl when PG_NET_CURL_PREFIX is set
# (see PG_TYPESAFE_PKG_CONFIG_PATH). On Linux the bundled libcurl.so.4 must
# exist in the prefix before linking, exactly like pg_net and pgsql-http.
$(INSTALL_PREFIX)/lib/postgresql/typesafe.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_TYPESAFE_SOURCE_VERIFIED) $(CURL_BUNDLE_DEP) $(INSTALL_PREFIX)/bin/postgres
	@set -eu; \
	if [ -n "$(PG_TYPESAFE_PKG_CONFIG_PATH)" ]; then \
		export PKG_CONFIG_PATH="$(PG_TYPESAFE_PKG_CONFIG_PATH)$${PKG_CONFIG_PATH:+:$$PKG_CONFIG_PATH}"; \
	fi; \
	unset MAKELEVEL MAKEFLAGS MFLAGS; \
	$(MAKE) -C $(PG_TYPESAFE_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS); \
	$(MAKE) -C $(PG_TYPESAFE_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(STANNUM_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(STANNUM_DIR)"; \
	git init "$(STANNUM_DIR)"; \
	git -C "$(STANNUM_DIR)" remote add origin "$(STANNUM_REPO)"; \
	git -C "$(STANNUM_DIR)" fetch --depth 1 origin "$(STANNUM_COMMIT)"; \
	git -C "$(STANNUM_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(STANNUM_DIR)" rev-parse HEAD)" = "$(STANNUM_COMMIT)"; \
	test -f "$(STANNUM_DIR)/postgres/Cargo.toml"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/stannum.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(STANNUM_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
ifeq ($(RUST_EXTENSIONS_SUPPORTED),1)
	@set -eu; \
	export PATH="$$HOME/.cargo/bin:$$PATH" RUSTUP_TOOLCHAIN="$(RUST_TOOLCHAIN)"; \
	pgrx_bin="$$(sh '$(abspath scripts/ensure-cargo-pgrx.sh)' '$(STANNUM_PGRX_VERSION)' '$(abspath $(STANNUM_PGRX_ROOT))')"; \
	export PATH="$$pgrx_bin:$$PATH" PGRX_HOME="$(abspath $(STANNUM_PGRX_HOME))"; \
	unset MAKELEVEL MAKEFLAGS MFLAGS; \
	cargo pgrx init --pg$(POSTGRES_MAJOR)="$(INSTALL_PREFIX)/bin/pg_config"; \
	cd "$(STANNUM_DIR)/postgres" && cargo pgrx install --release --no-default-features --features pg$(POSTGRES_MAJOR) --pg-config "$(INSTALL_PREFIX)/bin/pg_config"
else
	$(error stannum is unsupported on musl)
endif

$(KYBER_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(KYBER_DIR)"; \
	git init "$(KYBER_DIR)"; \
	git -C "$(KYBER_DIR)" remote add origin "$(KYBER_REPO)"; \
	git -C "$(KYBER_DIR)" fetch --depth 1 origin "$(KYBER_COMMIT)"; \
	git -C "$(KYBER_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(KYBER_DIR)" rev-parse HEAD)" = "$(KYBER_COMMIT)"; \
	test -f "$(KYBER_DIR)/extension/Makefile"; \
	grep -q "^default_version = '$(KYBER_VERSION)'" "$(KYBER_DIR)/extension/kyber.control"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/kyber.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(KYBER_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(KYBER_DIR)/extension PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(KYBER_DIR)/extension PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(PG_SEXP_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PG_SEXP_DIR)"; \
	git init "$(PG_SEXP_DIR)"; \
	git -C "$(PG_SEXP_DIR)" remote add origin "$(PG_SEXP_REPO)"; \
	git -C "$(PG_SEXP_DIR)" fetch --depth 1 origin "$(PG_SEXP_COMMIT)"; \
	git -C "$(PG_SEXP_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PG_SEXP_DIR)" rev-parse HEAD)" = "$(PG_SEXP_COMMIT)"; \
	test -f "$(PG_SEXP_DIR)/Makefile"; \
	grep -q "^default_version = '$(PG_SEXP_VERSION)'" "$(PG_SEXP_DIR)/pg_sexp.control"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/pg_sexp.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PG_SEXP_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PG_SEXP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config -j$(BUILD_JOBS) && $(MAKE) -C $(PG_SEXP_DIR) PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config install

$(PGGQL_SOURCE_VERIFIED): $(POSTGRES_BUNDLE_CONFIG_STAMP)
	@set -eu; \
	rm -rf "$(PGGQL_DIR)"; \
	git init "$(PGGQL_DIR)"; \
	git -C "$(PGGQL_DIR)" remote add origin "$(PGGQL_REPO)"; \
	git -C "$(PGGQL_DIR)" fetch --depth 1 origin "$(PGGQL_COMMIT)"; \
	git -C "$(PGGQL_DIR)" checkout --detach FETCH_HEAD; \
	test "$$(git -C "$(PGGQL_DIR)" rev-parse HEAD)" = "$(PGGQL_COMMIT)"; \
	test -f "$(PGGQL_DIR)/Makefile.pgxs"; \
	grep -q "^default_version = '$(PGGQL_VERSION)'" "$(PGGQL_DIR)/pg_gql.control"; \
	touch "$@"

$(INSTALL_PREFIX)/lib/postgresql/pg_gql.$(PG_DLSUFFIX): $(POSTGRES_BUNDLE_CONFIG_STAMP) $(PGGQL_SOURCE_VERIFIED) $(INSTALL_PREFIX)/bin/postgres
	unset MAKELEVEL MAKEFLAGS MFLAGS && $(MAKE) -C $(PGGQL_DIR) -f Makefile.pgxs PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config MAKEOVERRIDES= ICU_LIBS="$(PGGQL_ICU_LIBS)" COPT="$(PGGQL_COPT)" -j$(BUILD_JOBS) && $(MAKE) -C $(PGGQL_DIR) -f Makefile.pgxs PG_CONFIG=$(INSTALL_PREFIX)/bin/pg_config MAKEOVERRIDES= ICU_LIBS="$(PGGQL_ICU_LIBS)" COPT="$(PGGQL_COPT)" install
ifeq ($(PSQL_BM25S_RELOCATE_ICU),1)
	@set -eu; \
	for name in libicui18n libicuuc libicudata; do \
		dylib="$(PSQL_BM25S_ICU_PREFIX)/lib/$$name.$(PSQL_BM25S_ICU_MAJOR).dylib"; \
		base=$$(basename "$$dylib"); \
		if ! test -f "$(INSTALL_PREFIX)/lib/postgresql/$$base"; then \
			cp "$$dylib" "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
			install_name_tool -id "@loader_path/$$base" "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
			codesign --force --sign - --timestamp=none "$(INSTALL_PREFIX)/lib/postgresql/$$base"; \
		fi; \
		install_name_tool -change "$$dylib" "@loader_path/$$base" "$(INSTALL_PREFIX)/lib/postgresql/pg_gql.$(PG_DLSUFFIX)"; \
	done; \
	codesign --force --sign - --timestamp=none "$(INSTALL_PREFIX)/lib/postgresql/pg_gql.$(PG_DLSUFFIX)"
endif

$(TIGERFS_CONFIG_STAMP): FORCE
	@set -eu; \
	if test -z "$(TIGERFS_EXPECTED_SHA256)"; then echo 'no pinned SHA-256 for TigerFS $(TIGERFS_OS)/$(TIGERFS_ARCH)' >&2; exit 1; fi; \
	stamp_dir=$$(dirname "$@"); mkdir -p "$$stamp_dir"; \
	tmp="$@.tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; \
	printf '%s\n' 'schema=1' 'recipe=tigerfs-config-stamp-v1' 'tag=$(TIGERFS_TAG)' 'os=$(TIGERFS_OS)' 'arch=$(TIGERFS_ARCH)' 'archive=$(TIGERFS_ARCHIVE)' 'base=$(TIGERFS_BASE)' 'sha256_linux_x86_64=$(TIGERFS_SHA256_Linux_x86_64)' 'sha256_linux_arm64=$(TIGERFS_SHA256_Linux_arm64)' 'sha256_darwin_arm64=$(TIGERFS_SHA256_Darwin_arm64)' 'sha256_darwin_x86_64=$(TIGERFS_SHA256_Darwin_x86_64)' 'expected_sha256=$(TIGERFS_EXPECTED_SHA256)' > "$$tmp"; \
	if cmp -s "$$tmp" "$@"; then exit 0; fi; \
	rm -f "$(INSTALL_PREFIX)/bin/tigerfs"; mv -f "$$tmp" "$@"

$(INSTALL_PREFIX)/bin/tigerfs: $(POSTGRES_BUNDLE_CONFIG_STAMP) $(TIGERFS_CONFIG_STAMP) | $(INSTALL_PREFIX)/bin/postgres
	@set -eu; \
	if test -f "$@"; then exit 0; fi; \
	tmp_dir=".tigerfs-install.$$$$"; tmp_archive="$$tmp_dir/$(TIGERFS_ARCHIVE)"; tmp_bin="$(INSTALL_PREFIX)/bin/.tigerfs.$$$$"; \
	trap 'rm -rf "$$tmp_dir" "$$tmp_bin"' EXIT HUP INT TERM; \
	rm -rf "$$tmp_dir"; mkdir -p "$$tmp_dir"; \
	curl --fail --location --show-error --proto '=https' --proto-redir '=https' --retry 3 -o "$$tmp_archive" "$(TIGERFS_BASE)/$(TIGERFS_ARCHIVE)"; \
	printf '%s  %s\n' "$(TIGERFS_EXPECTED_SHA256)" "$$tmp_archive" | $(SHA256_CMD) -c -; \
	tar xzf "$$tmp_archive" -C "$$tmp_dir" tigerfs; \
	install -m 0755 "$$tmp_dir/tigerfs" "$$tmp_bin"; mv -f "$$tmp_bin" "$@"

# Relativize only after every extension is installed: rewriting libpq's
# install name earlier leaks the new name into extensions linked afterwards
# (PGXS records the referenced dylib's install name verbatim), and those
# live one directory deeper, so @loader_path would point at the wrong place.
relativize: postgres $(EXTENSIONS)
	bash ../tools/relativize_native_install.sh $(INSTALL_PREFIX)

bundle-metadata: postgres $(EXTENSIONS) relativize
	$(MAKE) reattest

# Re-attest the payload that is already installed: regenerate build-metadata.json
# and the completion marker without touching (or rebuilding) any of the binaries.
# Use this after replacing an artifact in the prefix; run `bundle-metadata` when
# the extension set itself changed.
reattest:
	rm -f "$(BUNDLE_COMPLETION_MARKER)" "$(INSTALL_PREFIX)/share/pgembed/build-metadata.json"
	# The stamp travels inside the payload: cibuildwheel copies (not mounts)
	# the project into its build containers, so anything left outside the
	# install prefix never reaches the wheel or the host.
	mkdir -p "$(INSTALL_PREFIX)/share/pgembed"
	cp "$(POSTGRES_BUNDLE_CONFIG_STAMP)" "$(INSTALL_PREFIX)/share/pgembed/postgres-bundle-config.stamp"
	python3 ../tools/generate_bundle_metadata.py \
		--install-prefix "$(INSTALL_PREFIX)" \
		--output "$(INSTALL_PREFIX)/share/pgembed/build-metadata.json" \
		--postgres-version "$(POSTGRES_VERSION)" \
		--postgres-ref "$(POSTGRES_SRC_REF)" \
		--postgres-commit "$(POSTGRES_SOURCE_COMMIT)" \
		--configure-flags "$(POSTGRES_CONFIGURE_FLAGS)" \
		--requested "$(REQUESTED_EXTENSIONS)" \
		--built "$(FINAL_EXTENSIONS)" \
		--skipped "$(SKIPPED_EXTENSIONS)" \
		--host-os "$(HOST_OS)" \
		--arch "$(HOST_ARCH)" \
		--libc "$(LIBC_NAME)" \
		--deployment-target "$(MACOSX_DEPLOYMENT_TARGET)" \
		--rust-toolchain "$(RUST_TOOLCHAIN)" \
		--cargo-pgrx-version "$(CARGO_PGRX_VERSION)" \
		--tigerfs-version "$(TIGERFS_TAG)" \
		--tigerfs-sha256 "$(if $(filter tigerfs,$(FINAL_EXTENSIONS)),$(TIGERFS_EXPECTED_SHA256),)" \
		--source-lock "pgvector=sha256:$(PGVECTOR_SHA256):$(PGVECTOR_TAG)" \
		--source-lock "provsql=sha256:$(PROVSQL_SHA256):$(PROVSQL_TAG)" \
		--source-lock "ossp-uuid=sha256:$(OSSP_UUID_SHA256):$(OSSP_UUID_TAG)" \
		--source-lock "uuid-ossp=commit:$(POSTGRES_SOURCE_COMMIT)" \
		--source-lock "vectorchord=sha256:$(VECTORCHORD_SHA256):$(VECTORCHORD_TAG)" \
		--source-lock "psql_bm25s=commit:$(PSQL_BM25S_COMMIT)" \
		--source-lock "timescaledb=sha256:$(TIMESCALEDB_SHA256):$(TIMESCALEDB_TAG)" \
		--source-lock "pg_cron=commit:$(PG_CRON_COMMIT):$(PG_CRON_TAG)" \
		--source-lock "pg_net=commit:$(PG_NET_COMMIT):$(PG_NET_TAG)" \
		--source-lock "pgsql_http=sha256:$(PGSQL_HTTP_SHA256):$(PGSQL_HTTP_TAG)" \
		--source-lock "plsh=commit:$(PLSH_COMMIT)" \
		--source-lock "firebird_fdw=sha256:$(FIREBIRD_FDW_SHA256):$(FIREBIRD_FDW_TAG)" \
		--source-lock "libfq=sha256:$(LIBFQ_SHA256):$(LIBFQ_TAG)" \
		--source-lock "libtommath=sha256:$(LIBTOMMATH_SHA256):$(LIBTOMMATH_TAG)" \
		--source-lock "firebird-client=sha256:$(FIREBIRD_CLIENT_SHA256):$(FIREBIRD_CLIENT_VERSION)" \
		--source-lock "pgmq=sha256:$(PGMQ_SHA256):$(PGMQ_TAG)" \
		--source-lock "pg_partman=sha256:$(PG_PARTMAN_SHA256):$(PG_PARTMAN_TAG)" \
		--source-lock "pgtap=sha256:$(PGTAP_SHA256):$(PGTAP_TAG)" \
		--source-lock "gnomon=commit:$(GNOMON_COMMIT)" \
		--source-lock "gnomon_c=commit:$(GNOMON_COMMIT)" \
		--source-lock "pg_jsonschema=commit:$(PG_JSONSCHEMA_COMMIT)" \
		--source-lock "pg_typesafe=commit:$(PG_TYPESAFE_COMMIT)" \
		--source-lock "stannum=commit:$(STANNUM_COMMIT)" \
		--source-lock "kyber=commit:$(KYBER_COMMIT)" \
		--source-lock "pggql=commit:$(PGGQL_COMMIT)" \
		--source-lock "pg_sexp=commit:$(PG_SEXP_COMMIT)" \
		--expected-version "pg_typesafe=$(PG_TYPESAFE_VERSION)" \
		--expected-version "stannum=$(STANNUM_VERSION)" \
		--expected-version "kyber=$(KYBER_VERSION)" \
		--expected-version "pggql=$(PGGQL_VERSION)" \
		--expected-version "pg_sexp=$(PG_SEXP_VERSION)" \
		--expected-version "gnomon=$(GNOMON_VERSION)" \
		--expected-version "gnomon_c=$(GNOMON_VERSION)" \
		--source-lock "tigerfs=sha256:$(TIGERFS_EXPECTED_SHA256):$(TIGERFS_TAG)"
	@mkdir -p "$$(dirname "$(BUNDLE_COMPLETION_MARKER)")"; tmp="$(BUNDLE_COMPLETION_MARKER).tmp.$$$$"; trap 'rm -f "$$tmp"' EXIT HUP INT TERM; printf '%s\n' 'schema=1' 'postgres=$(POSTGRES_VERSION)' 'metadata=build-metadata.json' > "$$tmp"; mv -f "$$tmp" "$(BUNDLE_COMPLETION_MARKER)"

.PHONY: clean clean-all
clean:
	rm -rf $(INSTALL_PREFIX) $(NATIVE_BUILD_DIRS)
	rm -f tigerfs tigerfs_*.tar.gz tigerfs_*.tar.gz.sha256 $(TIGERFS_CONFIG_STAMP) $(POSTGRES_BUNDLE_CONFIG_STAMP) Firebird-*.pkg

clean-all: clean
	rm -f *.tar.gz *.pkg
