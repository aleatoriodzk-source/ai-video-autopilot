"""Safety regression tests; no network, downloads, TTS or AI calls."""
from pathlib import Path
from types import SimpleNamespace

import pytest
import visuals
from agent import Runner as AgentRunner, STEPS
from visual_checkpoint import SceneCheckpoint, SelectionRunner
from test_visual_workers import Runner, context


def forbidden(*args, **kwargs):
    pytest.fail('Network/AI or later step must not run')


@pytest.mark.parametrize('title', ['Tobey Maguire Spider-Man train scene', 'Other candidate'])
def test_title_only_produces_pending_candidate(tmp_path, monkeypatch, title):
    runner = Runner()
    runner.cfg = {**runner.cfg, 'youtube_clips': True}
    ctx = context(tmp_path, 1)
    ctx['prod']['settings'] = {'video_only': True}
    def candidate(*args):
        args[4].write_bytes(b'candidate')
        return {'id': 'clip', 'page': 'https://example.invalid/clip', 'channel': 'channel',
                'title': title, 'selection': {'visual_verified': True}}
    monkeypatch.setattr(visuals, 'youtube_clip', candidate)
    monkeypatch.setattr(visuals, '_video_ok', lambda path: True)
    monkeypatch.setattr(visuals, 'vision_ok', forbidden)
    monkeypatch.setattr(visuals, 'pick_web_image', forbidden)
    result = visuals._web_pick(runner, {}, 'Tobey Maguire Spider-Man train', tmp_path,
                               ctx['scenes'][0], ctx['prod'], [], 4, set())
    assert result['selection']['visual_verified'] is False
    assert runner.api.assets[0]['meta']['selection']['review_status'] == 'pending'


@pytest.mark.parametrize('trust', [0, 2, 20])
def test_master_history_cannot_approve(tmp_path, monkeypatch, trust):
    source = tmp_path / 'master.mp4'
    master = {'path': source, 'shots': [(0, 10)], 'used': set(), 'vid': 'clip',
              'trust': {str(source): trust}}
    monkeypatch.setattr(visuals, '_subprocess', lambda args, **kw: Path(args[-1]).write_bytes(b'v' * 24000))
    monkeypatch.setattr(visuals, 'vision_ok', forbidden)
    result = visuals._master_clip(Runner(), {}, master, {'idx': 0, 'narration': 'train'}, tmp_path / 'vid.mp4', {})
    assert result['selection']['visual_verified'] is False
    assert result['selection']['review_status'] == 'pending'
    assert master['trust'][str(source)] == trust


def test_candidate_remains_pending_after_publication_and_resume(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    cp = SceneCheckpoint(ctx, ctx['scenes'][0], lambda path: True)
    video = cp.stage / 'vid_000.mp4'
    video.write_bytes(b'local test candidate')
    SelectionRunner(runner, cp).api.call('create_asset', asset={'kind': 'video', 'local_path': str(video),
        'meta': {'selection': {'visual_verified': True, 'reason': 'metadata'}}})
    cp.capture(video, asset_id=cp.record['asset_id'])
    assert cp.record['asset']['meta']['selection']['visual_verified'] is False
    final = cp.finish(runner, {}, video)
    assert ctx['scenes'][0]['status'] == 'needs_review'
    fresh = SceneCheckpoint(ctx, ctx['scenes'][0], lambda path: True)
    assert fresh.recover([]) == final
    fresh.finish(runner, {}, final)
    assert runner.api.scenes['s0']['status'] == 'needs_review'
    monkeypatch.setattr(visuals, '_video_ok', lambda path: True)
    monkeypatch.setattr(visuals, '_web_pick', forbidden)
    with pytest.raises(visuals.media.MediaError, match='revisão visual humana'):
        visuals.pick_visuals(runner, {}, ctx)
    assert len(runner.api.assets) == 1


def test_legacy_unverified_video_is_not_promoted(tmp_path):
    ctx, runner = context(tmp_path, 1), Runner()
    video = tmp_path / 'vid_000.mp4'
    video.write_bytes(b'legacy')
    ctx['scenes'][0].update(asset_id='old', status='visual_ok')
    cp = SceneCheckpoint(ctx, ctx['scenes'][0], lambda path: True)
    path = cp.recover([{'id': 'old', 'kind': 'video', 'local_path': str(video)}])
    cp.finish(runner, {}, path)
    assert ctx['scenes'][0]['status'] == 'needs_review'


@pytest.mark.parametrize('settings', [{'video_only': True}, {'media_rule': 'video_only'}])
def test_video_only_forbids_manual_photo(tmp_path, monkeypatch, settings):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx['prod']['settings'] = {**settings, 'scene_media': {'0': 'manual.jpg'}}
    monkeypatch.setattr(visuals, '_download', forbidden)
    monkeypatch.setattr(visuals, '_web_pick', forbidden)
    with pytest.raises(visuals.media.MediaError, match='revisão'):
        visuals.pick_visuals(runner, {}, ctx)
    assert runner.api.assets == []
    assert ctx['scenes'][0]['status'] == 'needs_review'


def test_video_only_blocks_search_photo_fallback(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx['prod']['settings'] = {'video_only': True}
    monkeypatch.setattr(visuals, 'pick_web_image', forbidden)
    assert visuals._web_pick(runner, {}, 'train', tmp_path, ctx['scenes'][0], ctx['prod'], [], 4, set()) is None


def test_pilot_never_calls_vision_even_when_personal_config_enables_it(tmp_path):
    runner = Runner()
    runner.cfg = {'check_images': True, 'cloud_vision_videos': True}
    runner.api.call = forbidden
    assert visuals.vision_ok(runner, {'payload': {'pilot_mode': True}}, tmp_path / 'clip.mp4', {}, {}) is False


class Panel:
    def call(self, action, **kw):
        if action == 'heartbeat':
            return {'settings': {'export': {'resolution': '720p'}}}
        forbidden(action)


@pytest.mark.parametrize('outcome', ['success', 'failure', 'resume', 'invalid'])
def test_stop_after_visuals_preserves_review_and_diagnostics(tmp_path, monkeypatch, outcome):
    runner = AgentRunner(Panel(), {'work_dir': str(tmp_path)})
    calls, updates, logs = [], [], []
    monkeypatch.setattr(runner, 'update', lambda job, **patch: (updates.append(patch), job.update(patch)))
    monkeypatch.setattr(runner, 'log', lambda job, msg, *args, **kw: logs.append(str(msg)))
    for step in STEPS:
        monkeypatch.setattr(runner, 'step_' + step, forbidden)
    def visual(job, ctx):
        calls.append('visuals')
        if outcome == 'failure':
            raise visuals.media.MediaError('scene 2 download diagnostic')
    monkeypatch.setattr(runner, 'step_visuals', visual)
    done = list(STEPS[:4])
    if outcome == 'resume':
        done.append('visuals')
    if outcome == 'invalid':
        done.remove('narration')
    job = {'id': 'test', 'completed_steps': done, 'payload': {'pilot_mode': True, 'stop_after': 'visuals'}}
    bundle = {'production': {'id': 'test', 'aspect': '16:9', 'mode': 'automatic', 'settings': {}}, 'scenes': []}
    if outcome == 'invalid':
        with pytest.raises(visuals.media.MediaError, match='previamente concluídas'):
            runner.production(job, bundle)
        assert not calls
        return
    runner.production(job, bundle)
    assert updates[-1]['status'] == 'awaiting_review'
    assert calls == ([] if outcome == 'resume' else ['visuals'])
    if outcome == 'failure':
        assert updates[-1]['error'] == 'scene 2 download diagnostic'
        assert 'visuals' not in job['completed_steps']
        assert 'scene 2 download diagnostic' in logs


def test_outer_pilot_failure_is_not_requeued(tmp_path, monkeypatch):
    patches = []
    api = SimpleNamespace(call=lambda action, **kw: patches.append(kw['patch']))
    runner = AgentRunner(api, {})
    monkeypatch.setattr(runner, 'load_cookies', lambda: None)
    monkeypatch.setattr(runner, 'log', lambda *a, **kw: None)
    def fail(*args):
        raise RuntimeError('setup diagnostic')
    monkeypatch.setattr(runner, 'production', fail)
    runner.run({'id': 'test', 'type': 'production', 'payload': {'pilot_mode': True, 'stop_after': 'visuals'}}, {})
    assert patches[-1]['status'] == 'awaiting_review'
    assert 'setup diagnostic' in patches[-1]['error']
    assert 'retry_at' not in patches[-1]['payload']


def test_video_only_recovery_rejects_published_photo(tmp_path, monkeypatch):
    from PIL import Image
    ctx, runner = context(tmp_path, 1), Runner()
    ctx['prod']['settings'] = {'video_only': True}
    image = tmp_path / 'img_000.jpg'
    Image.new('RGB', (960, 720), 'gray').save(image)
    ctx['scenes'][0].update(asset_id='old-photo', status='visual_ok')
    ctx['assets'] = [{'id': 'old-photo', 'kind': 'image', 'source': 'web', 'local_path': str(image)}]
    monkeypatch.setattr(visuals, '_web_pick', lambda *a: None)
    monkeypatch.setattr(visuals, '_download', forbidden)
    with pytest.raises(visuals.media.MediaError, match='revisão'):
        visuals.pick_visuals(runner, {}, ctx)
    assert ctx['scenes'][0]['status'] == 'needs_review'
    assert runner.api.assets == []


def test_video_only_plan_forbids_all_photo_sources(tmp_path, monkeypatch):
    ctx, runner = context(tmp_path, 1), Runner()
    ctx['prod']['settings'] = {}
    ctx['production_plan'] = {'direction': {'media_rule': {'value': 'video_only'}}, 'scenes': []}
    ctx['settings']['visuals']['prefer'] = ['ai_image', 'web', 'openverse']
    ctx['settings']['ai']['allow_ai_images'] = True
    monkeypatch.setattr(visuals, '_web_pick', lambda *a: None)
    monkeypatch.setattr(visuals, 'pick_web_image', forbidden)
    monkeypatch.setattr(visuals, '_open_pick', forbidden)
    with pytest.raises(visuals.media.MediaError, match='revisão'):
        visuals.pick_visuals(runner, {'payload': {'pilot_mode': True}}, ctx)
    assert runner.api.assets == []
