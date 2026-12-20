import pytest
import pgembed
import subprocess
import tempfile
from typing import Optional, Union
import multiprocessing as mp
import shutil
from pathlib import Path
import pgembed.utils
import socket
from pgembed.utils import find_suitable_port, process_is_running
import psutil
import platform
import sqlalchemy as sa
import datetime
from sqlalchemy_utils import database_exists, create_database
import logging
import os
import time

from pgembed._bundle_metadata import require_bundle_metadata

pytestmark = pytest.mark.integration


def _check_sqlalchemy_works(srv : pgembed.PostgresServer):
    database_name = 'testdb'
    uri = srv.get_uri(database_name)

    if not database_exists(uri):
        # template1 intermittently races the preloaded timescaledb background
        # workers (ObjectInUse); template0 never takes incidental connections.
        create_database(uri, template='template0')

    engine = sa.create_engine(uri)
    conn = engine.connect()

    table_name = 'table_foo'
    with conn.begin():
        # if table exists already, drop it
        if engine.dialect.has_table(conn, table_name):
            conn.execute(sa.text(f"drop table {table_name};"))
        conn.execute(sa.text(f"create table {table_name} (id int);"))
        conn.execute(sa.text(f"insert into {table_name} values (1);"))
        cur = conn.execute(sa.text(f"select * from {table_name};"))
        result = cur.fetchone()
        assert result
        assert result[0] == 1

def _check_postmaster_info(pgdata : Path, postmaster_info : pgembed.utils.PostmasterInfo):
    assert postmaster_info is not None
    assert postmaster_info.pgdata is not None
    assert postmaster_info.pgdata == pgdata

    assert postmaster_info.is_running()

    if postmaster_info.socket_dir is not None:
        assert postmaster_info.socket_dir.exists()
        assert postmaster_info.socket_path is not None
        assert postmaster_info.socket_path.exists()
        assert postmaster_info.socket_path.is_socket()


def _check_no_default_age_preload(pg : pgembed.PostgresServer) -> None:
    conf = pg.pgdata / 'postgresql.conf'
    assert "shared_preload_libraries = 'age'" not in conf.read_text()

    ret = pg.psql("show shared_preload_libraries;")
    # parse second row (first two are headers)
    assert ret.splitlines()[2].strip() == ''


def _require_extension(name: str) -> None:
    if not pgembed.has_extension(name):
        pytest.skip(f"{name} is not installed in this build")


VECTORCHORD_VARIANTS = (
    ("vectorchord", "vchord"),
)


def _assert_vectorchord_artifacts_packaged(extension_key: str, sql_name: str) -> None:
    """Check documented/built/packaged artifacts before creatable smoke tests."""
    library_path = pgembed.get_extension_path(extension_key)
    if library_path is None:
        pytest.skip(f"{extension_key} is not installed in this build")

    assert library_path.exists(), f"{extension_key} library is not packaged: {library_path}"
    assert library_path.name.startswith(f"{sql_name}."), (
        f"{extension_key} library should use SQL/library stem {sql_name}: {library_path}"
    )

    control_path = pgembed.EXTENSION_SHARE_PATH / f"{sql_name}.control"
    assert control_path.exists(), (
        f"{extension_key} is detected as built, but control file is not packaged: {control_path}"
    )

    default_version = pgembed._read_extension_default_version(sql_name)
    assert default_version, f"{extension_key} control file has no default_version"
    install_sql_path = pgembed.EXTENSION_SHARE_PATH / f"{sql_name}--{default_version}.sql"
    assert pgembed.get_extension_install_sql_path(extension_key) == install_sql_path
    assert install_sql_path.exists(), (
        f"{extension_key} is detected as built, but default-version install SQL script "
        f"is not packaged for creatable extension {sql_name}: {install_sql_path}"
    )
    assert pgembed.has_extension(extension_key), (
        f"{extension_key} has library/control/SQL artifacts, but pgembed discovery "
        "does not report it as creatable"
    )


@pytest.mark.parametrize("extension_key,sql_name", VECTORCHORD_VARIANTS)
def test_vectorchord_variant_discovery_and_create_names(extension_key: str, sql_name: str):
    assert pgembed.get_extension_create_name(extension_key) == sql_name
    if pgembed.has_extension(extension_key):
        path = pgembed.get_extension_path(extension_key)
        assert path is not None
        assert path.name.startswith(f"{sql_name}.")


@pytest.mark.parametrize("extension_key,sql_name", VECTORCHORD_VARIANTS)
def test_vectorchord_variant_artifacts_packaged_for_creatable_extensions(
    extension_key: str, sql_name: str
):
    _assert_vectorchord_artifacts_packaged(extension_key, sql_name)


@pytest.mark.parametrize(
    "extension_name,expected_sql",
    (
        ("vchord", "CREATE EXTENSION IF NOT EXISTS vchord;"),
        ("vectorchord", "CREATE EXTENSION IF NOT EXISTS vchord;"),
    ),
)
def test_vectorchord_create_extension_names(monkeypatch, extension_name: str, expected_sql: str):
    monkeypatch.setitem(pgembed.AVAILABLE_EXTENSIONS, "vectorchord", True)
    pg = pgembed.PostgresServer.__new__(pgembed.PostgresServer)
    commands = []

    def fake_psql(command: str) -> str:
        commands.append(command)
        return "CREATE EXTENSION\n"

    monkeypatch.setattr(pg, "psql", fake_psql)
    # vchord is preload-gated; this unit test only asserts the SQL spelling.
    monkeypatch.setattr(pg, "running_preload_libraries", lambda: frozenset({"vchord"}))
    assert pg.create_extension(extension_name).strip() == "CREATE EXTENSION"
    assert commands == [expected_sql]


def test_provsql_create_extension_quotes_its_dependency(monkeypatch):
    monkeypatch.setitem(pgembed.AVAILABLE_EXTENSIONS, "provsql", True)
    monkeypatch.setitem(pgembed.AVAILABLE_EXTENSIONS, "uuid-ossp", True)
    pg = pgembed.PostgresServer.__new__(pgembed.PostgresServer)
    commands = []

    def fake_psql(command: str) -> str:
        commands.append(command)
        return "CREATE EXTENSION\n"

    monkeypatch.setattr(pg, "psql", fake_psql)
    # provsql is preload-gated; this unit test only asserts dependency quoting.
    monkeypatch.setattr(pg, "running_preload_libraries", lambda: frozenset({"provsql"}))
    assert pg.create_extension("provsql").strip() == "CREATE EXTENSION"
    assert commands == [
        'CREATE EXTENSION IF NOT EXISTS "uuid-ossp";',
        "CREATE EXTENSION IF NOT EXISTS provsql;",
    ]


@pytest.fixture
def tmp_postgres_vchord():
    _require_extension("vectorchord")
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode='delete',
        shared_preload_libraries='vchord',
    ) as pg:
        yield pg


@pytest.fixture
def tmp_postgres_timescaledb():
    _require_extension("timescaledb")
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode='delete',
        shared_preload_libraries='timescaledb',
    ) as pg:
        yield pg


def _check_server(
    pg: pgembed.PostgresServer,
    expected_preload_libraries: Optional[tuple[str, ...]] = None,
) -> int:
    assert pg.pgdata.exists()
    postmaster_info = pgembed.utils.PostmasterInfo.read_from_pgdata(pg.pgdata)
    assert postmaster_info is not None
    assert postmaster_info.pid is not None
    _check_postmaster_info(pg.pgdata, postmaster_info)

    ret = pg.psql("show data_directory;")
    # parse second row (first two are headers)
    ret_path = Path(ret.splitlines()[2].strip())
    assert pg.pgdata == ret_path
    if expected_preload_libraries is None:
        _check_no_default_age_preload(pg)
    else:
        configured = pg.psql("show shared_preload_libraries;").splitlines()[2].strip()
        actual = tuple(item.strip() for item in configured.split(",") if item.strip())
        assert actual == expected_preload_libraries
    _check_sqlalchemy_works(pg)
    return postmaster_info.pid

def _kill_server(pid : Union[int,psutil.Process,None]) -> None:
    if pid is None:
        return
    elif isinstance(pid, psutil.Process):
        proc = pid
    else:
        try:
            proc = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return

    if proc.is_running():
        proc.terminate() # attempt cleaner shutdown
        try:
            proc.wait(3) # wait at most a few seconds
        except psutil.TimeoutExpired:
            pass

        if proc.is_running():
            proc.kill()

def test_get_port():
    address = '127.0.0.1'
    port = find_suitable_port(address)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    try:
        sock.bind((address, port))
    except OSError as err:
        if 'Address already in use' in str(err):
            raise RuntimeError(f"Port {port} is already in use.")
        raise err
    finally:
        sock.close()

def test_get_server():
    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        try:
            # check case when initializing the pgdata dir
            with pgembed.get_server(tmpdir) as pg:
                pid = _check_server(pg)

            assert not process_is_running(pid)
            assert pg.pgdata.exists()

            # check case when pgdata dir is already initialized
            with pgembed.get_server(tmpdir) as pg:
                pid = _check_server(pg)

            assert not process_is_running(pid)
            assert pg.pgdata.exists()
        finally:
            _kill_server(pid)

def test_reentrant():
    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        try:
            with pgembed.get_server(tmpdir) as pg:
                pid = _check_server(pg)
                with pgembed.get_server(tmpdir) as pg2:
                    assert pg2 is pg
                    _check_server(pg)

                _check_server(pg)

            assert not process_is_running(pid)
            assert pg.pgdata.exists()
        finally:
            _kill_server(pid)

def _start_server_in_separate_process(pgdata, queue_in : Optional[mp.Queue], queue_out : mp.Queue, cleanup_mode : Optional[str]):
    with pgembed.get_server(pgdata, cleanup_mode=cleanup_mode) as pg:
        pid = _check_server(pg)
        queue_out.put(pid)

        if queue_in is not None:
            _ = queue_in.get() # wait for signal
            return

def test_unix_domain_socket():
    if platform.system() == 'Windows':
        pytest.skip("This test is for unix domain sockets, which are not available on Windows.")

    long_prefix = '_'.join(['long'] + ['1234567890']*12)
    assert len(long_prefix) > 120
    prefixes = ['short', long_prefix]

    for prefix in prefixes:
        with tempfile.TemporaryDirectory(dir='/tmp/', prefix=prefix) as tmpdir:
            pid = None
            try:
                with pgembed.get_server(tmpdir) as pg:
                    pid = _check_server(pg)
                    uri = pg.get_uri()

                assert not process_is_running(pid)
                assert pg.pgdata.exists()
                if len(prefix) > 120:
                    assert str(tmpdir) not in uri
                else:
                    assert str(tmpdir) in uri
            finally:
                _kill_server(pid)

def test_pg_ctl():
    if platform.system() != 'Windows' and os.geteuid() == 0:
        # on Linux root, this test would fail.
        # we'd need to create a user etc to run the command, which is not worth it
        # pgembed does this internally, but not worth it for this test
        pytest.skip("This test is not run as root on Linux.")

    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        try:
            with pgembed.get_server(tmpdir) as pg:
                output = pgembed.pg_ctl(['status'], str(pg.pgdata))
                assert 'server is running' in output.splitlines()[0]

        finally:
            _kill_server(pid)

def test_stale_postmaster():
    """  To simulate a stale postmaster.pid file, we create a postmaster.pid file by starting a server,
        back the file up, then restore the backup to the original location after killing the server.
        ( our method to kill the server is graceful to avoid running out of shmem, but this seems to also
            remove the postmaster.pid file, so we need to go to these lengths to simulate a stale postmaster.pid file )
    """
    if platform.system() != 'Windows' and os.geteuid() == 0:
        # on Linux as root, this test fails bc of permissions for the postmaster.pid file
        # we simply skip it in this case, as in practice, the permissions issue would not occur
        pytest.skip("This test is not run as root on Linux.")

    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        pid2 = None

        try:
            with pgembed.get_server(tmpdir, cleanup_mode='stop') as pg:
                pid = _check_server(pg)
                pgdata = pg.pgdata
                postmaster_pid = pgdata / 'postmaster.pid'

                ## make a backup of the postmaster.pid file
                shutil.copy2(str(postmaster_pid), str(postmaster_pid) + '.bak')

            # restore the backup to gurantee a stale postmaster.pid file
            shutil.copy2(str(postmaster_pid) + '.bak', str(postmaster_pid))
            with pgembed.get_server(tmpdir) as pg:
                pid2 = _check_server(pg)
        finally:
            _kill_server(pid)
            _kill_server(pid2)


def test_cleanup_delete():
    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        try:
            with pgembed.get_server(tmpdir, cleanup_mode='delete') as pg:
                pid = _check_server(pg)

            assert not process_is_running(pid)
            assert not pg.pgdata.exists()
        finally:
            _kill_server(pid)

def test_cleanup_none():
    with tempfile.TemporaryDirectory() as tmpdir:
        pid = None
        try:
            with pgembed.get_server(tmpdir, cleanup_mode=None) as pg:
                pid = _check_server(pg)

            assert process_is_running(pid)
            assert pg.pgdata.exists()
        finally:
            _kill_server(pid)

@pytest.fixture
def tmp_postgres():
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(tmp_pg_data, cleanup_mode='delete') as pg:
        yield pg


def test_pgvector(tmp_postgres):
    _require_extension("pgvector")
    ret = tmp_postgres.psql("CREATE EXTENSION vector;")
    assert ret.strip() == "CREATE EXTENSION"


@pytest.fixture
def tmp_postgres_provsql():
    _require_extension("provsql")
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode='delete',
        shared_preload_libraries='provsql',
    ) as pg:
        yield pg


def test_provsql(tmp_postgres_provsql):
    _require_extension("provsql")
    pg = tmp_postgres_provsql
    assert pgembed.get_extension_create_name("provsql") == "provsql"
    assert pgembed.has_extension("uuid-ossp")
    # create_extension walks EXTENSION_PRECEDENCE, so provsql's control-file
    # requirement (requires = 'uuid-ossp') is installed first.
    assert pg.create_extension("provsql").strip() == "CREATE EXTENSION"
    assert "uuid-ossp" in pg.psql("SELECT extname FROM pg_extension;")
    output = pg.psql(
        """
        SET search_path TO public, provsql;
        CREATE TABLE sightings(person text, witness text, count int NOT NULL);
        SELECT add_provenance('sightings');
        INSERT INTO sightings(person, witness, count)
        VALUES ('Alice', 'w1', 1), ('Alice', 'w2', 1), ('Bob', 'w3', 1);
        SELECT create_provenance_mapping('witness_mapping', 'sightings', 'witness');
        SELECT create_provenance_mapping('count_mapping', 'sightings', 'count');
        CREATE TABLE suspects AS SELECT DISTINCT person FROM sightings;
        SELECT person,
               sr_formula(provenance(), 'witness_mapping') AS formula,
               sr_counting(provenance(), 'count_mapping') AS count
        FROM suspects ORDER BY person;
        """
    )
    assert "w1 ⊕ w2" in output
    assert "w3" in output


def test_psql_bm25s(tmp_postgres):
    _require_extension("psql_bm25s")
    assert tmp_postgres.psql("CREATE EXTENSION psql_bm25s;").strip() == "CREATE EXTENSION"
    assert 't' in tmp_postgres.psql(
        "SELECT EXISTS (SELECT 1 FROM pg_am WHERE amname = 'psql_bm25s');"
    )
    assert 't' in tmp_postgres.psql(
        "SELECT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'psql_bm25s_result_hit');"
    )
    bm25_output = tmp_postgres.psql(
        """
        DROP TABLE IF EXISTS bm25_smoke;
        CREATE TABLE bm25_smoke (id integer, body text);
        INSERT INTO bm25_smoke VALUES
          (1, 'hello vector search'),
          (2, 'postgres bm25 search'),
          (3, 'graph query age');
        CREATE INDEX bm25_smoke_idx ON bm25_smoke USING psql_bm25s (body);
        SELECT doc_id, score FROM psql_bm25s_query('bm25_smoke_idx', 'search', 2);
        """
    )
    assert 'CREATE INDEX' in bm25_output
    assert 'doc_id' in bm25_output
    assert '(2 rows)' in bm25_output


def test_firebird_fdw(tmp_postgres):
    _require_extension("firebird_fdw")
    assert tmp_postgres.psql("LOAD 'firebird_fdw';").strip() == "LOAD"
    assert tmp_postgres.psql("CREATE EXTENSION firebird_fdw;").strip() == "CREATE EXTENSION"
    assert "firebird_fdw" in tmp_postgres.psql(
        "SELECT fdwname FROM pg_foreign_data_wrapper WHERE fdwname = 'firebird_fdw';"
    )
    version = tmp_postgres.psql("SELECT firebird_fdw_version();").strip()
    assert "10402" in version


def test_pgmq(tmp_postgres):
    _require_extension("pgmq")
    assert tmp_postgres.create_extension("pgmq").strip() == "CREATE EXTENSION"
    tmp_postgres.psql("SELECT pgmq.create('demo');")
    assert "demo" in tmp_postgres.psql("SELECT queue_name FROM pgmq.list_queues();")
    send_output = tmp_postgres.psql("SELECT pgmq.send('demo', jsonb_build_object('hello', 'world'));")
    assert "(1 row)" in send_output
    read_output = tmp_postgres.psql("SELECT message FROM pgmq.read('demo', 30, 1);")
    assert "hello" in read_output
    assert "world" in read_output


def test_pg_partman_partitioned_pgmq(tmp_postgres):
    _require_extension("pg_partman")
    _require_extension("pgmq")
    assert tmp_postgres.create_extension("pg_partman").strip() == "CREATE EXTENSION"
    assert tmp_postgres.create_extension("pgmq").strip() == "CREATE EXTENSION"
    tmp_postgres.psql("SELECT pgmq.create_partitioned('part_jobs');")
    assert "part_jobs" in tmp_postgres.psql("SELECT queue_name FROM pgmq.list_queues();")
    send_output = tmp_postgres.psql(
        "SELECT pgmq.send('part_jobs', jsonb_build_object('hello', 'partitioned'));"
    )
    assert "(1 row)" in send_output


def test_pgtap(tmp_postgres):
    _require_extension("pgtap")
    assert tmp_postgres.create_extension("pgtap").strip() == "CREATE EXTENSION"
    version = tmp_postgres.psql("SELECT pgtap_version();")
    assert "1.3" in version


def test_pg_jsonschema(tmp_postgres):
    _require_extension("pg_jsonschema")
    assert tmp_postgres.create_extension("pg_jsonschema").strip() == "CREATE EXTENSION"
    valid = tmp_postgres.psql(
        """SELECT json_matches_schema('{"type": "object"}'::json, '{}'::json);"""
    )
    assert "t" in valid
    invalid = tmp_postgres.psql(
        """SELECT json_matches_schema('{"type": "object"}'::json, '[]'::json);"""
    )
    assert "f" in invalid


def test_pg_sexp(tmp_postgres):
    _require_extension("pg_sexp")
    assert tmp_postgres.create_extension("pg_sexp").strip() == "CREATE EXTENSION"
    assert tmp_postgres._psql_scalar("SELECT car('(a b c)'::sexp)::text") == "a"
    assert tmp_postgres._psql_scalar("SELECT cdr('(a b c)'::sexp)::text") == "(b c)"
    assert tmp_postgres._psql_scalar("SELECT sexp_length('(a b c)'::sexp)") == "3"
    assert tmp_postgres._psql_scalar(
        "SELECT '(user (name \"alice\") (age 30))'::sexp @>> '(name \"alice\")'"
    ) == "t"
    assert tmp_postgres._psql_scalar("SELECT '(define x 10)'::sexp @~ '(define _ _)'") == "t"
    assert tmp_postgres._psql_scalar("SELECT sexp_typeof(('1.0'::sexp)::text::sexp)") == "float"
    assert tmp_postgres._psql_scalar(
        "SELECT sexp_hash(cdr('(a b c d e f g)'::sexp)) = sexp_hash('(b c d e f g)'::sexp)"
    ) == "t"
    with pytest.raises(subprocess.CalledProcessError):
        tmp_postgres._psql_scalar("SELECT '99999999999999999999'::sexp")
    tmp_postgres.psql(
        """
CREATE TABLE sexp_docs (id serial PRIMARY KEY, expr sexp);
INSERT INTO sexp_docs (expr)
SELECT format('(item (id %s) (kind %s))', g, CASE WHEN g % 10 = 0 THEN 'rare' ELSE 'common' END)::sexp
FROM generate_series(1, 2000) g;
CREATE INDEX sexp_docs_gin ON sexp_docs USING gin (expr sexp_gin_ops);
ANALYZE sexp_docs;
"""
    )
    rare = "SELECT count(*) FROM sexp_docs WHERE expr @>> '(kind rare)'"
    assert tmp_postgres._psql_scalar(rare) == "200"
    plan = tmp_postgres.psql(f"SET enable_seqscan = off; EXPLAIN (COSTS OFF) {rare};")
    assert "sexp_docs_gin" in plan


def test_pg_typesafe_mock_classification(tmp_postgres):
    _require_extension("pg_typesafe")
    assert tmp_postgres.create_extension("pg_typesafe").strip() == "CREATE EXTENSION"
    # Mock mode exercises the full SQL/JSON plumbing without network access
    # or an API key (typesafe.mock_response short-circuits the HTTP call).
    mock = tmp_postgres.psql(
        """
SET typesafe.mock_response = $${
  "model": "jev-latest",
  "answers": {
    "label": {"type": "choice", "choice": "technical", "confidence": 0.82,
              "probabilities": {"billing": 0.08, "technical": 0.85, "sales": 0.07}}
  },
  "usage": {"input_tokens": 312, "output_tokens": 48}
}$$;
SELECT choice FROM typesafe_classify(
    'Help! My payouts have been failing for 3 days.',
    'Which team should handle this?',
    '{"billing": "Payments, invoicing, refunds",
      "technical": "Bugs, outages, integrations",
      "sales": "Pricing, upgrades, new accounts"}'::jsonb);
"""
    )
    assert "technical" in mock
    noul = tmp_postgres.psql(
        """
SET typesafe.mock_response = $${
  "model": "jev-latest",
  "answers": {"flag": {"type": "noul", "noul": 0.92}},
  "usage": {"input_tokens": 312, "output_tokens": 48}
}$$;
SELECT typesafe_noul(
    'Help! My payouts have been failing for 3 days.',
    'Does this convey urgency?',
    'Explicitly time-sensitive',
    'No urgency expressed');
"""
    )
    assert "0.92" in noul
    reset = tmp_postgres.psql("RESET typesafe.mock_response;")
    assert "RESET" in reset
    catalog = tmp_postgres.psql(
        "SELECT extversion FROM pg_extension WHERE extname = 'typesafe';"
    ).strip()
    comment = tmp_postgres.psql(
        "SELECT comment FROM pg_available_extensions WHERE name = 'typesafe';"
    )
    if "0.1.0" in catalog:
        assert "0.2.0" in tmp_postgres.psql("SELECT jev_version();")
        assert "native Jev" in comment
    else:
        assert "0.0.1" in catalog


def test_stannum(tmp_postgres):
    _require_extension("stannum")
    assert tmp_postgres.create_extension("stannum").strip() == "CREATE EXTENSION"
    tmp_postgres.psql(
        """
CREATE TABLE stannum_documents (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, body text);
INSERT INTO stannum_documents (body) VALUES
  ('PostgreSQL supports full text search'),
  ('A search engine with exact phrase matching');
CREATE INDEX stannum_documents_search ON stannum_documents USING stannum (body);
ANALYZE stannum_documents;
"""
    )
    matches = _psql_tuples(
        tmp_postgres,
        "SELECT id FROM stannum_documents WHERE body ==> 'search' ORDER BY id;",
    )
    assert [row[0] for row in matches] == [1, 2]
    phrase = _psql_tuples(
        tmp_postgres,
        "SELECT count(*) FROM stannum_documents WHERE body ==> '\"phrase matching\"';",
    )
    assert phrase == [(1,)]
    highlighted = _psql_tuples(
        tmp_postgres,
        """
SELECT stannum.highlight(body, '<mark>', '</mark>', query => 'search')
FROM stannum_documents WHERE id = 1;
""",
    )
    assert len(highlighted) == 1 and "<mark>search</mark>" in highlighted[0][0]
    segments = tmp_postgres.psql(
        "SELECT * FROM stannum.segment_info('stannum_documents_search');"
    )
    assert "ordinal" in segments  # header of segment_info output
    assert "(1 row)" in segments


@pytest.fixture
def tmp_postgres_kyber():
    _require_extension("kyber")
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode="delete",
        shared_preload_libraries="kyber",
        settings={"wal_level": "logical"},
    ) as pg:
        yield pg


def test_kyber_live_query_initial_result_and_edit(tmp_postgres_kyber):
    """The SQL protocol returns an initial state, then row edits after a commit."""
    pg = tmp_postgres_kyber
    assert pg._psql_scalar("SHOW wal_level") == "logical"
    assert pg.create_extension("kyber").strip() == "CREATE EXTENSION"
    assert pg._psql_scalar("SELECT kyber.version()") == "0.1.1"
    pg.psql(
        """
CREATE TABLE kyber_docs (id integer PRIMARY KEY, body text);
INSERT INTO kyber_docs VALUES (1, 'first');
"""
    )
    sub_line = pg._psql_scalar(
        "SELECT id::text || ',' || epoch::text || ',' || lease::text "
        "FROM kyber.subscribe(42, 'SELECT id, body FROM kyber_docs ORDER BY id')"
    )
    sub_id, epoch, _lease = sub_line.split(",")
    initial = pg._psql_scalar(
        "SELECT seq::text || chr(10) || sub::text || chr(10) || body "
        f"FROM kyber.next(42, 0, 5000, {epoch}) LIMIT 1"
    )
    assert '"rows":[["1","first"]]' in initial
    seq = initial.splitlines()[0]

    pg.psql("INSERT INTO kyber_docs VALUES (2, 'second');")
    update = pg._psql_scalar(
        "SELECT seq::text || chr(10) || sub::text || chr(10) || body "
        f"FROM kyber.next(42, {seq}, 5000, {epoch}) LIMIT 1"
    )
    assert '"edits":[["a",1,["2","second"]]]' in update
    pg.psql(f"SELECT kyber.unsubscribe({sub_id});")


def _kyber_next(pg, channel, seq, epoch):
    line = pg._psql_scalar(
        "SELECT seq::text || chr(10) || body "
        f"FROM kyber.next({channel}, {seq}, 5000, {epoch}) ORDER BY seq DESC LIMIT 1"
    )
    next_seq, _, body = line.partition("\n")
    return int(next_seq), body


def _kyber_subscribe(pg, channel, query):
    escaped = query.replace("'", "''")
    sub_id, epoch = pg._psql_scalar(
        "SELECT id::text || ',' || epoch::text "
        f"FROM kyber.subscribe({channel}, '{escaped}')"
    ).split(",")
    seq, body = _kyber_next(pg, channel, 0, epoch)
    return sub_id, epoch, seq, body


def test_pggql_graph_writes_are_live_with_kyber(tmp_postgres_kyber):
    """pggql graph writes at wal_level=logical reach Kyber and logical decoding."""
    _require_extension("pggql")
    pg = tmp_postgres_kyber
    assert pg._psql_scalar("SHOW wal_level") == "logical"
    assert pg.create_extension("pggql").strip() == "CREATE EXTENSION"
    assert pg.create_extension("kyber").strip() == "CREATE EXTENSION"
    pg.psql(
        """
SELECT gql.execute_ddl('CREATE PROPERTY GRAPH social ANY');
SELECT 'slot' FROM pg_create_logical_replication_slot('pggql_kyber', 'test_decoding');
"""
    )
    people = (
        "SELECT * FROM gql.query('social', 'MATCH (p:Person) RETURN "
        "CAST(p.name AS STRING) AS n, CAST(p.city AS STRING) AS c ORDER BY n') "
        "AS t(n text, c text)"
    )
    knows = (
        "SELECT * FROM gql.query('social', 'MATCH (a)-[:KNOWS]->(b) RETURN "
        "CAST(a.name AS STRING) AS a, CAST(b.name AS STRING) AS b') AS t(a text, b text)"
    )
    people_id, people_epoch, people_seq, body = _kyber_subscribe(pg, 61, people)
    assert '"rows":[]' in body
    knows_id, knows_epoch, knows_seq, body = _kyber_subscribe(pg, 62, knows)
    assert '"rows":[]' in body

    pg.psql(
        "SELECT * FROM gql.execute('social', $$INSERT (a:Person {name: 'Alice'})"
        "-[:KNOWS]->(b:Person {name: 'Bob'}) "
        "RETURN CAST(a.name AS STRING) AS x$$) AS t(x text);"
    )
    people_seq, body = _kyber_next(pg, 61, people_seq, people_epoch)
    assert '["a",0,["Alice",null]],["a",1,["Bob",null]]' in body
    knows_seq, body = _kyber_next(pg, 62, knows_seq, knows_epoch)
    assert '["a",0,["Alice","Bob"]]' in body

    pg.psql(
        "SELECT * FROM gql.execute('social', $$MATCH (p:Person) WHERE p.name = 'Bob' "
        "SET p.city = 'Osaka' RETURN CAST(p.name AS STRING) AS x$$) AS t(x text);"
    )
    people_seq, body = _kyber_next(pg, 61, people_seq, people_epoch)
    assert '["r",1],["a",1,["Bob","Osaka"]]' in body

    # A property past the TOAST threshold must decode, not crash the decoder.
    pg.psql(
        "SELECT * FROM gql.execute('social', $$MATCH (p:Person) WHERE p.name = 'Bob' "
        "SET p.bio = $bio RETURN CAST(p.name AS STRING) AS x$$, jsonb_build_object('bio', "
        "(SELECT string_agg(md5(i::text), '') FROM generate_series(1, 2000) AS i))) "
        "AS t(x text);"
    )
    pg.psql(
        "BEGIN; SELECT * FROM gql.execute('social', $$INSERT (g:Person {name: 'Ghost'}) "
        "RETURN CAST(g.name AS STRING) AS x$$) AS t(x text); ROLLBACK;"
    )
    pg.psql(
        "SELECT * FROM gql.execute('social', $$MATCH (p:Person) WHERE p.name = 'Alice' "
        "DETACH DELETE p RETURN CAST(p.name AS STRING) AS x$$) AS t(x text);"
    )
    people_seq, body = _kyber_next(pg, 61, people_seq, people_epoch)
    assert '["r",0]' in body
    assert "Ghost" not in body
    knows_seq, body = _kyber_next(pg, 62, knows_seq, knows_epoch)
    assert '["r",0]' in body

    changes = pg.psql(
        "SELECT data FROM pg_logical_slot_get_changes('pggql_kyber', NULL, NULL) "
        "WHERE data ~ '^table social\\.(nodes|edges)';"
    )
    assert "table social.nodes: INSERT: id[gql.graphid]:'1' properties[jsonb]:'{\"name\": \"Alice\"}'" in changes
    assert "table social.edges: INSERT:" in changes
    assert "UPDATE: id[gql.graphid]:'2' properties[jsonb]:'{\"bio\": \"c4ca4238" in changes
    assert "table social.nodes: DELETE: id[gql.graphid]:'1'" in changes
    assert "Ghost" not in changes
    assert pg._psql_scalar(
        "SELECT md5(value #>> '{}') FROM gql.query('social', "
        "'MATCH (p:Person) WHERE p.name = ''Bob'' RETURN p.bio') AS t(value jsonb)"
    ) == pg._psql_scalar(
        "SELECT md5(string_agg(md5(i::text), '')) FROM generate_series(1, 2000) AS i"
    )
    pg.psql(
        f"SELECT kyber.unsubscribe({people_id}); SELECT kyber.unsubscribe({knows_id}); "
        "SELECT pg_drop_replication_slot('pggql_kyber');"
    )


def test_pggql_graph_survives_crash_recovery_with_kyber(tmp_postgres_kyber):
    """Logically logged graph rows replay after a crash and stay live afterwards."""
    _require_extension("pggql")
    pg = tmp_postgres_kyber
    assert pg.create_extension("pggql").strip() == "CREATE EXTENSION"
    assert pg.create_extension("kyber").strip() == "CREATE EXTENSION"
    bio = "(SELECT string_agg(md5(i::text), '') FROM generate_series(1, 2000) AS i)"
    pg.psql(
        f"""
SELECT gql.execute_ddl('CREATE PROPERTY GRAPH social ANY');
SELECT 'slot' FROM pg_create_logical_replication_slot('pggql_crash', 'test_decoding');
SELECT * FROM gql.execute('social', $$INSERT (a:Person {{name: 'Alice', bio: $bio}})
  -[:KNOWS]->(b:Person {{name: 'Bob'}}) RETURN CAST(a.name AS STRING) AS x$$,
  jsonb_build_object('bio', {bio})) AS t(x text);
"""
    )
    subprocess.run(
        [str(Path(pgembed.POSTGRES_BIN_PATH) / "pg_ctl"), "-D", str(pg.pgdata),
         "-m", "immediate", "-w", "stop"],
        check=True,
        capture_output=True,
    )
    pg.ensure_postgres_running()

    assert pg._psql_scalar(
        "SELECT md5(value #>> '{}') FROM gql.query('social', "
        "'MATCH (p:Person) WHERE p.name = ''Alice'' RETURN p.bio') AS t(value jsonb)"
    ) == pg._psql_scalar(f"SELECT md5({bio})")
    assert pg._psql_scalar(
        "SELECT count(*) FROM gql.query('social', 'MATCH (a)-[:KNOWS]->(b) "
        "RETURN CAST(b.name AS STRING) AS b') AS t(b text)"
    ) == "1"

    people = (
        "SELECT * FROM gql.query('social', 'MATCH (p:Person) RETURN "
        "CAST(p.name AS STRING) AS n, CAST(p.city AS STRING) AS c ORDER BY n') "
        "AS t(n text, c text)"
    )
    sub_id, epoch, seq, body = _kyber_subscribe(pg, 71, people)
    assert '"rows":[["Alice",null],["Bob",null]]' in body
    pg.psql(
        "SELECT * FROM gql.execute('social', $$MATCH (p:Person) WHERE p.name = 'Alice' "
        "SET p.city = 'Kyoto' RETURN CAST(p.name AS STRING) AS x$$) AS t(x text);"
    )
    seq, body = _kyber_next(pg, 71, seq, epoch)
    assert '["r",0],["a",0,["Alice","Kyoto"]]' in body

    changes = pg.psql(
        "SELECT data FROM pg_logical_slot_get_changes('pggql_crash', NULL, NULL) "
        "WHERE data ~ '^table social\\.(nodes|edges)';"
    )
    assert changes.count("table social.nodes: INSERT:") == 2
    assert "table social.edges: INSERT:" in changes
    assert "table social.nodes: UPDATE:" in changes and "Kyoto" in changes
    pg.psql(
        f"SELECT kyber.unsubscribe({sub_id}); "
        "SELECT pg_drop_replication_slot('pggql_crash');"
    )


def test_gnomon_core_works_without_preload(tmp_postgres):
    _require_extension("gnomon")
    assert tmp_postgres.create_extension("gnomon").strip() == "CREATE EXTENSION"
    assert (
        tmp_postgres._psql_scalar(
            "SELECT extversion FROM pg_extension WHERE extname = 'gnomon';"
        )
        == "1.0.2"
    )


@pytest.fixture
def tmp_postgres_gnomon():
    _require_extension("gnomon")
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode="delete",
        shared_preload_libraries="gnomon_c",
        settings={"gnomon.heartbeat_databases": "postgres"},
    ) as pg:
        yield pg


def test_gnomon(tmp_postgres_gnomon):
    """The SQL core plus the preloaded C module: branch, diff, merge."""
    _require_extension("gnomon")
    _require_extension("gnomon_c")
    pg = tmp_postgres_gnomon

    # gnomon_c.control requires gnomon; create_extension walks that dependency
    # even when the caller asks only for the C module.
    assert pg.create_extension("gnomon_c").strip() == "CREATE EXTENSION"
    installed = pg.psql(
        "SELECT extname FROM pg_extension WHERE extname LIKE 'gnomon%' ORDER BY 1;"
    )
    assert "gnomon" in installed and "gnomon_c" in installed
    assert pg._psql_scalar("SHOW gnomon.c_module") == "on"
    assert pg._psql_scalar("SHOW gnomon.heartbeat_databases") == "postgres"

    pg.psql(
        """
CREATE TABLE gnomon_orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    status text,
    amount numeric
);
INSERT INTO gnomon_orders (status, amount) VALUES ('open', 10), ('paid', 20);
SELECT gnomon.track('gnomon_orders');
SELECT gnomon.create_branch('agent/refunds');
SELECT gnomon.use('agent/refunds');
UPDATE gnomon_orders SET status = 'refunded' WHERE id = 1;
"""
    )
    # gnomon.use() is session-scoped; the update above ran on the branch in
    # the same psql session, and this new session still reads main.
    assert pg._psql_scalar("SELECT status FROM gnomon_orders WHERE id = 1") == "open"
    diff = pg.psql("SELECT col, old, new FROM gnomon.diff('agent/refunds');")
    assert "status" in diff and "refunded" in diff and "open" in diff

    pg.psql("SELECT gnomon.merge('agent/refunds');")
    assert pg._psql_scalar("SELECT status FROM gnomon_orders WHERE id = 1") == "refunded"


CONTRIB_EXTENSIONS = (
    "pg_trgm",
    "unaccent",
    "pgcrypto",
    "ltree",
    "hstore",
    "postgres_fdw",
)


def test_contrib_extensions(tmp_postgres):
    for name in CONTRIB_EXTENSIONS:
        assert tmp_postgres.create_extension(name).strip() == "CREATE EXTENSION"
    similarity = tmp_postgres.psql("SELECT similarity('pgembed', 'pgembed');")
    assert "1" in similarity
    digest = tmp_postgres.psql("SELECT encode(digest('pgembed', 'sha256'), 'hex');")
    assert len(digest.splitlines()) >= 3
    ltree = tmp_postgres.psql("SELECT 'a.b.c'::ltree;")
    assert "a.b.c" in ltree
    gen_uuid = tmp_postgres.psql("SELECT gen_random_uuid();")
    assert "-" in gen_uuid


@pytest.fixture
def tmp_postgres_pg_stat_statements():
    tmp_pg_data = tempfile.mkdtemp()
    with pgembed.get_server(
        tmp_pg_data,
        cleanup_mode="delete",
        shared_preload_libraries=["pg_stat_statements"],
    ) as pg:
        yield pg


def test_pg_stat_statements(tmp_postgres_pg_stat_statements):
    pg = tmp_postgres_pg_stat_statements
    assert pg.create_extension("pg_stat_statements").strip() == "CREATE EXTENSION"
    pg.psql("SELECT 1;")
    count = pg.psql("SELECT count(*) FROM pg_stat_statements;")
    assert "(1 row)" in count


def _psql_tuples(pg: pgembed.PostgresServer, query: str) -> list[tuple]:
    """Run SQL through psycopg2 for structured assertions."""
    import psycopg2

    conn = psycopg2.connect(pg.get_uri())
    try:
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _start_vectorchord_variant(extension_key: str, preload_name: str):
    _require_extension(extension_key)
    tmp_pg_data = tempfile.mkdtemp()
    return pgembed.get_server(
        tmp_pg_data,
        cleanup_mode='delete',
        shared_preload_libraries=preload_name,
    )


def _run_vectorchord_variant_smoke(extension_key: str, sql_name: str) -> dict:
    _assert_vectorchord_artifacts_packaged(extension_key, sql_name)
    results = {
        "extension_key": extension_key,
        "extension_name": sql_name,
        "preload_libraries": sql_name,
    }

    with _start_vectorchord_variant(extension_key, sql_name) as pg:
        assert pg.psql("CREATE EXTENSION vector;").strip() == "CREATE EXTENSION"
        extension_output = pg.create_extension(extension_key)
        assert "CREATE EXTENSION" in extension_output or extension_output.strip() == ""

        preload_rows = _psql_tuples(pg, "SHOW shared_preload_libraries;")
        results["preload_libraries"] = preload_rows[0][0]
        assert results["preload_libraries"] == sql_name

        access_methods = [
            row[0]
            for row in _psql_tuples(
                pg,
                "SELECT amname FROM pg_am WHERE amname IN ('vchordg', 'vchordrq') ORDER BY 1;",
            )
        ]
        assert access_methods == ["vchordg", "vchordrq"]
        results["access_methods"] = access_methods

        assert (
            pg.psql(
                """
                DROP TABLE IF EXISTS vchord_smoke;
                CREATE TABLE vchord_smoke (id integer PRIMARY KEY, emb vector(3));
                INSERT INTO vchord_smoke VALUES
                  (1, '[1,0,0]'),
                  (2, '[0,1,0]'),
                  (3, '[0,0,1]'),
                  (4, '[0.9,0.1,0]'),
                  (5, '[0.1,0.9,0]'),
                  (6, '[0,0.1,0.9]');
                """
            ).strip()
            != ""
        )
        expected_order = [1, 4, 5]
        index_results = {}
        for access_method in ("vchordg", "vchordrq"):
            index_name = f"vchord_smoke_{access_method}_idx"
            index_output = pg.psql(
                f"CREATE INDEX {index_name} ON vchord_smoke USING {access_method} (emb vector_l2_ops);"
            )
            assert "CREATE INDEX" in index_output

            plan = pg.psql(
                """
                SET enable_seqscan TO off;
                EXPLAIN (COSTS OFF)
                SELECT id FROM vchord_smoke ORDER BY emb <-> '[1,0,0]' LIMIT 3;
                """
            )
            assert f"Index Scan using {index_name}" in plan

            order = [
                row[0]
                for row in _psql_tuples(
                    pg,
                    "SELECT id FROM vchord_smoke ORDER BY emb <-> '[1,0,0]' LIMIT 3;",
                )
            ]
            assert order == expected_order
            index_results[access_method] = {
                "order": order,
                "uses_index": f"Index Scan using {index_name}" in plan,
            }
            pg.psql(f"DROP INDEX {index_name};")
        results["index_results"] = index_results

    return results


@pytest.mark.parametrize("extension_key,sql_name", VECTORCHORD_VARIANTS)
def test_vectorchord_variant_preload_sql_api_and_indexes(extension_key: str, sql_name: str):
    _run_vectorchord_variant_smoke(extension_key, sql_name)


def test_timescaledb_preload(tmp_postgres_timescaledb):
    _require_extension("timescaledb")
    assert (
        tmp_postgres_timescaledb.create_extension("timescaledb").strip()
        == "CREATE EXTENSION"
    )
    hypertable_output = tmp_postgres_timescaledb.psql(
        """
        DROP TABLE IF EXISTS timescale_smoke;
        CREATE TABLE timescale_smoke (time timestamptz NOT NULL, value double precision);
        SELECT create_hypertable('timescale_smoke', 'time');
        SELECT hypertable_name
          FROM timescaledb_information.hypertables
         WHERE hypertable_name = 'timescale_smoke';
        """
    )
    assert 'timescale_smoke' in hypertable_output


def test_start_failure_includes_log_tail():
    """Structured startup failures include the PostgreSQL log tail."""
    with tempfile.TemporaryDirectory() as tmpdir:
        with pgembed.get_server(tmpdir) as _:
            pass

        ## now delete some files to make it fail
        for f in Path(tmpdir).glob('**/postgresql.conf'):
            f.unlink()

        with pytest.raises(pgembed.PostgresStartupError) as exc_info:
            with pgembed.get_server(tmpdir) as _:
                pass

        assert 'postgres: could not access the server configuration file' in str(exc_info.value)


def test_no_conflict():
    """ test we can start pgembeds on two different datadirs with no conflict (eg port conflict)
    """
    pid1 = None
    pid2 = None
    try:
        with tempfile.TemporaryDirectory() as tmpdir1, tempfile.TemporaryDirectory() as tmpdir2:
            with pgembed.get_server(tmpdir1) as pg1, pgembed.get_server(tmpdir2) as pg2:
                pid1 = _check_server(pg1)
                pid2 = _check_server(pg2)
    finally:
        _kill_server(pid1)
        _kill_server(pid2)


def _reuse_deleted_datadir(prefix: str):
    """ test common scenario where we repeatedly delete the datadir and start a new server on it """
    """ NB: currently this test is not reproducing the problem """
    # one can reproduce the problem by running the following in a loop:
    # python -c 'import pixeltable as pxt; pxt.Client()'; rm -rf ~/.pixeltable/; python -c 'import pixeltable as pxt; pxt.Client()'
    # which creates a database with more contents etc
    tmpdir = tempfile.mkdtemp(prefix=prefix)
    pgdata = Path(tmpdir) / 'pgdata'
    server_processes = []
    shmem_ids = []

    num_tries = 3
    try:
        for _ in range(num_tries):
            assert not pgdata.exists()

            queue_from_child = mp.Queue()
            child = mp.Process(target=_start_server_in_separate_process, args=(pgdata, None, queue_from_child, None))
            child.start()
            # wait for child to start server
            curr_pid = queue_from_child.get()
            child.join()
            server_proc = psutil.Process(curr_pid)
            assert server_proc.is_running()
            server_processes.append(server_proc)
            postmaster = pgembed.utils.PostmasterInfo.read_from_pgdata(pgdata)

            if postmaster.shmget_id is not None:
                shmem_ids.append(postmaster.shmget_id)

            if platform.system() == 'Windows':
                # windows will not allow deletion of the directory while the server is running
                _kill_server(server_proc)

            shutil.rmtree(pgdata)
    finally:
        if platform.system() != 'Windows':
            # if sysv_ipc is installed (eg locally), remove the shared memory segment
            # done this way because of CI/CD issues with sysv_ipc
            # this avoids having to restart the machine to clear the shared memory
            try:
                import sysv_ipc
                do_shmem_cleanup = True
            except ImportError:
                do_shmem_cleanup = False
                logging.warning("sysv_ipc not installed, skipping shared memory cleanup...")

            if do_shmem_cleanup:
                for shmid in shmem_ids:
                    try:
                        sysv_ipc.remove_shared_memory(shmid)
                    except sysv_ipc.ExistentialError as e:
                        logging.info(f"shared memory already removed: {e}")

        for proc in server_processes:
            _kill_server(proc)

    shutil.rmtree(tmpdir)

def test_reuse_deleted_datadir_short():
    """ test that new server starts normally on same datadir after datadir is deleted
    """
    _reuse_deleted_datadir('short_prefix')

def test_reuse_deleted_datadir_long():
    """ test that new server starts normally on same datadir after datadir is deleted
    """
    long_prefix = '_'.join(['long_prefix'] + ['1234567890']*12)
    assert len(long_prefix) > 120
    _reuse_deleted_datadir(long_prefix)

def test_multiprocess_shared():
    """ Test that multiple processes can share the same server.

        1. get server in a child process,
        2. then, get server in the parent process
        3. then, exiting the child process
        4. checking the parent can still use the server.
    """
    pid = None
    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            queue_to_child = mp.Queue()
            queue_from_child = mp.Queue()
            child = mp.Process(target=_start_server_in_separate_process, args=(tmpdir,queue_to_child,queue_from_child, 'stop'))
            child.start()
            # wait for child to start server
            server_pid_child = queue_from_child.get()

            with pgembed.get_server(tmpdir) as pg:
                server_pid_parent = _check_server(pg)
                assert server_pid_child == server_pid_parent

                # tell child to continue
                queue_to_child.put(None)
                child.join()

                # check server still works
                _check_server(pg)

            assert not process_is_running(server_pid_parent)
    finally:
        _kill_server(pid)


RELEASE_EXTENSION_ORDER = (
    "pgvector",
    "vectorchord",
    "psql_bm25s",
    "timescaledb",
    "pg_cron",
    "pg_net",
    "pgsql_http",
    "plsh",
    "firebird_fdw",
    "pgmq",
    "pg_partman",
    "pgtap",
    "gnomon",
    "gnomon_c",
    "pg_jsonschema",
    "pg_typesafe",
    "stannum",
    "kyber",
    "pggql",
    "pg_sexp",
    "uuid-ossp",
    "provsql",
)
RELEASE_PRELOAD_PACKAGES = (
    "vectorchord",
    "timescaledb",
    "pg_cron",
    "pg_net",
    "provsql",
    "gnomon_c",
)
RELEASE_PRELOAD_NAMES = (
    "vchord",
    "timescaledb",
    "pg_cron",
    "pg_net",
    "provsql",
    "gnomon_c",
)


def _require_full_release_metadata():
    metadata = require_bundle_metadata()
    assert metadata.postgres_major == 19
    requested = {name for name, extension in metadata.extensions.items() if extension.requested}
    assert requested == set(RELEASE_EXTENSION_ORDER)
    for name in RELEASE_EXTENSION_ORDER:
        extension = metadata.extensions[name]
        assert extension.requested, f"release extension was not requested: {name}"
        assert extension.built, f"release extension was not built: {name}"
        assert not extension.skipped, f"release extension was skipped: {name}"
        assert extension.built_for_postgres_major == 19
        assert pgembed.has_extension(name), f"runtime did not attest release extension: {name}"
    preload_names = tuple(
        metadata.extensions[name].preload_name for name in RELEASE_PRELOAD_PACKAGES
    )
    assert preload_names == RELEASE_PRELOAD_NAMES
    assert all(metadata.extensions[name].requires_preload for name in RELEASE_PRELOAD_PACKAGES)
    return metadata


def _create_release_extension_catalog(pg: pgembed.PostgresServer) -> set[str]:
    metadata = _require_full_release_metadata()
    for name in RELEASE_EXTENSION_ORDER:
        pg.create_extension(name)
    expected = {metadata.extensions[name].create_name for name in RELEASE_EXTENSION_ORDER}
    catalog_rows = _psql_tuples(
        pg,
        "SELECT e.extname, e.extversion, a.default_version "
        "FROM pg_extension e "
        "JOIN pg_available_extensions a ON a.name = e.extname "
        "WHERE e.extname <> 'plpgsql' ORDER BY e.extname;",
    )
    actual = {row[0] for row in catalog_rows}
    assert actual == expected
    assert all(installed_version == default_version for _, installed_version, default_version in catalog_rows)
    access_methods = {
        row[0]
        for row in _psql_tuples(
            pg,
            "SELECT amname FROM pg_am "
            "WHERE amname IN ('hnsw', 'ivfflat', 'vchordg', 'vchordrq', 'psql_bm25s');",
        )
    }
    assert access_methods == {"hnsw", "ivfflat", "vchordg", "vchordrq", "psql_bm25s"}
    return expected


def _assert_preload_order(pg: pgembed.PostgresServer) -> None:
    configured = _psql_tuples(pg, "SHOW shared_preload_libraries;")[0][0]
    assert tuple(item.strip() for item in configured.split(",") if item.strip()) == RELEASE_PRELOAD_NAMES


def test_missing_preload_library_returns_structured_startup_error(tmp_path: Path):
    started = time.monotonic()
    with pytest.raises(pgembed.PostgresStartupError) as exc_info:
        pgembed.get_server(
            tmp_path / "invalid-preload",
            cleanup_mode="delete",
            shared_preload_libraries="pgembed_library_that_does_not_exist",
        )
    assert time.monotonic() - started < 45
    assert "pgembed_library_that_does_not_exist" in str(exc_info.value)
    postmaster = pgembed.utils.PostmasterInfo.read_from_pgdata(tmp_path / "invalid-preload")
    assert postmaster is None or not postmaster.is_running()


def test_all_preload_extensions_restart(tmp_path: Path):
    _require_full_release_metadata()
    pgdata = tmp_path / "full-release-restart"

    with pgembed.get_server(
        pgdata,
        cleanup_mode="stop",
        shared_preload_libraries=RELEASE_PRELOAD_NAMES,
    ) as pg:
        first_pid = _check_server(pg, RELEASE_PRELOAD_NAMES)
        _assert_preload_order(pg)
        expected_catalog = _create_release_extension_catalog(pg)
        server_version_num = int(_psql_tuples(pg, "SHOW server_version_num;")[0][0])
        assert 190000 <= server_version_num < 200000

        pg.psql(
            """
            DROP TABLE IF EXISTS pg19_vector_restart;
            CREATE TABLE pg19_vector_restart (id integer PRIMARY KEY, emb vector(3));
            INSERT INTO pg19_vector_restart VALUES
              (1, '[1,0,0]'), (2, '[0,1,0]'), (3, '[0,0,1]'),
              (4, '[0.9,0.1,0]'), (5, '[0.1,0.9,0]'), (6, '[0,0.1,0.9]');
            CREATE INDEX pg19_vector_hnsw_idx
              ON pg19_vector_restart USING hnsw (emb vector_l2_ops);
            """
        )
        hnsw_plan = pg.psql(
            "SET enable_seqscan TO off; EXPLAIN (COSTS OFF) "
            "SELECT id FROM pg19_vector_restart ORDER BY emb <-> '[1,0,0]' LIMIT 3;"
        )
        assert "Index Scan using pg19_vector_hnsw_idx" in hnsw_plan
        pg.psql(
            """
            DROP INDEX pg19_vector_hnsw_idx;
            CREATE INDEX pg19_vector_ivfflat_idx
              ON pg19_vector_restart USING ivfflat (emb vector_l2_ops) WITH (lists = 1);
            ANALYZE pg19_vector_restart;
            """
        )
        ivfflat_plan = pg.psql(
            "SET enable_seqscan TO off; EXPLAIN (COSTS OFF) "
            "SELECT id FROM pg19_vector_restart ORDER BY emb <-> '[1,0,0]' LIMIT 3;"
        )
        assert "Index Scan using pg19_vector_ivfflat_idx" in ivfflat_plan

        pg.psql(
            """
            DROP TABLE IF EXISTS pg19_bm25_restart;
            CREATE TABLE pg19_bm25_restart (id integer, body text);
            INSERT INTO pg19_bm25_restart VALUES
              (1, 'hello vector search'),
              (2, 'postgres bm25 search'),
              (3, 'graph query age');
            CREATE INDEX pg19_bm25_restart_idx
              ON pg19_bm25_restart USING psql_bm25s (body);
            """
        )
        pg.psql(
            """
            DROP TABLE IF EXISTS pg19_timescale_restart;
            CREATE TABLE pg19_timescale_restart (
              observed_at timestamptz NOT NULL,
              value double precision
            );
            SELECT create_hypertable('pg19_timescale_restart', 'observed_at');
            INSERT INTO pg19_timescale_restart VALUES
              ('2026-08-07 00:00:00+00', 1.0),
              ('2026-08-07 00:01:00+00', 2.0);
            """
        )
        assert _psql_tuples(pg, "SELECT to_regnamespace('net') IS NOT NULL;")[0][0]
        cron_job_id = _psql_tuples(
            pg,
            "SELECT cron.schedule('pgembed_pg19_restart', '* * * * *', 'SELECT 1');",
        )[0][0]
        assert isinstance(cron_job_id, int)

    assert not process_is_running(first_pid)

    with pgembed.get_server(
        pgdata,
        cleanup_mode="delete",
        shared_preload_libraries=RELEASE_PRELOAD_NAMES,
    ) as pg:
        second_pid = _check_server(pg, RELEASE_PRELOAD_NAMES)
        assert second_pid != first_pid
        _assert_preload_order(pg)
        actual_catalog = {
            row[0]
            for row in _psql_tuples(
                pg,
                "SELECT extname FROM pg_extension WHERE extname <> 'plpgsql' ORDER BY extname;",
            )
        }
        assert actual_catalog == expected_catalog
        assert _psql_tuples(
            pg,
            "SELECT id FROM pg19_vector_restart ORDER BY emb <-> '[1,0,0]' LIMIT 3;",
        ) == [(1,), (4,), (5,)]
        assert len(
            _psql_tuples(
                pg,
                "SELECT doc_id, score FROM "
                "psql_bm25s_query('pg19_bm25_restart_idx', 'search', 2);",
            )
        ) == 2
        assert _psql_tuples(
            pg,
            "SELECT count(*), sum(value) FROM pg19_timescale_restart "
            "WHERE time_bucket(INTERVAL '1 minute', observed_at) IS NOT NULL;",
        ) == [(2, 3.0)]
        assert _psql_tuples(
            pg,
            "SELECT count(*) > 0 FROM pg_indexes "
            "WHERE tablename = 'pg19_timescale_restart';",
        ) == [(True,)]
        assert _psql_tuples(
            pg,
            "SELECT count(*) FROM cron.job WHERE jobname = 'pgembed_pg19_restart';",
        ) == [(1,)]
        assert _psql_tuples(pg, f"SELECT cron.unschedule({cron_job_id});") == [(True,)]
        assert _psql_tuples(pg, "SELECT to_regnamespace('net') IS NOT NULL;") == [(True,)]
        assert _psql_tuples(pg, "SELECT 1;") == [(1,)]

        preload_lines = [
            line
            for line in (pgdata / "postgresql.conf").read_text().splitlines()
            if line.strip().startswith("shared_preload_libraries")
        ]
        assert len(preload_lines) == 1
        for library in RELEASE_PRELOAD_NAMES:
            assert preload_lines[0].split("=", 1)[1].count(library) == 1
