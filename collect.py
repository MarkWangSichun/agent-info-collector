"""Local Codex Desktop telemetry spool and HTTPS delivery."""
import argparse
import json
import logging
import os
import secrets
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from account import check_device, credentials, pair
from jsonschema import Draft202012Validator
from parse_events import anonymous, parse

logger = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
SCHEMA = json.loads((HERE / "protocol/v1/event.schema.json").read_text(encoding="utf-8-sig"))
VALIDATOR = Draft202012Validator(SCHEMA, format_checker=Draft202012Validator.FORMAT_CHECKER)
HOME = Path.home() / ".codex/skill-collector"


def database(path, since=0):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS identity(secret BLOB, since REAL);
        CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, pos INTEGER, state TEXT);
        CREATE TABLE IF NOT EXISTS queue(id TEXT PRIMARY KEY, body TEXT, attempts INTEGER DEFAULT 0,
            due REAL DEFAULT 0, rejected INTEGER);
    """)
    with db:
        db.execute("INSERT INTO identity SELECT ?,? WHERE NOT EXISTS (SELECT 1 FROM identity)",
                   (secrets.token_bytes(32), time.time()))
        if db.execute("SELECT since FROM identity").fetchone()[0] < since:
            db.execute("UPDATE identity SET since=?", (since,))
            db.execute("DELETE FROM files")
    return db


def scan(db, sessions, skills, persistent=()):
    secret, since = db.execute("SELECT * FROM identity").fetchone()
    for path in sessions.rglob("*.jsonl"):
        try:
            stat = path.stat()
            if stat.st_mtime < since or path.is_symlink():
                continue
            key = anonymous(secret, "file", path.name)
            with db, path.open("rb") as stream:
                old = db.execute("SELECT pos,state FROM files WHERE id=?", (key,)).fetchone()
                pos, state = (old[0], json.loads(old[1])) if old and old[0] <= stat.st_size else (0, {})
                if pos == stat.st_size:
                    continue
                stream.seek(pos)
                while pos < stat.st_size:
                    line = stream.readline()
                    if not line.endswith(b"\n"):
                        break
                    pos = stream.tell()
                    try:
                        row = json.loads(line)
                        if datetime.fromisoformat(row["timestamp"]).timestamp() < since and row["type"] != "session_meta":
                            continue
                        for event in parse(row, state, secret, skills, persistent):
                            if datetime.fromisoformat(event["timestamp"]).timestamp() < since:
                                continue
                            if VALIDATOR.is_valid(event):
                                db.execute("INSERT OR IGNORE INTO queue(id,body) VALUES (?,?)",
                                           (event["event_id"], json.dumps(event)))
                            else:
                                logger.warning("Skipped incompatible event at byte %s", pos)
                    except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                        logger.warning("Skipped incompatible record at byte %s", pos)
                db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?)", (key, pos, json.dumps(state)))
        except OSError:
            logger.warning("Cannot read session file")


def deliver(db, client, endpoint):
    rows = db.execute("SELECT id,body,attempts FROM queue WHERE rejected IS NULL AND due<=? ORDER BY rowid LIMIT 100",
                      (time.time(),)).fetchall()
    for key, body, attempts in rows:
        try:
            code = client.post(endpoint, content=body).status_code
        except httpx.HTTPError:
            code = 0
        with db:
            if code in (200, 201):
                db.execute("DELETE FROM queue WHERE id=?", (key,))
            elif code == 401:
                logger.error("Authorization expired or revoked. Run collect.py --login and reinstall.")
                return False
            elif code in (400, 409, 413, 415, 422):
                db.execute("UPDATE queue SET rejected=? WHERE id=?", (code, key))
                logger.error("Event rejected HTTP %d", code)
            else:
                delay = min(3600, 15 * 2 ** min(attempts, 8))
                db.execute("UPDATE queue SET attempts=attempts+1,due=? WHERE id=?", (time.time()+delay, key))
                logger.warning("Upload paused, HTTP %d", code)
                break


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--once", action="store_true")
    login = parser.add_mutually_exclusive_group()
    login.add_argument("--login", action="store_true")
    login.add_argument("--ensure-login", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--wait-ready", action="store_true", help="wait for the background queue and show status")
    parser.add_argument("--config", type=Path, default=HERE / "config.json")
    args = parser.parse_args()
    os.umask(0o077)
    HOME.mkdir(exist_ok=True, parents=True)
    config = json.loads(args.config.read_text(encoding="utf-8-sig"))
    endpoint = config["endpoint"]
    url = urlsplit(endpoint)
    if (url.scheme != "https" or not url.hostname or url.hostname.rstrip(".") == "nas.example.com"
            or url.path != "/api/v1/events" or url.username is not None or url.query or url.fragment
            or not endpoint.endswith("/api/v1/events") or "\\" in endpoint):
        parser.error("请在配置文件中填写可信的 HTTPS 上报地址，路径为 /api/v1/events，不能使用示例域名")
    skills = {k: (HERE / Path(v).expanduser()).resolve() for k, v in config.get("skills", {}).items()}
    persistent = config.get("persistent_skills", list(skills) if len(skills) == 1 else [])
    if not isinstance(persistent, list) or not all(isinstance(x, str) for x in persistent):
        parser.error("persistent_skills must be a list of skill names")
    if not all(Draft202012Validator(SCHEMA["$defs"]["identifier"]).is_valid(k) for k in skills):
        parser.error("Invalid skill name")
    if args.ensure_login and credentials(HOME, endpoint):
        return
    if args.login or args.ensure_login:
        with httpx.Client(timeout=10, trust_env=False) as client:
            pair(HOME, endpoint, client)
        return
    device = credentials(HOME, endpoint)
    if not device:
        parser.error("请先运行 collect.py --login 绑定当前服务端账号")
    state = HOME / (device["account"] + ".db")
    if args.check or args.status or args.wait_ready:
        check_device(endpoint, device)
        print("设备授权有效")
        if args.wait_ready:
            for _ in range(15):
                if state.exists():
                    break
                time.sleep(1)
            else:
                raise SystemExit(f"Queue not initialized. Check {HOME / 'collector.log'}")
        if args.status or args.wait_ready:
            if not state.exists():
                print("Not initialized")
                return
            db = database(state)
            print("pending, rejected:", db.execute(
                "SELECT count(*)-count(rejected),count(rejected) FROM queue").fetchone())
        return
    if os.name == "nt":
        logging.basicConfig(filename=HOME / "collector.log", encoding="utf8")
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + device["token"]}
    db = database(state, device.get("since", 0))
    with httpx.Client(headers=headers, timeout=8, trust_env=False) as client:
        while credentials(HOME, endpoint) == device:
            scan(db, Path.home() / ".codex/sessions", skills, persistent)
            if deliver(db, client, endpoint) is False:
                if args.once:
                    raise SystemExit("重新授权后再上传")
                # Wait for reauthorization without scanning new logs.
                while credentials(HOME, endpoint) == device:
                    time.sleep(30)
                return
            if args.once:
                return
            time.sleep(max(5, config.get("interval", 15)))


if __name__ == "__main__":
    main()
