"""Testes determinísticos do preparador; rede e IA proibidas, fixtures não são evidência semântica NASA."""
import io
import json
from pathlib import Path
import subprocess
from urllib.error import HTTPError
import pytest
import media_prep as prep
import bench_executor as bench

@pytest.fixture(autouse=True)
def no_network_or_gemini(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('rede/IA não autorizada nos testes')
    monkeypatch.setattr(prep, 'urlopen', forbidden)
    monkeypatch.setattr(bench.lab.Gemini, 'call', forbidden)

@pytest.fixture(scope='module')
def videos(tmp_path_factory):
    root = tmp_path_factory.mktemp('prep_videos')
    for name, size in [('good', '1280x720'), ('small', '640x360')]:
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', f'testsrc2=s={size}:r=24:d=0.5',
                        '-threads', '2', '-c:v', 'libx264', str(root / (name + '.mp4'))], check=True, timeout=60)
    return root

def spec_for(path):
    return {'file': 'sample.mp4', 'bytes': path.stat().st_size, 'sha256': prep.sha256(path)}

def forbid_download(*args):
    raise AssertionError('arquivo válido não deve ser baixado')

def test_valid_existing_is_reused(videos, tmp_path, monkeypatch):
    src = videos / 'good.mp4'; spec = spec_for(src)
    dest = tmp_path / spec['file']; dest.write_bytes(src.read_bytes())
    before = dest.stat().st_mtime_ns
    monkeypatch.setattr(prep, 'download', forbid_download)
    r = prep.prepare_one('test', spec, tmp_path)
    assert r['method'] == 'reused_local' and r['full_decode_ok'] and r['width'] == 1280 and r['height'] == 720
    assert not r['gemini_called'] and dest.stat().st_mtime_ns == before
    assert json.loads(dest.with_suffix('.prepared.json').read_text())['sha256'] == spec['sha256']

def test_missing_is_not_a_decision(tmp_path):
    with pytest.raises(prep.MediaError, match='media_missing'):
        prep.fingerprint(tmp_path / 'missing.mp4', prep.MEDIA['nasa_lettuce'])
    r = bench.run_all('offline', mdir=tmp_path, out_dir=tmp_path, scenarios=bench.NASA_SCENARIOS)
    assert r['summary']['not_executed'] == 2 and r['summary']['passed'] == r['summary']['failed'] == 0
    assert all(x['preparation_required'] == prep.INSTRUCTION and x['obtained'] is None for x in r['scenarios'])

def test_hash_divergent_existing_is_not_overwritten(videos, tmp_path, monkeypatch):
    spec = spec_for(videos / 'good.mp4'); dest = tmp_path / spec['file']
    data = bytearray((videos / 'good.mp4').read_bytes()); data[-1] ^= 1; dest.write_bytes(data)
    monkeypatch.setattr(prep, 'download', forbid_download)
    with pytest.raises(prep.MediaError, match='hash_mismatch'):
        prep.prepare_one('test', spec, tmp_path)
    assert dest.read_bytes() == data and not dest.with_suffix('.prepared.json').exists()

def test_incomplete_download_never_published(videos, tmp_path, monkeypatch):
    spec = spec_for(videos / 'good.mp4')
    monkeypatch.setattr(prep, 'download', lambda url, path, size: path.write_bytes(b'incomplete'))
    with pytest.raises(prep.MediaError, match='size_mismatch'):
        prep.prepare_one('test', spec, tmp_path, tmp_path / 'absent')
    assert not (tmp_path / spec['file']).exists() and not list(tmp_path.glob('*.part'))

def test_corrupt_mp4_with_matching_test_hash_is_rejected(tmp_path):
    p = tmp_path / 'broken.mp4'; p.write_bytes(b'not an mp4 at all')
    with pytest.raises(subprocess.CalledProcessError):
        prep.validate(p, spec_for(p))

def test_truncated_mp4_is_rejected(videos, tmp_path):
    p = tmp_path / 'cut.mp4'; p.write_bytes((videos / 'good.mp4').read_bytes()[:100])
    with pytest.raises(subprocess.CalledProcessError):
        prep.validate(p, spec_for(p))

def test_low_resolution_is_rejected(videos):
    p = videos / 'small.mp4'
    with pytest.raises(prep.MediaError, match='below_720p'):
        prep.validate(p, spec_for(p))

def test_preserved_copy_avoids_network(videos, tmp_path, monkeypatch):
    spec = spec_for(videos / 'good.mp4'); old = tmp_path / 'old'; old.mkdir()
    (old / spec['file']).write_bytes((videos / 'good.mp4').read_bytes())
    monkeypatch.setattr(prep, 'download', forbid_download)
    r = prep.prepare_one('test', spec, tmp_path / 'new', old)
    assert r['method'] == 'recovered_local' and r['sha256'] == spec['sha256']

def test_successful_download_validates_before_publication(videos, tmp_path, monkeypatch):
    src = videos / 'good.mp4'; spec = spec_for(src); calls = []
    def fake_download(url, path, size):
        calls.append(url); assert not (tmp_path / spec['file']).exists(); path.write_bytes(src.read_bytes())
    monkeypatch.setattr(prep, 'download', fake_download)
    r = prep.prepare_one('test', spec, tmp_path, tmp_path / 'absent')
    assert calls == [prep.BASE + spec['file']] and r['method'] == 'downloaded_http' and r['full_decode_ok']

def test_http_failure_is_reported_without_publication(tmp_path, monkeypatch):
    monkeypatch.setattr(prep, 'MEDIA', {'test': {'file': 'sample.mp4', 'bytes': 3, 'sha256': 'x'}})
    def fail(*args, **kwargs):
        raise HTTPError(prep.BASE, 503, 'unavailable', {}, None)
    monkeypatch.setattr(prep, 'urlopen', fail)
    r = prep.prepare(tmp_path, tmp_path / 'absent')
    assert r['media'][0]['status'] == 'error' and '503' in r['media'][0]['error']
    assert not r['gemini_called'] and not (tmp_path / 'sample.mp4').exists() and not list(tmp_path.glob('*.part'))

class Response(io.BytesIO):
    status = 200
    headers = {}

@pytest.mark.parametrize('body,size,message', [(b'a', 2, 'download_incomplete'), (b'abc', 2, 'download_oversize')])
def test_http_stream_bounds(body, size, message, tmp_path, monkeypatch):
    monkeypatch.setattr(prep, 'urlopen', lambda *a, **k: Response(body))
    with pytest.raises(prep.MediaError, match=message):
        prep.download(prep.BASE + 'sample.mp4', tmp_path / 'a.part', size)

def test_full_decode_error_is_not_accepted(videos, monkeypatch):
    real = prep.subprocess.run
    def fail_decode(cmd, **kwargs):
        if cmd[0] == 'ffmpeg': raise subprocess.CalledProcessError(1, cmd, stderr='corrupt packet')
        return real(cmd, **kwargs)
    monkeypatch.setattr(prep.subprocess, 'run', fail_decode)
    with pytest.raises(subprocess.CalledProcessError):
        prep.validate(videos / 'good.mp4', spec_for(videos / 'good.mp4'))

def test_catalog_hashes_match_prior_validation_and_production_isolated():
    root = Path(__file__).parent
    rows = json.loads((root / 'results/nasa_media_validation.json').read_text())
    for key, s in prep.MEDIA.items():
        old = next(r for r in rows if Path(r['file']).name == s['file'])
        assert s['sha256'] == old['sha256'] and s['bytes'] == old['bytes']
        assert prep.BASE + s['file'] == bench.NASA_MEDIA[key]['source']
    assert len(bench.SCENARIOS) == 11 and all(not s['reference']['human_verified'] for s in bench.NASA_SCENARIOS)
    # Só laboratório importa preparador; nenhum módulo de produção recebe dependência nova.
    assert all('import media_prep' not in p.read_text() for p in root.parent.glob('*.py'))
    assert '/media/' in (root / '.gitignore').read_text()

def test_executor_refuses_divergent_nasa_media(tmp_path, monkeypatch):
    spec = dict(prep.MEDIA['nasa_water_paddles'], bytes=3, sha256=prep.hashlib.sha256(b'abc').hexdigest())
    monkeypatch.setitem(prep.MEDIA, 'nasa_water_paddles', spec)
    (tmp_path / spec['file']).write_bytes(b'xyz')
    rec = bench.media_record('nasa_water_paddles', tmp_path)
    assert rec['present'] and not rec['readable'] and 'hash_mismatch' in rec['error']
    assert rec['preparation_required'] == prep.INSTRUCTION

def test_http_length_mismatch_is_rejected(tmp_path, monkeypatch):
    class WrongLength(Response):
        headers = {'Content-Length': '1'}
    monkeypatch.setattr(prep, 'urlopen', lambda *a, **k: WrongLength(b'a'))
    with pytest.raises(prep.MediaError, match='http_length_mismatch'):
        prep.download(prep.BASE + 'sample.mp4', tmp_path / 'a.part', 2)
    assert not (tmp_path / 'a.part').exists()
