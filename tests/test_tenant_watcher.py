"""Hermetic tenant routing and CodexAsk migration tests."""

import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace

import pytest

from test_review_x_regressions import FakeClient, Process, ROOT


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def tenant(monkeypatch, tmp_path):
    root = tmp_path / "relay"
    for instance in ("alpha", "beta"):
        for leaf in ("xask_queue", "xask_result", "xask_reset", "tool_context", "personas"):
            (root / instance / leaf).mkdir(parents=True)
    home = tmp_path / "codex-home"
    monkeypatch.setenv("JARVIS_RELAY_ROOT", str(root))
    monkeypatch.setenv("JARVIS_WATCHER_INSTANCES", "alpha,beta")
    monkeypatch.setenv("JARVIS_CODEX_HOME", str(home))
    monkeypatch.setenv("JARVIS_RELAY_TOKEN", "own-token")
    monkeypatch.setenv("FOREIGN_TOKEN", "foreign-token")
    monkeypatch.setenv("JARVIS_PERSONA_DIR", str(root / "beta/personas"))
    w = load(ROOT / "codex_ask_watcher.py", "tenant_watcher")
    monkeypatch.setattr(w, "AppServerClient", FakeClient)
    return w, root, home


def test_queues_resets_and_permissions(tenant):
    w, root, _ = tenant
    worker = w.Worker()
    try:
        for instance in ("alpha", "beta"):
            queue = root / instance / "xask_queue"
            result_dir_mode = stat.S_IMODE((root / instance / "xask_result").stat().st_mode)
            item = queue / "same.json"
            item.write_text(json.dumps({"request_id": "same", "instance_id": instance,
                                        "chat_id": "42", "question": "hello"}))
            worker._process_request(item)
            result = root / instance / "xask_result" / "same.json"
            assert json.loads(result.read_text())["done"]
            assert stat.S_IMODE(result.stat().st_mode) == 0o660
            index = root / instance / "xask_result" / "sessions.json"
            assert stat.S_IMODE(index.stat().st_mode) == 0o660
            assert stat.S_IMODE((root / instance / "xask_result").stat().st_mode) == result_dir_mode
            reset = root / instance / "xask_reset" / "reset.json"
            reset.write_text(json.dumps({"instance_id": instance, "chat_id": "42"}))
            worker._process_reset(reset)
            assert not reset.exists()
            assert not json.loads(index.read_text())
        bad = root / "alpha" / "xask_queue" / "foreign.json"
        bad.write_text(json.dumps({"request_id": "foreign", "instance_id": "beta",
                                   "chat_id": "42", "question": "hello"}))
        worker._process_request(bad)
        assert "request instance does not match" in json.loads(
            (root / "alpha" / "xask_result" / "foreign.json").read_text())["answer"]
        assert not (root / "beta" / "xask_result" / "foreign.json").exists()
        foreign_reset = root / "alpha" / "xask_reset" / "foreign.json"
        foreign_reset.write_text(json.dumps({"instance_id": "beta", "chat_id": "42"}))
        worker._process_reset(foreign_reset)
        assert not foreign_reset.exists()
    finally:
        worker.close()


def test_persona_is_scoped_with_safe_fallbacks(tenant):
    w, root, _ = tenant
    alpha = root / "alpha/personas"
    beta = root / "beta/personas"
    (beta / "alpha.md").write_text("Foreign")
    (alpha / "default.md").write_text("Default")
    assert w.load_persona("alpha", "en") == "Default"
    own = alpha / "alpha.md"
    own.write_text("Own")
    assert w.load_persona("alpha", "en") == "Own"
    own.unlink()
    own.symlink_to(beta / "alpha.md")
    assert w.load_persona("alpha", "en") == "Default"
    own.unlink()
    os.mkfifo(own)
    assert w.load_persona("alpha", "en") == "Default"
    own.unlink()
    with open(own, "wb") as out:
        out.truncate(w._PERSONA_READ_CAP + 1)
    assert w.load_persona("alpha", "en") == "Default"
    own.unlink()
    (alpha / "default.md").unlink()
    alpha.rmdir()
    alpha.symlink_to(beta, target_is_directory=True)
    assert w.load_persona("alpha", "en") != "Foreign"


def test_cancel_is_scoped_and_child_env_has_one_token(tenant, monkeypatch):
    w, root, home = tenant
    worker = w.Worker()
    try:
        a = worker._session("alpha", "42")
        b = worker._session("beta", "42")
        assert a.client.kwargs["env"]["CODEX_HOME"] == str(home)
        assert b.client.kwargs["env"]["CODEX_HOME"] == str(home)
        assert "FOREIGN_TOKEN" not in a.client.kwargs["env"]
        assert "foreign-token" not in str(a.client.kwargs["extra_args"])
        assert "JARVIS_RELAY_TOKENS_JSON" not in a.client.kwargs["env"]
        assert str(root / "alpha" / "tool_context") in str(a.client.kwargs["extra_args"])
        assert str(root / "beta" / "tool_context") in str(b.client.kwargs["extra_args"])
        a.active = w.TurnState("same")
        b.active = w.TurnState("same")
        (root / "alpha" / "xask_queue" / "same.cancel").write_text("")
        worker._apply_cancel_markers()
        assert a.active.cancelled and not b.active.cancelled
    finally:
        worker.close()


def test_app_server_popen_receives_tenant_home_and_only_own_token(tenant, monkeypatch):
    import app_server

    w, _, home = tenant
    monkeypatch.setattr(w, "AppServerClient", app_server.AppServerClient)
    captured = []

    def fake_popen(argv, **kwargs):
        captured.append((argv, kwargs["env"]))
        return Process()

    monkeypatch.setattr(app_server.subprocess, "Popen", fake_popen)
    session = w.ChatSession("alpha", "42", w.SessionIndex(w._instance_dir("alpha", "xask_result") / "sessions.json"))
    try:
        session.client.start_if_needed()
        argv, env = captured[0]
        assert env["CODEX_HOME"] == str(home)
        assert env["JARVIS_RELAY_TOKEN"] == "own-token"
        assert "FOREIGN_TOKEN" not in env
        assert "JARVIS_RELAY_TOKENS_JSON" not in env
        assert "foreign-token" not in str(argv)
    finally:
        session.close()


def test_invalid_instance_and_token_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_RELAY_ROOT", str(tmp_path))
    monkeypatch.setenv("JARVIS_CODEX_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("JARVIS_RELAY_TOKEN", "own")
    for value in ("_state", "../alpha", "alpha,alpha", ""):
        monkeypatch.setenv("JARVIS_WATCHER_INSTANCES", value)
        with pytest.raises(ValueError):
            load(ROOT / "codex_ask_watcher.py", "bad_watcher")


def test_migration_rewrites_paths_stored_through_a_symlinked_old_home(monkeypatch, tmp_path):
    migration = load(ROOT / "tools" / "migrate_xask_sessions.py", "xask_migration_link")
    tenant_home = tmp_path / "tenant"
    real = tmp_path / "real" / "codex_home"
    (real / "sessions").mkdir(parents=True)
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    stored = link / "codex_home"
    (real / "sessions" / "rollout-thread-one.jsonl").write_text(
        json.dumps({"cwd": str(stored)}) + "\n")
    db = sqlite3.connect(real / "state_5.sqlite")
    db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT)")
    db.execute("INSERT INTO threads VALUES (?, ?, ?)",
               ("thread-one", str(stored / "sessions" / "rollout-thread-one.jsonl"), str(stored)))
    db.commit()
    db.close()
    state = tmp_path / "state"
    state.mkdir()
    (state / "sessions.json").write_text(json.dumps({"alpha:42": "thread-one"}))
    relay = tmp_path / "relay"
    (relay / "alpha" / "xask_result").mkdir(parents=True)
    (relay / "alpha" / "personas").mkdir()
    monkeypatch.setattr(migration.pwd, "getpwnam", lambda _: SimpleNamespace(
        pw_dir=str(tenant_home), pw_uid=os.getuid(), pw_gid=os.getgid()))
    monkeypatch.setattr(migration.grp, "getgrnam", lambda _: SimpleNamespace(gr_gid=os.getgid()))
    monkeypatch.setattr(migration.os, "chown", lambda *args: None)
    monkeypatch.setattr(migration.os, "geteuid", lambda: 0)
    args = SimpleNamespace(instance="alpha", tenant_id="12345", tenant_home=str(tenant_home),
                           old_codex_home=str(stored), old_state_dir=str(state), relay_root=str(relay),
                           old_cwd=None, new_cwd=None, old_persona_dir=None, execute=True, force=False)
    migration.run(args)
    new_home = tenant_home / ".codex-jarvis"
    assert str(link) not in (new_home / "sessions" / "rollout-thread-one.jsonl").read_text()
    with sqlite3.connect(new_home / "state_5.sqlite") as copied:
        path, cwd = copied.execute("SELECT rollout_path, cwd FROM threads").fetchone()
        assert path.startswith(str(new_home)) and str(link) not in path
        assert str(link) not in cwd


def test_migration_dry_run_copy_and_stale(monkeypatch, tmp_path):
    migration = load(ROOT / "tools" / "migrate_xask_sessions.py", "xask_migration")
    tenant_home = tmp_path / "tenant"
    source = tmp_path / "old"
    (source / "sessions").mkdir(parents=True)
    (source / "sessions" / "rollout-2026-thread-one.jsonl").write_text(
        json.dumps({"cwd": str(source), "text": str(source)}) + "\n")
    db = sqlite3.connect(source / "state_5.sqlite")
    db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, cwd TEXT)")
    db.execute("INSERT INTO threads VALUES (?, ?, ?)",
               ("thread-one", str(source / "sessions" / "rollout-2026-thread-one.jsonl"), str(source)))
    db.commit()
    db.close()
    state = tmp_path / "state"
    state.mkdir()
    (state / "sessions.json").write_text(json.dumps({"alpha:42": "thread-one", "alpha:99": "expired"}))
    relay = tmp_path / "relay"
    (relay / "alpha" / "xask_result").mkdir(parents=True)
    target_personas = relay / "alpha" / "personas"
    target_personas.mkdir()
    old_personas = tmp_path / "old-personas"
    (old_personas / ".lang").mkdir(parents=True)
    (old_personas / "alpha.md").write_text("secret persona")
    (old_personas / ".lang/alpha.json").write_text('{"language":"en"}')
    (old_personas / ".lang/alpha.source.md").write_text("original persona")
    monkeypatch.setattr(migration.pwd, "getpwnam", lambda _: SimpleNamespace(
        pw_dir=str(tenant_home), pw_uid=os.getuid(), pw_gid=os.getgid()))
    monkeypatch.setattr(migration.grp, "getgrnam", lambda _: SimpleNamespace(gr_gid=os.getgid()))
    monkeypatch.setattr(migration.os, "chown", lambda *args: None)
    args = SimpleNamespace(instance="alpha", tenant_id="12345", tenant_home=str(tenant_home),
                           old_codex_home=str(source), old_state_dir=str(state), relay_root=str(relay),
                           old_cwd=None, new_cwd=None, old_persona_dir=str(old_personas), execute=False, force=False)
    migration.run(args)
    assert not tenant_home.exists()
    assert list(target_personas.iterdir()) == []
    args.execute = True
    monkeypatch.setattr(migration.os, "geteuid", lambda: 0)
    migration.run(args)
    new_home = tenant_home / ".codex-jarvis"
    assert str(new_home) in (new_home / "sessions" / "rollout-2026-thread-one.jsonl").read_text()
    with sqlite3.connect(new_home / "state_5.sqlite") as copied:
        assert str(new_home) in copied.execute("SELECT rollout_path FROM threads").fetchone()[0]
        assert copied.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    copied_map = json.loads((relay / "alpha" / "xask_result" / "sessions.json").read_text())
    assert copied_map == {"alpha:42": "thread-one"}
    assert (target_personas / "alpha.md").read_text() == "secret persona"
    assert stat.S_IMODE((target_personas / "alpha.md").stat().st_mode) == 0o660
    assert stat.S_IMODE((target_personas / ".lang").stat().st_mode) == 0o2770
    assert stat.S_IMODE((target_personas / ".lang/alpha.json").stat().st_mode) == 0o660
    with pytest.raises(FileExistsError):
        migration.run(args)
    args.force = True
    migration.run(args)
