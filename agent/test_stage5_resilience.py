"""Partial-failure orchestration tests. No external services or production jobs."""
import pytest
import visuals
from agent import Runner, STEPS, Paused
from test_stage5_review import Panel, forbidden
from test_visual_workers import context, Runner as VisualRunner
from PIL import Image


@pytest.mark.parametrize('outcome', ['error', 'silent_pending', 'resume'])
def test_automatic_partial_failure_stops_before_later_steps(tmp_path, monkeypatch, outcome):
    runner = Runner(Panel(), {'work_dir': str(tmp_path)})
    updates, calls = [], []
    monkeypatch.setattr(runner, 'log', lambda *a, **k: None)
    monkeypatch.setattr(runner, 'update', lambda job, **patch: (updates.append(patch), job.update(patch)))
    for step in STEPS:
        monkeypatch.setattr(runner, 'step_' + step, forbidden)
    scenes = [{'idx': 0, 'status': 'visual_ok', 'asset_id': 'good'},
              {'idx': 1, 'status': 'needs_review', 'asset_id': None}]
    def visual(job, ctx):
        calls.append('visuals')
        if outcome != 'silent_pending':
            raise visuals.media.MediaError('cena 2: tentativas esgotadas')
    monkeypatch.setattr(runner, 'step_visuals', visual)
    done = list(STEPS[:4]) + (list(STEPS[4:]) if outcome == 'resume' else [])
    job = {'id': 'test', 'completed_steps': done, 'payload': {}}
    runner.production(job, {'production': {'id': 'test', 'aspect': '16:9', 'mode': 'automatic', 'settings': {}}, 'scenes': scenes})
    assert calls == ['visuals']
    assert updates[-1]['status'] == 'awaiting_review'
    assert job['completed_steps'] == list(STEPS[:4])
    assert 'cena 2' in updates[-1]['error'] or 'sem mídia' in updates[-1]['error']
    assert scenes[0] == {'idx': 0, 'status': 'visual_ok', 'asset_id': 'good'}


def test_backend_review_response_stops_agent_before_ffmpeg():
    class Api:
        def call(self, *a, **kw):
            return {'job': {'status': 'awaiting_review'}}
    with pytest.raises(Paused):
        Runner(Api(), {}).update({'id': 'test'}, status='rendering')


def test_resume_preserves_approved_scenes_and_only_searches_failed(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 3), VisualRunner()
    attempts = []
    runner.cfg = {**runner.cfg, 'visual_workers': 1}
    def pick(runner, job, query, work, sc, prod, *a):
        attempts.append(sc['idx'])
        if sc['idx'] == 1 and attempts.count(1) == 1:
            return None
        out = work / f"img_{sc['idx']:03d}.jpg"
        Image.new('RGB', (960, 720), 'gray').save(out)
        aid = runner.api.call('create_asset', asset={'kind': 'image', 'source': 'web', 'local_path': str(out)})['id']
        return {'id': aid, 'key': str(sc['idx'])}
    monkeypatch.setattr(visuals, '_web_pick', pick)
    monkeypatch.setattr(visuals, 'pick_web_image', pick)
    with pytest.raises(visuals.media.MediaError):
        visuals.pick_visuals(runner, {'id': 'test'}, ctx)
    good = [dict(ctx['scenes'][i]) for i in (0, 2)]
    assert ctx['scenes'][1]['asset_id'] is None
    assert attempts == [0, 1, 2]
    visuals.pick_visuals(runner, {'id': 'test'}, ctx)
    assert attempts == [0, 1, 2, 1]
    assert len(runner.api.assets) == 3
    assert [ctx['scenes'][i] for i in (0, 2)] == good
    assert all(sc['status'] == 'visual_ok' for sc in ctx['scenes'])


def test_review_publication_failure_preserves_diagnostic(tmp_path):
    ctx, runner = context(tmp_path, 1), VisualRunner()
    class BrokenApi:
        def call(self, *a, **k):
            raise RuntimeError('panel unavailable')
    runner.api = BrokenApi()
    cp = visuals.SceneCheckpoint(ctx, ctx['scenes'][0], lambda p: False)
    with pytest.raises(visuals.media.MediaError, match='download failed'):
        visuals.fill_failed_scenes(runner, {'id': 'test'}, ctx['prod'], ctx, {'s0': cp}, {}, [(0, 'download failed')])
    assert ctx['scenes'][0]['status'] == 'needs_review'
    assert ctx['scenes'][0]['asset_id'] is None
    assert cp.record['error'] == 'download failed'
