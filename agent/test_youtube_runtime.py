import json
from pathlib import Path
import pytest
import youtube_runtime as runtime


def test_restart_does_not_install_again(tmp_path, monkeypatch):
    store = tmp_path / '.youtube-runtime'
    store.mkdir()
    (store / 'active.json').write_text(json.dumps({'directory': 'ready'}))
    monkeypatch.setattr(runtime, 'health', lambda p: True)
    monkeypatch.setattr(runtime, 'run', lambda *a: pytest.fail('restart attempted installation'))
    assert runtime.prepare(tmp_path) == store / 'ready'


def test_failed_update_preserves_previous_pointer(tmp_path, monkeypatch):
    store = tmp_path / '.youtube-runtime'
    store.mkdir()
    pointer = store / 'active.json'
    original = json.dumps({'directory': 'old', 'version': 'old'})
    pointer.write_text(original)
    monkeypatch.setattr(runtime, 'health', lambda p: False)
    def fail(args, *a):
        if 'venv' in args:
            raise RuntimeError('network or installer failure')
        return 'old'
    monkeypatch.setattr(runtime, 'run', fail)
    with pytest.raises(RuntimeError, match='anterior preservado'):
        runtime.prepare(tmp_path)
    assert pointer.read_text() == original
    assert json.loads((store / 'updates.jsonl').read_text())['result'] == 'failed_previous_preserved'


def test_command_uses_explicit_isolated_python_and_deno(tmp_path):
    cmd = runtime.command(tmp_path)
    assert cmd[:3] == [str(runtime.python_at(tmp_path)), '-m', 'yt_dlp']
    assert cmd[-1].startswith('deno:') and str(tmp_path) in cmd[-1]