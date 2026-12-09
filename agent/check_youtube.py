"""Run twice on Windows; sanitized extraction/download report, no credentials."""
import json
from pathlib import Path
import subprocess
import argparse
from youtube_runtime import prepare, command, VERSION, EJS_VERSION

def main():
    root = Path(__file__).resolve().parent
    env = prepare(root)
    report = {'yt_dlp': VERSION, 'ejs': EJS_VERSION, 'environment': str(env), 'tests': {}}
    work = root / 'cache' / 'youtube-check'
    work.mkdir(parents=True, exist_ok=True)
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='https://www.youtube.com/watch?v=aqz-KE-bpKQ', help='Vídeo público de teste, preferencialmente curto e >=720p')
    url = parser.parse_args().url
    cases = {
        'metadata_search': ['--flat-playlist', '-J', 'ytsearch1:yt-dlp test video'],
        'direct_url': ['-g', '-f', 'bv*[height>=720]/b[height>=720]', url],
        'video_download': ['--no-playlist', '-f', 'bv*[height>=720]/b[height>=720]', '-o', str(work / 'full.%(ext)s'), url],
        'section_download': ['--no-playlist', '-f', 'bv*[height>=720]/b[height>=720]', '--download-sections', '*2-5', '-o', str(work / 'section.%(ext)s'), url],
    }
    for name, args in cases.items():
        try:
            p = subprocess.run([*command(env), '--socket-timeout', '15', '--retries', '1', *args],
                               capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)
            ok = p.returncode == 0
            if name == 'metadata_search' and ok:
                ok = bool(json.loads(p.stdout).get('entries'))
            if name == 'direct_url' and ok:
                ok = p.stdout.strip().startswith('http')
            if 'download' in name and ok:
                prefix = 'section' if name.startswith('section') else 'full'
                files = [f for f in work.glob(prefix + '.*') if f.suffix not in ('.part', '.ytdl')]
                ok = bool(files) and all(f.stat().st_size > 0 for f in files)
            report['tests'][name] = {'passed': ok, 'exit_code': p.returncode,
                'error': None if ok else ('video_unavailable' if 'unavailable' in p.stderr else
                    'player_error' if 'new_player_ytcfg' in p.stderr else
                    'authentication_required' if 'Sign in' in p.stderr else 'extraction_or_network_failure')}
        except Exception as exc:
            report['tests'][name] = {'passed': False, 'error_type': type(exc).__name__}
        print(name, report['tests'][name])
    (work / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return all(t['passed'] for t in report['tests'].values())

if __name__ == '__main__':
    raise SystemExit(0 if main() else 1)