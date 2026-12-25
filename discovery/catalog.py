"""Local versioned catalog. No network requests run inside a write transaction."""

import json
import sqlite3
import time
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from .upstream import filter_record


def stable_id(value):
    return sha256(value.encode()).hexdigest()[:24]


def category_id(value):
    # AbsJson.toXmlVideo in TVBox also parses the category as a signed int.
    return str(int(stable_id(value)[:7], 16) + 1)


def allowed_item(item, client):
    return (client.allowed(item["source"]) and client.allowed(item["url"])
            and (not item["cover"] or client.allowed(item["cover"])))


class Catalog:
    def __init__(self, directory, client, settings=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "library.sqlite3"
        self.configure(client, settings)
        with closing(self.connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS releases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, created INTEGER,
                    total INTEGER, videos TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS current (slot INTEGER PRIMARY KEY, version INTEGER);
                CREATE TABLE IF NOT EXISTS observations (
                    url TEXT PRIMARY KEY, origin TEXT, status TEXT,
                    first_seen INTEGER, last_seen INTEGER);
            """)

            # Existing libraries already have releases. Upgrade without rewriting history.
            if "configs" not in {row[1] for row in db.execute("PRAGMA table_info(releases)")}:
                db.execute("ALTER TABLE releases ADD COLUMN configs TEXT NOT NULL DEFAULT '[]'")

    def configure(self, client, settings):
        roots = frozenset(settings.upstreams) if settings else frozenset()
        self._policy = client, roots, bool(settings and settings.allow_plugins)

    @property
    def client(self):
        return self._policy[0]

    @client.setter
    def client(self, client):
        self._policy = (client, *self._policy[1:])

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def snapshot(self, version=None):
        with closing(self.connect()) as db:
            if version is None:
                row = db.execute("SELECT id, videos, configs FROM releases JOIN current ON id=version").fetchone()
            else:
                row = db.execute("SELECT id, videos, configs FROM releases WHERE id=?", (version,)).fetchone()
                if not row:
                    raise ValueError("找不到指定版本")
        if not row:
            return 0, [], []
        client, roots, plugins = self._policy
        videos = [item for item in json.loads(row[1]) if allowed_item(item, client)]
        records = []
        for record in json.loads(row[2]):
            if record["root"] in roots:
                filtered = filter_record(record, client, plugins)
                if filtered:
                    records.append(filtered)
        return row[0], videos, records

    def read(self, version=None):
        return self.snapshot(version)[:2]

    def record(self, observations):
        now = int(time.time())
        with closing(self.connect()) as db, db:
            db.executemany("""
                INSERT INTO observations VALUES(?,?,?,?,?)
                ON CONFLICT(url) DO UPDATE SET status=excluded.status,last_seen=excluded.last_seen
            """, ((url, urlsplit(url).netloc, status, now, now)
                  for url, status in observations.items()))

    def report(self):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT * FROM observations ORDER BY last_seen DESC,origin,url")]

    def publish(self, videos, expected, configs=()):
        if not videos and not configs:
            return expected
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT version FROM current").fetchone()
            if (old[0] if old else 0) != expected:
                raise ValueError("采集期间版本已切换，请重试")
            version = db.execute(
                "INSERT INTO releases(created,total,videos,configs) VALUES(?,?,?,?)",
                (int(time.time()), len(videos), json.dumps(videos, ensure_ascii=False),
                 json.dumps(configs, ensure_ascii=False))).lastrowid
            db.execute("INSERT OR REPLACE INTO current VALUES(1,?)", (version,))
            db.execute("DELETE FROM releases WHERE id NOT IN "
                       "(SELECT id FROM releases ORDER BY id DESC LIMIT 30)")
            return version

    def history(self):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT id,created,total,json_array_length(configs) AS lines,id=version AS active FROM releases,current ORDER BY id DESC")]

    def rollback(self, version):
        _, items, records = self.snapshot(version)
        if not items and not records:
            raise ValueError("该版本没有仍获许可的条目")
        with closing(self.connect()) as db, db:
            updated = db.execute("UPDATE current SET version=? WHERE EXISTS "
                                 "(SELECT 1 FROM releases WHERE id=?)", (version, version))
            if not updated.rowcount:
                raise ValueError("版本已过期")
