"""Hermetic live-progress privacy checks for the Codex worker."""

import builtins
import os
import importlib.util
import pytest
from pathlib import Path

from test_review_x_regressions import ROOT, load_worker


def _renderer():
    candidates = []
    base = os.environ.get("TELEGRAM_AI_CORE_DIR")
    if base:
        candidates.append(Path(base) / "tool_render.py")
    candidates.append(ROOT.parent / "telegram-ai-core" / "tool_render.py")
    path = next((c for c in candidates if c.is_file()), None)
    if path is None:
        pytest.skip("telegram-ai-core checkout not found (set TELEGRAM_AI_CORE_DIR)")
    spec = importlib.util.spec_from_file_location("test_core_tool_render", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mcp_and_dynamic_calls_hide_private_text(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, "tool_render", _renderer())
    for kind in ("mcp_tool_call", "dynamic_tool_call"):
        item = {"type": kind, "server": "telegram_actions", "tool": "read_history",
                "arguments": {"chat": "Family", "count": 2},
                "result": {"content": [{"type": "text", "text": "[id=1, 08.12 10:51, name=Alex]: SECRET_MESSAGE"}]},
                "contentItems": [{"type": "text", "text": "[id=1, 08.12 10:51, name=Alex]: SECRET_MESSAGE"}]}
        label, content = watcher._item_label(item, "ru")
        blocks = watcher._item_result_blocks(item, "ru")
        assert label == "📜 Чтение истории" and "текст скрыт 🔒" in content
        assert "Family" in content
        assert "SECRET_MESSAGE" not in str(blocks)
        assert blocks[0][0].startswith("✅ прочитано")


def test_command_and_image_display():
    watcher = load_worker()
    for command, shown in (("/usr/bin/zsh -lc 'pwd && ls'", "pwd && ls"),
                           ("/bin/zsh -lc \"pwd\"", "pwd"),
                           ("bash -lc 'pwd'", "pwd"), ("sh -c 'pwd'", "pwd"),
                           ("pwd", "pwd"), ("/usr/bin/zsh -lc pwd", "pwd"), ("sh -c 'can\'t'", "sh -c 'can\'t'")):
        assert watcher._item_label({"type": "command_execution", "command": command}) == ("🔧 Bash", shown)
    path = "/var/lib/telegram-ai/relay/test/uploads/" + "a" * 32 + "_photo_175625.jpg"
    assert watcher._item_label({"type": "image_view", "path": path})[1] == "photo_175625.jpg"


def test_missing_renderer_keeps_legacy_mcp_path(monkeypatch, tmp_path):
    real_import = builtins.__import__

    def missing(name, *args, **kwargs):
        if name == "tool_render":
            raise ImportError("old installation")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", missing)
    monkeypatch.setenv("CODEX_JARVIS_XASK_QUEUE", str(tmp_path / "queue"))
    monkeypatch.setenv("CODEX_JARVIS_XASK_RESULT", str(tmp_path / "result"))
    watcher = load_worker()
    assert watcher.tool_render is None
    item = {"type": "mcp_tool_call", "server": "telegram_actions", "tool": "read_history",
            "arguments": {"count": 2}, "result": {"content": [{"text": "legacy"}]}}
    assert watcher._item_label(item)[0] == "🔧 telegram_actions.read_history"
    assert "count" in watcher._item_label(item)[1]
    assert "legacy" in str(watcher._item_result_blocks(item))


def test_legacy_environment_switch(monkeypatch):
    monkeypatch.setenv('JARVIS_TOOL_RENDER','legacy')
    assert load_worker().tool_render is None


def test_web_search_started_and_completed(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, 'tool_render', _renderer())
    state = watcher.TurnState('request', language='ru')
    state.current_item = {'type':'web_search', 'query':'', 'action':{'type':'other'}}
    started = state._progress_value()
    assert '<b>🌐 Поиск в интернете</b>' in started and '⏳ Ищу…' in started
    assert '<blockquote>' not in started
    state.current_item = {'type':'web_search', 'query':'capybara', 'results':[
        {'type':'text_result','title':'Capybara','url':'https://www.example.org/a','snippet':'private snippet'}]}
    completed = state._progress_value()
    assert '✅ найдено 1 источник' in completed
    assert '<a href="https://www.example.org/a">Capybara</a> · example.org' in completed
    assert 'private snippet' not in completed


def test_unchanged_tool_results_keep_output_and_mask_secrets(monkeypatch):
    watcher=load_worker(); monkeypatch.setattr(watcher,'tool_render',_renderer())
    for name in ('Bash','WebFetch'):
        for kind in ('mcp_tool_call','dynamic_tool_call'):
            item={'type':kind,'tool':name,'arguments':{},'result':{'content':[{'text':'sk-abcdefghijklmnopqrstuvwxyz'}]},'contentItems':[{'text':'sk-abcdefghijklmnopqrstuvwxyz'}]}
            blocks=watcher._item_result_blocks(item,'ru')
            assert blocks and 'готово' not in str(blocks)
            assert 'sk-abcdefghijklmnopqrstuvwxyz' not in str(blocks)


def test_internal_result_is_suppressed(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, "tool_render", _renderer())
    for kind in ("mcp_tool_call", "dynamic_tool_call"):
        item = {"type": kind, "tool": "read_history",
                "result": {"content": [{"text": "[INTERNAL_TOOL_RESULT] private"}]},
                "contentItems": [{"text": "[INTERNAL_TOOL_RESULT] private"}]}
        assert watcher._item_result_blocks(item) == []


def test_progress_uses_plain_call_and_private_result(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, "tool_render", _renderer())
    state = watcher.TurnState("request", language="ru")
    state.current_item = {"type": "mcp_tool_call", "tool": "read_history",
                          "arguments": {"chat": "Family", "count": 1},
                          "result": {"content": [{"text": "[id=1, 08.12 10:51, name=Alex]: SECRET_MESSAGE"}]}}
    shown = state._progress_value()
    assert "<b>📜 Чтение истории</b>" in shown and "текст скрыт 🔒" in shown
    assert "<pre>1 сообщений</pre>" not in shown
    assert "Family" in shown and "SECRET_MESSAGE" not in shown


def test_server_name_participates_in_privacy_rules(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, "tool_render", _renderer())
    item = {"type": "mcp_tool_call", "server": "memory", "tool": "search",
            "arguments": {"q": "SECRET_ARG"},
            "result": {"content": [{"type": "text", "text": "SECRET_RESULT"}]}}
    label, content = watcher._item_label(item, "ru")
    blocks = watcher._item_result_blocks(item, "ru")
    assert "SECRET_ARG" not in str((label, content))
    assert "SECRET_RESULT" not in str(blocks)
    assert blocks[0][0].startswith("✅ готово")


def test_structured_reasoning_and_dict_filechange(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, 'tool_render', _renderer())
    state = watcher.TurnState('request', language='ru')
    token = 'sk-abcdefghijklmnopqrstuvwxyz'
    state.add_notification('item/reasoning/textDelta', {'delta':'thinking '+token})
    assert token not in state._progress_value()
    state.add_notification('item/started', {'item': {'type':'fileChange','changes': {'a.py': {'unified_diff':'@@ -1 +1 @@\n-old\n+new'}}}})
    shown = state._progress_value()
    assert 'a.py' in shown and 'language-diff' in shown
    assert token not in str(state.reasoning) and '***' in str(state.reasoning)


def test_register_trigger_quote(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, 'tool_render', _renderer())
    item = {'type':'mcp_tool_call','server':'telegram_actions','tool':'register_trigger',
            'arguments':{'specs':{'kind':'keyword','value':'кошка','action':'reply','reply_text':'мяу'}}}
    label, content = watcher._item_label(item, 'ru')
    assert label == '⚙️ Создание триггера'
    assert 'Вид: слово' in content and 'Условие: «кошка»' in content
    assert 'Действие: ответить' in content


def test_web_search_started_shows_running_not_done(monkeypatch):
    watcher = load_worker()
    monkeypatch.setattr(watcher, "tool_render", _renderer())
    started = {"type": "web_search", "query": "", "action": {"type": "other"}, "results": None}
    label, html = watcher._item_label(started, "ru")
    assert "⏳" in html and "готово" not in html
    completed = {"type": "web_search", "query": "q", "action": {"type": "search"}, "_completed": True,
                 "results": [{"type": "text_result", "title": "T", "url": "https://e.org/a", "domain": "e.org"}]}
    label, html = watcher._item_label(completed, "ru")
    assert "найдено 1 источник" in html and '<a href="https://e.org/a">T</a>' in html
    completed_without_results = {"type": "web_search", "query": "q", "_completed": True, "results": None}
    label, html = watcher._item_label(completed_without_results, "ru")
    assert "готово" in html and "⏳" not in html


def test_mcp_history_current_and_foreign(monkeypatch):
    watcher=load_worker(); monkeypatch.setattr(watcher,'tool_render',_renderer())
    row='[id=1, 08.12 10:51, name=Alex]: sample message'
    for chat,visible in [('this',True),('Family',False)]:
        item={'type':'mcp_tool_call','server':'telegram_actions','tool':'read_history',
              'arguments':{'chat':chat},'result':{'content':[{'type':'text','text':row}]}}
        shown=watcher._item_label(item,'ru')[1]
        assert ('sample message' in shown) == visible
        assert '10:51 · Alex' in shown
        if not visible: assert 'текст скрыт 🔒' in shown
