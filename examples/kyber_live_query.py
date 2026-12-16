"""Minimal Kyber live-query smoke example using pgembed and psycopg2."""

import tempfile

import pgembed
import psycopg2

CHANNEL = 42

with tempfile.TemporaryDirectory() as tmpdir:
    with pgembed.bootstrap(tmpdir, profile="kyber", cleanup_mode="delete") as pg:
        pg.psql("""
        CREATE TABLE todos (id integer PRIMARY KEY, title text);
        INSERT INTO todos VALUES (1, 'write docs');
        """)

        connection = psycopg2.connect(pg.get_uri())
        connection.autocommit = True
        cursor = connection.cursor()
        cursor.execute(
            "SELECT id, epoch FROM kyber.subscribe(%s, %s)",
            (CHANNEL, "SELECT id, title FROM todos ORDER BY id"),
        )
        sub_id, epoch = cursor.fetchone()

        cursor.execute(
            "SELECT seq, body FROM kyber.next(%s, %s, %s, %s) LIMIT 1",
            (CHANNEL, 0, 5000, epoch),
        )
        seq, body = cursor.fetchone()
        print("initial:", body)

        cursor.execute("INSERT INTO todos VALUES (%s, %s)", (2, "ship it"))
        cursor.execute(
            "SELECT body FROM kyber.next(%s, %s, %s, %s) LIMIT 1",
            (CHANNEL, seq, 5000, epoch),
        )
        print("edit:", cursor.fetchone()[0])

        cursor.execute("SELECT kyber.unsubscribe(%s)", (sub_id,))
        connection.close()
