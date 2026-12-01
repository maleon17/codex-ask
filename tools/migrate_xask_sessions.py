#!/usr/bin/env python3
"""Copy one CodexAsk instance's conversation state into a tenant Codex home."""

import argparse
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import sqlite3
import tempfile

INSTANCE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def thread_ids(database):
    tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "threads" not in tables:
        return set()
    columns = {row[1] for row in database.execute('PRAGMA table_info("threads")')}
    if "id" not in columns:
        raise ValueError("threads table has no id column")
    return {str(row[0]) for row in database.execute('SELECT id FROM "threads"')}


def rewrite_database(database, old, new, old_cwd, new_cwd):
    for table in ("threads", "thread_history"):
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if table not in tables:
            continue
        columns = {row[1] for row in database.execute(f'PRAGMA table_info("{table}")')}
        for column in ("rollout_path", "cwd"):
            if column in columns:
                for before, after in ((old, new), (old_cwd, new_cwd)):
                    database.execute(
                        f'UPDATE "{table}" SET "{column}"=replace("{column}", ?, ?) '
                        f'WHERE instr("{column}", ?) > 0', (before, after, before),
                    )
    database.commit()


def run(args):
    if not INSTANCE_RE.fullmatch(args.instance) or args.instance == "_state":
        raise ValueError("invalid instance name")
    if not re.fullmatch(r"[0-9]{5,15}", args.tenant_id):
        raise ValueError("invalid tenant id")
    if args.execute and os.geteuid() != 0:
        raise PermissionError("--execute requires root")
    account = pwd.getpwnam("t" + args.tenant_id)
    old_home = Path(args.old_codex_home).expanduser().resolve()
    target_home = Path(args.tenant_home or account.pw_dir) / ".codex-jarvis"
    old_cwd = Path(args.old_cwd).expanduser().resolve() if args.old_cwd else old_home.parent / "workspace"
    new_cwd = Path(args.new_cwd) if args.new_cwd else Path(args.tenant_home or account.pw_dir) / "workspace"
    # Stored paths use the spelling the old install had, which can differ from the
    # resolved one when the old home is reached through a symbolic link.
    given_home = Path(os.path.abspath(Path(args.old_codex_home).expanduser()))
    given_cwd = (Path(os.path.abspath(Path(args.old_cwd).expanduser())) if args.old_cwd
                 else given_home.parent / "workspace")
    pairs = [(str(old_home), str(target_home)), (str(old_cwd), str(new_cwd))]
    for before, after in ((str(given_home), str(target_home)), (str(given_cwd), str(new_cwd))):
        if all(before != known for known, _ in pairs):
            pairs.append((before, after))
    map_source = Path(args.old_state_dir).expanduser() / "sessions.json"
    map_target = Path(args.relay_root) / args.instance / "xask_result" / "sessions.json"
    if not old_home.is_dir() or not map_source.is_file():
        raise FileNotFoundError("source Codex home or chat map is missing")
    raw_map = json.loads(map_source.read_text(encoding="utf-8"))
    if not isinstance(raw_map, dict):
        raise ValueError("invalid chat map")
    foreign = [key for key in raw_map if not str(key).startswith(args.instance + ":")]
    if foreign:
        raise ValueError("source chat map contains other instances; use a dedicated source")
    mapped = {str(value) for value in raw_map.values() if isinstance(value, str) and value}
    files = []
    session_dir = old_home / "sessions"
    if session_dir.is_dir():
        for source in session_dir.rglob("*"):
            if source.is_symlink():
                raise ValueError("symlink in source sessions")
            if source.is_file():
                files.append((source, target_home / "sessions" / source.relative_to(session_dir)))
    databases = []
    for source in old_home.glob("*.sqlite"):
        if source.is_symlink():
            raise ValueError("symlink in source databases")
        if not source.is_file():
            continue
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "threads" in names or "thread_history" in names:
                databases.append((source, target_home / source.name))
    if not databases:
        raise FileNotFoundError("no Codex thread databases found")
    if not any(source.name == "state_5.sqlite" for source, _ in databases):
        raise FileNotFoundError("state_5.sqlite is missing or has no threads")
    source_ids = set()
    for source, _ in databases:
        with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as db:
            source_ids.update(thread_ids(db))
    stale = mapped - source_ids
    rollout_names = {source.name for source, _ in files if source.suffix == ".jsonl"}
    stale.update(thread for thread in mapped if not any(name.endswith(thread + ".jsonl") for name in rollout_names))
    selected_map = {key: value for key, value in raw_map.items() if value not in stale}
    persona_pairs = []
    old_persona_dir = getattr(args, "old_persona_dir", None)
    target_personas = Path(args.relay_root) / args.instance / "personas"
    if old_persona_dir:
        if not target_personas.is_dir() or target_personas.is_symlink():
            raise FileNotFoundError("target personas directory missing or linked")
        old_personas = Path(old_persona_dir)
        if old_personas.is_symlink() or (old_personas / ".lang").is_symlink() or (target_personas / ".lang").is_symlink():
            raise ValueError("linked persona directory")
        candidates = [(old_personas / f"{args.instance}.md", target_personas / f"{args.instance}.md")]
        candidates += [(source, target_personas / ".lang" / source.name)
                       for source in sorted((old_personas / ".lang").glob(f"{args.instance}.*"))]
        for source, target in candidates:
            if source.is_symlink():
                raise ValueError("symlink in source personas")
            if source.is_file():
                persona_pairs.append((source, target))
    targets = [target for _, target in files + databases + persona_pairs] + [map_target]
    collisions = [path for path in targets if path.exists() or path.is_symlink()]
    if collisions and not args.force:
        raise FileExistsError(f"{len(collisions)} target file(s) exist; use --force")
    total_bytes = sum(source.stat().st_size for source, _ in files + databases + persona_pairs)
    print(f"{'EXECUTE' if args.execute else 'DRY RUN'}: {len(files)} rollout files, "
          f"{len(databases)} databases, {total_bytes} source bytes, {len(mapped)} mapped threads")
    print(f"Stale mapped threads (will start fresh): {len(stale)}")
    if not args.execute:
        return
    target_home.mkdir(parents=True, exist_ok=True)
    os.chown(target_home, account.pw_uid, account.pw_gid)
    os.chmod(target_home, 0o700)
    for source, target in files:
        if target.is_symlink():
            raise ValueError("symlink at target")
        target.parent.mkdir(parents=True, exist_ok=True)
        os.chown(target.parent, account.pw_uid, account.pw_gid)
        os.chmod(target.parent, 0o700)
        original = source.read_bytes()
        rewritten = original
        for before, after in pairs:
            rewritten = rewritten.replace(os.fsencode(before), os.fsencode(after))
        target.write_bytes(rewritten)
        if target.stat().st_size != len(rewritten) or digest(target.read_bytes()) != digest(rewritten):
            raise IOError("rollout copy verification failed")
        os.chown(target, account.pw_uid, account.pw_gid)
        os.chmod(target, 0o600)
    destination_ids = set()
    for source, target in databases:
        if target.is_symlink():
            raise ValueError("symlink at target")
        # sqlite backup reads committed WAL content without changing the source.
        with tempfile.TemporaryDirectory() as temporary:
            snapshot = Path(temporary) / source.name
            with sqlite3.connect(f"file:{source}?mode=ro", uri=True) as old_db, sqlite3.connect(snapshot) as new_db:
                old_db.backup(new_db)
            with sqlite3.connect(snapshot) as db:
                for before, after in pairs:
                    rewrite_database(db, before, after, before, after)
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("database integrity check failed")
                destination_ids.update(thread_ids(db))
            expected_size, expected_hash = snapshot.stat().st_size, digest(snapshot.read_bytes())
            shutil.copyfile(snapshot, target)
            if target.stat().st_size != expected_size or digest(target.read_bytes()) != expected_hash:
                raise IOError("database copy verification failed")
        os.chown(target, account.pw_uid, account.pw_gid)
        os.chmod(target, 0o600)
    if not set(selected_map.values()) <= destination_ids:
        raise ValueError("mapped thread missing from target databases")
    if map_target.is_symlink():
        raise ValueError("symlink at target")
    map_target.parent.mkdir(parents=True, exist_ok=True)
    map_bytes = json.dumps(selected_map, ensure_ascii=False, separators=(",", ":")).encode()
    map_target.write_bytes(map_bytes)
    if map_target.stat().st_size != len(map_bytes) or digest(map_target.read_bytes()) != digest(map_bytes):
        raise IOError("chat map copy verification failed")
    os.chown(map_target, account.pw_uid, grp.getgrnam("telegram-relay").gr_gid)
    os.chmod(map_target, 0o660)
    if persona_pairs:
        relay_gid = grp.getgrnam("telegram-relay").gr_gid
        lang_dir = target_personas / ".lang"
        if any(target.parent == lang_dir for _, target in persona_pairs):
            if not lang_dir.exists():
                lang_dir.mkdir(mode=0o2770)
            os.chown(lang_dir, account.pw_uid, relay_gid)
            os.chmod(lang_dir, 0o2770)
        for source, target in persona_pairs:
            if target.is_symlink():
                raise ValueError("symlink at persona target")
            original = source.read_bytes()
            shutil.copyfile(source, target)
            if target.stat().st_size != len(original) or digest(target.read_bytes()) != digest(original):
                raise IOError("persona copy verification failed")
            os.chown(target, account.pw_uid, relay_gid)
            os.chmod(target, 0o660)
    print(f"Verified {len(destination_ids)} database threads, rollout hashes, and SQLite integrity")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--instance", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--tenant-home")
    parser.add_argument("--old-codex-home", default="~mishin/.codex-jarvis/codex_home")
    parser.add_argument("--old-state-dir", default="~mishin/.codex-jarvis/state")
    parser.add_argument("--old-cwd", help="old CodexAsk working directory (default: beside old Codex home)")
    parser.add_argument("--new-cwd", help="tenant CodexAsk working directory (default: tenant workspace)")
    parser.add_argument("--relay-root", default="/var/lib/telegram-ai/relay")
    parser.add_argument("--old-persona-dir", help="copy this instance's editable persona and language record")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--dry-run", action="store_true", help="read-only report (default)")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        run(args)
    except Exception as exc:
        parser.exit(1, f"Migration failed: {exc}\n")


if __name__ == "__main__":
    main()
