"""Preparação NASA separada do Diretor; HTTP direto, sem IA e sem imports da produção.
Os hashes são os arquivos medidos em results/nasa_media_validation.json, não novos gabaritos.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import Request, urlopen

BASE = 'https://archive.org/download/NASA-Ultra-High-Definition/'
MEDIA = {
    'nasa_water_paddles': {'file': 'Hydrophobic_Paddles_H264_YouTube_720p_HD.mp4', 'bytes': 114130656,
                          'sha256': 'ea821aeb6327b640357f94e6a4bbebef1608415cac4efbc45698777c692a50d1'},
    'nasa_lettuce': {'file': 'Red_Lettuce720P.mp4', 'bytes': 70071028,
                     'sha256': '893ff20f146f58e9265e3dc38e3ebf4574dc5d2936c41cab587677eb0c7c7c6d'},
}
ROOT = Path(__file__).resolve().parent
INSTRUCTION = 'Preparação necessária: python agent/lab/media_prep.py (operação separada; não chama Gemini).'

class MediaError(ValueError):
    pass

def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def fingerprint(path, spec):
    path = Path(path)
    if not path.is_file():
        raise MediaError('media_missing')
    size = path.stat().st_size
    if size != spec['bytes']:
        raise MediaError(f'size_mismatch: {size} != {spec["bytes"]}')
    digest = sha256(path)
    if digest != spec['sha256']:
        raise MediaError(f'hash_mismatch: {digest}')
    return {'bytes': size, 'sha256': digest}

def technical(path):
    p = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)],
                       capture_output=True, text=True, timeout=60, check=True)
    data = json.loads(p.stdout)
    if 'mp4' not in data.get('format', {}).get('format_name', '').split(','):
        raise MediaError('not_mp4')
    videos = [s for s in data['streams'] if s['codec_type'] == 'video']
    if not videos:
        raise MediaError('no_video')
    v = videos[0]
    width, height = int(v['width']), int(v['height'])
    if width < 1280 or height < 720:
        raise MediaError(f'below_720p: {width}x{height}')
    duration = float(data['format']['duration'])
    rate = v['avg_frame_rate']; a, b = map(float, rate.split('/'))
    fps = a / b if b else 0
    if not math.isfinite(duration) or duration <= 0 or not math.isfinite(fps) or fps <= 0:
        raise MediaError('invalid_duration_or_fps')
    # Decodificação integral, não apenas leitura do cabeçalho.
    subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-threads', '2', '-i', str(path),
                    '-map', '0:v:0', '-map', '0:a?', '-threads', '2', '-f', 'null', '-'],
                   capture_output=True, text=True, timeout=600, check=True)
    return {'width': width, 'height': height, 'fps': fps, 'fps_fraction': rate,
            'duration_s': duration, 'codec': v['codec_name'], 'format': data['format']['format_name'],
            'full_decode_ok': True}

def validate(path, spec):
    return {**fingerprint(path, spec), **technical(path)}

def download(url, path, expected_size):
    # Sem retries, outros provedores ou rotação. Limite de tamanho e de tempo total.
    start = time.monotonic()
    with urlopen(Request(url, headers={'User-Agent': 'SceneDirectorLab-NASA/1.0'}), timeout=30) as response:
        if response.status != 200:
            raise MediaError(f'http_status: {response.status}')
        length = response.headers.get('Content-Length')
        if length is not None and int(length) != expected_size:
            raise MediaError('http_length_mismatch')
        size = 0
        with Path(path).open('wb') as out:
            while True:
                if time.monotonic() - start > 600:
                    raise MediaError('download_timeout')
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > expected_size:
                    raise MediaError('download_oversize')
                out.write(chunk)
            out.flush(); os.fsync(out.fileno())
        if size != expected_size:
            raise MediaError('download_incomplete')

def atomic_json(path, data):
    path = Path(path)
    fd, temp = tempfile.mkstemp(prefix=path.name + '.', suffix='.part', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2); f.flush(); os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)

def prepare_one(key, spec, mdir, preserved=None):
    mdir = Path(mdir); mdir.mkdir(parents=True, exist_ok=True)
    dest = mdir / spec['file']; url = BASE + spec['file']
    # Todo arquivo existente deve ser examinado; divergência não provoca substituição silenciosa.
    if dest.exists():
        rec = validate(dest, spec); method = 'reused_local'
    else:
        source = Path(preserved or Path.home() / 'scene_director_lab' / 'media') / spec['file']
        fd, temp = tempfile.mkstemp(prefix=dest.name + '.', suffix='.part', dir=mdir)
        os.close(fd); temp = Path(temp)
        try:
            if source.is_file():
                fingerprint(source, spec)
                shutil.copyfile(source, temp); method = 'recovered_local'
            else:
                download(url, temp, spec['bytes']); method = 'downloaded_http'
            rec = validate(temp, spec)
            # Não sobrescrever arquivo aparecido durante a preparação.
            if dest.exists():
                validate(dest, spec); method = 'reused_concurrent'
            else:
                # Publicação sem overwrite, no mesmo filesystem; um concorrente não é apagado.
                try:
                    os.link(temp, dest)
                except FileExistsError:
                    validate(dest, spec); method = 'reused_concurrent'
        finally:
            temp.unlink(missing_ok=True)
    rec.update(key=key, file=str(dest.resolve()), source='Internet Archive / NASA-Ultra-High-Definition',
               url=url, method=method, prepared_utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
               integrity_verified=True, human_verified=False, gemini_called=False)
    atomic_json(dest.with_suffix('.prepared.json'), rec)
    return rec

def prepare(mdir=None, preserved=None):
    mdir = Path(mdir or ROOT / 'media'); mdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for key, spec in MEDIA.items():
        try:
            rows.append({'status': 'ready', **prepare_one(key, spec, mdir, preserved)})
        except Exception as e:
            detail = (getattr(e, 'stderr', None) or '')[:500]
            rows.append({'key': key, 'file': str(mdir / spec['file']), 'url': BASE + spec['file'],
                         'status': 'error', 'error': f'{type(e).__name__}: {e}', 'detail': detail, 'gemini_called': False})
    report = {'media': rows, 'gemini_called': False,
              'recovery': 'Arquivos locais não têm persistência garantida. Reexecute este preparador após reiniciar; exige rede e fonte disponível.'}
    atomic_json(mdir / 'preparation.json', report)
    return report

def main(argv=None):
    argparse.ArgumentParser(description='Prepara somente duas mídias NASA; nunca executa o Diretor nem Gemini.').parse_args(argv)
    report = prepare()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if all(r['status'] == 'ready' for r in report['media']) else 2

if __name__ == '__main__':
    raise SystemExit(main())
