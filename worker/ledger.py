"""One durable writer. The HTTP service and scheduler use separate SQLite connections."""

import hashlib
import json
import logging
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from archive import Review, component, digest, norm, publish, space, verify
from catalog import legacy, metadata
from volumes import apply_volumes

SCHEMA = """
CREATE TABLE IF NOT EXISTS subs(
 id TEXT PRIMARY KEY, work TEXT, url TEXT, fmt TEXT, spec TEXT, paused INTEGER,
 due INTEGER, meta TEXT DEFAULT '{}', diagnostics TEXT DEFAULT '{}', UNIQUE(url,fmt));
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, sub TEXT REFERENCES subs(id), chapter TEXT, state TEXT, due INTEGER,
 attempts INTEGER DEFAULT 0, created INTEGER, changed INTEGER, reason TEXT DEFAULT '', progress INTEGER DEFAULT 0);
CREATE UNIQUE INDEX IF NOT EXISTS active ON jobs(sub,chapter) WHERE state IN ('queued','running','retry');
CREATE TABLE IF NOT EXISTS items(
 id TEXT PRIMARY KEY, work TEXT, fmt TEXT, key TEXT, sub TEXT, job TEXT, path TEXT,
 sha TEXT, fingerprint TEXT, created INTEGER, UNIQUE(work,fmt,key), UNIQUE(work,fmt,fingerprint));
CREATE TABLE IF NOT EXISTS pending AS SELECT * FROM items WHERE 0;
CREATE TABLE IF NOT EXISTS history(sub TEXT,url TEXT,changed INTEGER);
"""


def now():
    return int(time.time())


def uid():
    return uuid4().hex[:20]


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def require(ok, message="参数无效"):
    if not ok:
        raise ValueError(message)


def get(db, table, ident):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (ident,)).fetchone()
    require(row, "找不到指定记录")
    return row


def detail(ex):
    # Never echo URLs with query strings, subprocess logs or arbitrary HTML.
    if isinstance(ex, (Review, ValueError, PermissionError, RuntimeError, OSError)):
        msg = re.sub(r"https?://\S+", "[URL]", str(ex).split("\n")[0])[:240]
        return f"{type(ex).__name__} {msg}"
    return type(ex).__name__


def driver(kind):
    if kind == "manga":
        import manga

        return manga
    require(kind == "novel")
    import novel

    return novel


def schedule(db, sub, chapter=""):
    row = db.execute(
        "SELECT id FROM jobs WHERE sub=? AND chapter=? AND state IN ('queued','running','retry')",
        (sub, chapter),
    ).fetchone()
    if row:
        return row[0]
    jid = uid()
    db.execute(
        "INSERT INTO jobs(id,sub,chapter,state,due,created,changed) VALUES(?,?,?,'queued',?,?,?)",
        (jid, sub, chapter, now(), now(), now()),
    )
    return jid


class Library:
    def __init__(self, state, cache, media, settings, config):
        self.heartbeat = lambda: None
        self.state, self.cache, self.settings, self.config = map(
            Path, (state, cache, settings, config)
        )
        self.roots = {k: Path(media) / k for k in ("manga", "novel")}
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.execute(
                "UPDATE jobs SET state='retry', reason='进程重启，恢复未完成的条目' WHERE state='running'"
            )
            db.commit()

    def connect(self):
        db = sqlite3.connect(self.state / "worker.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def manual(self, work):
        path = self.config / "overrides.json"
        if not path.exists():
            return {}
        return json.loads(path.read_text()).get(work, {})

    def add(self, db, p):
        kind = p.get("kind")
        engine = p.get("engine")
        require(
            (kind, engine) in [("novel", "novel"), ("novel", "bnp"), ("manga", "manga")]
        )
        fmt = p.get("format", "cbz" if kind == "manga" else "epub")
        require(fmt in (("cbz",) if kind == "manga" else ("txt", "epub")))
        url = driver(kind).validate_url(p["url"])
        if kind == "novel":
            require(("bilinovel.net/" in url) == (engine == "bnp"), "引擎与站点不匹配")
        title = p["title"].strip()
        require(norm(title) and re.fullmatch(r"[1-9]\d{0,9}", p["subjectId"]))
        hours, paused = p.get("intervalHours", 12), p.get("paused", False)
        require(type(hours) is int and 1 <= hours <= 720 and type(paused) is bool)
        work = kind + ":" + p["subjectId"]
        spec = dict(
            kind=kind,
            engine=engine,
            url=url,
            title=title,
            subjectId=p["subjectId"],
            format=fmt,
            intervalHours=hours,
            metadata=p.get("metadata") or {},
        )
        existing = None
        for row in db.execute("SELECT * FROM subs"):
            old = json.loads(row["spec"])
            if old["kind"] != kind:
                continue
            if (row["work"] == work and title != old["title"]) or (
                row["work"] != work
                and (
                    row["url"] == url
                    or component(title).casefold() == component(old["title"]).casefold()
                )
            ):
                raise Review("书目绑定冲突，请核对 Bangumi 条目")
            if row["url"] == url and row["fmt"] == fmt:
                existing = row["id"]
        sid = existing or uid()
        if existing:
            stored = json.loads(get(db, "subs", existing)["spec"])
            if "intervalHours" in p:
                stored["intervalHours"] = hours
                db.execute(
                    "UPDATE subs SET spec=?,due=? WHERE id=?",
                    (encode(stored), now() + hours * 3600, existing),
                )
            if "paused" in p:
                db.execute("UPDATE subs SET paused=? WHERE id=?", (paused, sid))
                if paused:
                    db.execute(
                        "UPDATE jobs SET state='cancelled', changed=? WHERE sub=? AND state IN ('queued','retry')",
                        (now(), sid),
                    )
            return dict(
                subscriptionId=sid,
                existing=True,
                paused=bool(get(db, "subs", sid)["paused"]),
            )
        db.execute(
            "INSERT INTO subs(id,work,url,fmt,spec,paused,due) VALUES(?,?,?,?,?,?,?)",
            (sid, work, url, fmt, encode(spec), paused, now() + hours * 3600),
        )
        return dict(
            subscriptionId=sid,
            jobId=None if paused else schedule(db, sid),
            paused=paused,
        )

    def lookup(self, p):
        kind = p["kind"]
        adapter = driver(kind)
        if p.get("url"):
            url = adapter.validate_url(p["url"])
            spec = dict(
                kind=kind,
                url=url,
                engine=p.get("engine")
                or (
                    "manga"
                    if kind == "manga"
                    else "bnp"
                    if "bilinovel.net/" in url
                    else "novel"
                ),
            )
            dest = self.cache / "inspect"
            dest.mkdir(exist_ok=True)
            return adapter.inspect_source(spec, dest)
        query = p["query"].strip()
        require(0 < len(query) <= 120)
        if kind == "novel":
            return adapter.search_report(query)
        with closing(self.connect()) as db:
            rows = [
                json.loads(r[0])
                for r in db.execute("SELECT spec FROM subs WHERE fmt='cbz'")
            ]
        return dict(
            results=[s for s in rows if norm(query) in norm(s["title"])],
            hint="漫画关键词同时查 Studio，外部引擎支持作品链接",
        )

    def call(self, name, p):
        require(isinstance(p, dict))
        if name == "search_media":
            return self.lookup(p)
        sid = p.get("subscriptionId")
        with closing(self.connect()) as db, db:
            if name == "get_download_status":
                rows = (
                    [get(db, "jobs", p["jobId"])]
                    if "jobId" in p
                    else db.execute("SELECT * FROM jobs ORDER BY rowid DESC LIMIT 40")
                )
                return dict(jobs=[dict(r) for r in rows])
            if name == "get_library_status":
                rows = (
                    [get(db, "subs", sid)]
                    if sid
                    else db.execute("SELECT * FROM subs ORDER BY rowid DESC")
                )
                subs = [
                    dict(
                        subscriptionId=r["id"],
                        work=r["work"],
                        paused=bool(r["paused"]),
                        due=r["due"],
                        spec=json.loads(r["spec"]),
                        metadata=json.loads(r["meta"]),
                        diagnostics=json.loads(r["diagnostics"]),
                    )
                    for r in rows
                ]
                items = db.execute(
                    "SELECT id AS artifactId,sub AS subscriptionId,job AS jobId,work,key,path,sha FROM items "
                    "WHERE (? IS NULL OR work=(SELECT work FROM subs WHERE id=?)) ORDER BY rowid DESC LIMIT 150",
                    (sid, sid),
                )
                return dict(
                    subscriptions=subs,
                    artifacts=[dict(r) for r in items],
                    counts={
                        t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                        for t in ("subs", "items", "jobs")
                    },
                )
            if name == "verify_archive":
                row = get(db, "items", p["artifactId"])
                path = self.location(row)
                result = verify(path)
                if result["sha256"] != row["sha"]:
                    raise Review("成品摘要变化，请人工核验")
                return dict(verified=True, **result)
            if name == "repair_source":
                row = get(db, "subs", sid)
                spec = json.loads(row["spec"])
                new_url = driver(spec["kind"]).validate_url(p["url"])
                if spec["kind"] == "novel" and ("bilinovel.net/" in new_url) != (
                    spec["engine"] == "bnp"
                ):
                    raise Review("切换引擎需要新建订阅")
                if db.execute(
                    "SELECT 1 FROM subs WHERE url=? AND (work!=? OR (fmt=? AND id!=?))",
                    (new_url, row["work"], row["fmt"], sid),
                ).fetchone():
                    raise Review("目标地址已绑定另一条订阅")
                info = self.lookup(dict(spec, url=new_url))
                metadata(spec, info, {}, self.manual(row["work"]))
                if p.get("confirm") is not True:
                    return dict(
                        confirmRequired=True,
                        title=info["title"],
                        old=row["url"],
                        url=new_url,
                    )
                db.execute("BEGIN IMMEDIATE")
                if (
                    get(db, "subs", sid)["url"] != row["url"]
                    or db.execute(
                        "SELECT 1 FROM jobs WHERE sub=? AND state='running'", (sid,)
                    ).fetchone()
                ):
                    raise Review("来源已变化或有任务在运行")
                db.execute(
                    "INSERT INTO history VALUES(?,?,?)", (sid, row["url"], now())
                )
                db.execute(
                    "UPDATE subs SET spec=?,url=? WHERE id=?",
                    (encode(dict(spec, url=new_url)), new_url, sid),
                )
                return dict(subscriptionId=sid, repaired=True, url=new_url)
            db.execute("BEGIN IMMEDIATE")
            if name == "add_subscription":
                return self.add(db, p)
            if name == "download_chapter":
                get(db, "subs", sid)
                require(
                    isinstance(p["chapter"], str)
                    and re.fullmatch(r"[0-9a-zA-Z._-]{1,100}", p["chapter"])
                )
                return dict(jobId=schedule(db, sid, p["chapter"]))
            if name == "update_library":
                require(
                    set(p) <= {"subscriptionId"} and ("subscriptionId" not in p or sid)
                )
                rows = (
                    [get(db, "subs", sid)]
                    if sid
                    else db.execute("SELECT * FROM subs WHERE paused=0")
                )
                return dict(
                    jobIds=[schedule(db, r["id"]) for r in rows if not r["paused"]]
                )
            raise ValueError("未知工具")

    def location(self, row):
        root = self.roots[row["work"].split(":")[0]]
        path = root / row["path"]
        if (
            not path.resolve().is_relative_to(root.resolve())
            or path.resolve() != path.absolute()
        ):
            raise Review("归档路径不安全")
        return path

    def reconcile(self, db, work):
        # Interruptions between link(2) and sqlite commit must never cause a redownload.
        for row in db.execute("SELECT * FROM pending WHERE work=?", (work,)).fetchall():
            target = self.location(row)
            with db:
                if target.exists():
                    if not target.is_file() or digest(target) != row["sha"]:
                        raise Review("待确认文件与原校验值不符，请核对")
                    db.execute(
                        "INSERT INTO items SELECT * FROM pending WHERE id=?",
                        (row["id"],),
                    )
                    db.execute(
                        "UPDATE jobs SET progress=progress+1 WHERE id=?", (row["job"],)
                    )
                db.execute("DELETE FROM pending WHERE id=?", (row["id"],))

    def execute(self, db, job):
        row = get(db, "subs", job["sub"])
        spec, work = json.loads(row["spec"]), row["work"]
        root = self.roots[spec["kind"]]
        adapter = driver(spec["kind"])
        dest = (
            self.cache
            / (row["id"] if spec["kind"] == "manga" else "novel")
            / hashlib.sha256(row["url"].encode()).hexdigest()[:20]
        )
        dest.mkdir(parents=True, exist_ok=True)
        for volume in (self.state, dest, root):
            space(volume)
        manual = self.manual(work)
        self.reconcile(db, work)
        records = db.execute("SELECT * FROM items WHERE work=?", (work,)).fetchall()
        done = legacy(root, spec, self.settings, manual, {r["path"] for r in records})
        for record in records:
            if record["fmt"] == row["fmt"]:
                if not self.location(record).is_file():
                    raise Review("已入库记录缺文件，请检查存储")
                done.add(record["key"])
        info = adapter.inspect_source(spec, dest)
        apply_volumes(spec, info, self.settings)
        data = metadata(spec, info, json.loads(row["meta"]), manual)
        data["lastFetched"] = now()
        diagnostics = {
            k: info[k]
            for k in (
                "gaps",
                "locked",
                "emptyVolumes",
                "unlinked",
                "navigation",
                "candidateCount",
                "ambiguous",
                "unnumbered",
            )
            if k in info
        }
        keys = {str(c["key"]) for c in info["chapters"]}
        if not keys:
            raise Review("没有可识别的章节")
        diagnostics["missingFromSource"] = (
            sorted(done - keys)[:100] if spec["kind"] == "manga" else []
        )
        with db:
            db.execute(
                "UPDATE subs SET meta=?,diagnostics=? WHERE id=?",
                (encode(data), encode(diagnostics), row["id"]),
            )
        for item in adapter.collect(
            spec, dest, done, job["chapter"] or None, catalog=info
        ):
            self.heartbeat()
            key = str(item["key"])
            if key in done:
                continue
            if not job["chapter"] and get(db, "subs", row["id"])["paused"]:
                raise Review("订阅已暂停")
            if key not in keys and not (
                spec["kind"] == "novel"
                and key.startswith("c")
                and key == job["chapter"]
            ):
                raise Review("下载期间目录发生变化")
            if (
                job["chapter"]
                and spec["kind"] == "manga"
                and adapter._key(job["chapter"]) != key
            ):
                raise Review("产物不属于指定章节")
            if item.get("coverMissing"):
                diagnostics["coverMissing"] = True
                with db:
                    db.execute(
                        "UPDATE subs SET diagnostics=? WHERE id=?",
                        (encode(diagnostics), row["id"]),
                    )
            src = Path(item["path"])
            require(
                src.resolve().is_relative_to(dest.resolve())
                and src.suffix.lower() == "." + row["fmt"]
            )
            fingerprint = verify(src)["fingerprint"]
            if db.execute(
                "SELECT 1 FROM items WHERE work=? AND fmt=? AND fingerprint=?",
                (work, row["fmt"], fingerprint),
            ).fetchone():
                raise Review("已有相同内容对应不同章节，请核对")
            ticket = uid()

            def journal(path, checks):
                with db:
                    db.execute(
                        "INSERT INTO pending VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (
                            ticket,
                            work,
                            row["fmt"],
                            key,
                            row["id"],
                            job["id"],
                            path,
                            checks["sha256"],
                            fingerprint,
                            now(),
                        ),
                    )

            path, checks = publish(src, root, data, item, fingerprint, journal)
            with db:
                db.execute(
                    "INSERT INTO items SELECT * FROM pending WHERE id=?", (ticket,)
                )
                db.execute("DELETE FROM pending WHERE id=?", (ticket,))
                db.execute(
                    "UPDATE jobs SET progress=progress+1,changed=? WHERE id=?",
                    (now(), job["id"]),
                )
            done.add(key)
            space(dest)
        if job["chapter"]:
            return
        pending = keys - done
        if spec["kind"] == "manga":
            pending -= set(info.get("locked", [])) | set(info.get("ambiguous", []))
        if pending:
            raise Review("尚未入库章节 " + ", ".join(sorted(pending)[:20]))

    def tick(self):
        with closing(self.connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                for sub in db.execute(
                    "SELECT * FROM subs WHERE paused=0 AND due<=?", (now(),)
                ).fetchall():
                    last = db.execute(
                        "SELECT state FROM jobs WHERE sub=? AND chapter='' ORDER BY rowid DESC LIMIT 1",
                        (sub["id"],),
                    ).fetchone()
                    if not last or last[0] != "review":
                        schedule(db, sub["id"])
                    db.execute(
                        "UPDATE subs SET due=? WHERE id=?",
                        (
                            now() + 3600 * json.loads(sub["spec"])["intervalHours"],
                            sub["id"],
                        ),
                    )
                job = db.execute(
                    "SELECT * FROM jobs WHERE state IN ('queued','retry') AND due<=? ORDER BY due,rowid LIMIT 1",
                    (now(),),
                ).fetchone()
                if not job:
                    return False
                db.execute(
                    "UPDATE jobs SET state='running', attempts=attempts+1,changed=? WHERE id=?",
                    (now(), job["id"]),
                )
            state, reason = "completed", ""
            logging.info("start job=%s", job["id"])
            try:
                self.execute(db, job)
            except (ValueError, PermissionError, sqlite3.IntegrityError) as exc:
                state, reason = "review", detail(exc)
            except Exception as exc:
                state = "retry" if job["attempts"] < 3 else "failed"
                reason = detail(exc)
            due = now() + (
                min(3600, 90 * 4 ** min(4, job["attempts"])) if state == "retry" else 0
            )
            with db:
                db.execute(
                    "UPDATE jobs SET state=?,reason=?,due=?,changed=? WHERE id=?",
                    (state, reason, due, now(), job["id"]),
                )
            logging.info("finish job=%s state=%s reason=%s", job["id"], state, reason)
            return True
