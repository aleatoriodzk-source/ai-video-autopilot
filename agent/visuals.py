"""Seleção de imagens por cena: arquivos enviados → Pexels (se houver chave) → IA (se permitido) → fundo neutro."""
from __future__ import annotations

import base64
import subprocess
import json
import re
import threading
import time
import html
from html.parser import HTMLParser
from urllib.parse import urlparse, parse_qs
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

import media
from visual_checkpoint import SceneCheckpoint, SelectionRunner

# Shared resource limits: scene workers never multiply into unbounded FFmpeg jobs.
_FFMPEG_SLOTS = threading.BoundedSemaphore(2)
_CACHE_LOCK = threading.RLock()
_SELECTION_LOCK = threading.RLock()
_QUERY_LOCKS = {}

class UsedIntervals:
    """Trechos já usados por fonte canônica. O mesmo vídeo serve outra cena quando o intervalo é diferente;
    fonte que falhou (download, resolução, trecho inválido) fica bloqueada e não é processada de novo."""
    GAP = 0.5

    def __init__(self, legacy=None):
        self.spans, self.dead, self.busy, self.legacy, self.skipped = {}, set(), set(), legacy, 0

    @staticmethod
    def key(source):
        from selection_rules import canonical_source
        return canonical_source(source)

    def blocked(self, source):
        with _SELECTION_LOCK:
            k = self.key(source)
            return k in self.dead or (self.legacy is not None and k.split(":", 1)[-1] in self.legacy)

    def block(self, source):
        with _SELECTION_LOCK:
            k = self.key(source)
            self.dead.add(k)
            self.busy.discard(k)
            if self.legacy is not None:
                self.legacy.add(k.split(":", 1)[-1])

    def acquire(self, source):
        """Exclusividade enquanto a fonte inteira é baixada/analisada; False = duplicata em andamento ou bloqueada."""
        with _SELECTION_LOCK:
            k = self.key(source)
            if self.blocked(source) or k in self.busy:
                self.skipped += 1
                return False
            self.busy.add(k)
            return True

    def done(self, source):
        with _SELECTION_LOCK:
            self.busy.discard(self.key(source))

    def used(self, source):
        with _SELECTION_LOCK:
            return list(self.spans.get(self.key(source), ()))

    def free(self, source, start, end):
        with _SELECTION_LOCK:
            return not self.blocked(source) and not any(start < b + self.GAP and a < end + self.GAP for a, b in self.used(source))

    def reserve(self, source, start, end):
        with _SELECTION_LOCK:
            if end <= start or not self.free(source, start, end):
                self.skipped += 1
                return False
            self.spans.setdefault(self.key(source), []).append((float(start), float(end)))
            return True

    def release(self, source, start, end):
        with _SELECTION_LOCK:
            spans = self.spans.get(self.key(source), [])
            if (float(start), float(end)) in spans:
                spans.remove((float(start), float(end)))

    def seed(self, url, secs):
        """Cena já publicada (retomada): reserva o trecho dela; sem instante conhecido, a fonte não é reutilizada."""
        k = self.key(url)
        if not k.startswith(("yt:", "tt:")):
            return
        m = re.search(r"[?&]t=(\d+)", str(url))
        if m:
            t = float(m.group(1))
            self.reserve(k, max(0.0, t - 1.0), t + float(secs) + 1.0)
        else:
            self.block(k)


def _intervals(used):
    return used if isinstance(used, UsedIntervals) else UsedIntervals(legacy=used)


class _Recent(list):
    """Histórico de mídias usadas + reservas por cena. Leitura e escrita sempre sob _SELECTION_LOCK.
    claim() reserva a mídia ANTES do download (dois workers nunca ficam com a mesma); confirm() grava a escolha
    da cena e solta as outras reservas dela; abandon() solta tudo quando a cena falha."""
    def __init__(self, *args):
        super().__init__(*args)
        self.restored = set()  # escolhas recuperadas: nunca são reservas interrompidas
        self.pending, self.kept = {}, {}  # mídia -> cena que reservou; cena -> mídia confirmada

    def __getitem__(self, key):
        with _SELECTION_LOCK:
            return super().__getitem__(key)

    def append(self, value):
        with _SELECTION_LOCK:
            super().append(value)

    def claim(self, key, owner, window):
        with _SELECTION_LOCK:
            if key in self.restored or key in self[-window:] or self.pending.get(key, owner) != owner:
                return False
            self.pending[key] = owner
            return True

    def restore(self, key):
        if key:
            with _SELECTION_LOCK:
                self.restored.add(key)

    def unclaim(self, key, owner):
        with _SELECTION_LOCK:
            if self.pending.get(key) == owner:
                del self.pending[key]

    def _drop(self, owner):
        for k in [k for k, o in self.pending.items() if o == owner]:
            del self.pending[k]

    def confirm(self, owner, key):
        with _SELECTION_LOCK:
            self._drop(owner)
            super().append(key)
            self.kept[owner] = key

    def abandon(self, owner):
        with _SELECTION_LOCK:
            self._drop(owner)
            key = self.kept.pop(owner, None)
            if key is not None:
                for i in range(len(self) - 1, -1, -1):
                    if super().__getitem__(i) == key:
                        del self[i]
                        break


def _web_photo_key(candidate):
    """Identidade da URL da foto, nunca título, página ou ID da mídia registrada."""
    from selection_rules import canonical_source
    return "photo:" + canonical_source(candidate["url"])


def _restored_photo_key(asset):
    if asset.get("kind") != "image" or asset.get("source") != "web":
        return None
    selection = (asset.get("meta") or {}).get("selection") or {}
    key = selection.get("photo_key")
    if isinstance(key, str) and key.startswith("photo:") and len(key) > 6:
        return key
    # Legado: somente URL direta conhecida. Página, descrição e asset_id não identificam fotos.
    url = selection.get("photo_url")
    if not url and selection.get("download_source") == "original":
        url = selection.get("download_url")
    if isinstance(url, str) and urlparse(url).scheme in ("http", "https"):
        return _web_photo_key({"url": url})
    return None


def _restore_photo_history(recent, checkpoint, assets):
    asset = checkpoint.record.get("asset") or next(
        (a for a in assets if a.get("id") == checkpoint.record.get("asset_id")), {})
    recent.restore(_restored_photo_key(asset))


def _photo_claim(recent, key, owner, window):
    """Reserva atômica; lista comum (sem reservas) mantém só a checagem de repetição."""
    return recent.claim(key, owner, window) if hasattr(recent, "claim") else key not in recent[-window:]


def _photo_unclaim(recent, key, owner):
    if hasattr(recent, "unclaim"):
        recent.unclaim(key, owner)

def _query_lock(key):
    with _CACHE_LOCK:
        return _QUERY_LOCKS.setdefault(key, threading.Lock())

CANCEL = threading.Event()  # cancelado/pausado no painel: workers e FFmpeg/yt-dlp param na hora
_PROCS: set = set()
_PROCS_LOCK = threading.Lock()


class Cancelled(RuntimeError):
    pass


class NoMedia(RuntimeError):
    """Busca esgotada sem mídia aprovada (não é falha de rede/painel)."""


def _check_cancel():
    if CANCEL.is_set():
        raise Cancelled("produção cancelada/pausada no painel")


def kill_children() -> None:
    with _PROCS_LOCK:
        procs = list(_PROCS)
    for p in procs:
        try:
            p.kill()
        except Exception:
            pass


def _run(args):
    _check_cancel()
    with _FFMPEG_SLOTS:
        _check_cancel()
        return media.run(args)

def _subprocess(args, **kwargs):
    """subprocess.run rastreado: um cancelamento mata o processo filho em vez de esperar ele terminar."""
    timeout = kwargs.pop("timeout", 90)
    capture = kwargs.pop("capture_output", False)
    if capture:
        kwargs.setdefault("stdout", subprocess.PIPE)
        kwargs.setdefault("stderr", subprocess.PIPE)
    _check_cancel()
    with _FFMPEG_SLOTS:
        _check_cancel()
        p = subprocess.Popen(args, **kwargs)
        with _PROCS_LOCK:
            _PROCS.add(p)
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill()
            p.communicate()
            raise
        finally:
            with _PROCS_LOCK:
                _PROCS.discard(p)
        _check_cancel()
        return subprocess.CompletedProcess(args, p.returncode, out, err)

VIDEO_FORMAT = "bv*[height>=720][height<=1080][ext=mp4]/bv*[height>=720][height<=1080]/b[height>=720][height<=1080]/bv*[height>=720]/b[height>=720]"

def _ytdlp(args):
    _check_cancel()
    from analyzer import _ytdlp as call
    return call(args, timeout=60 if "--flat-playlist" in args else 90)


MASTER_SHORT_CAP = 180  # vídeo-mestre de produções curtas: no máximo 3 min (+tolerância de arredondamento)
MASTER_CAP_TOLERANCE = 2.0


def master_max_seconds(target_seconds: float, landscape: bool) -> float:
    """Teto de duração do vídeo-mestre BUSCADO. 3 min só vale para produções curtas (alvo <= 3 min);
    vídeos longos 16:9 aceitam mestres maiores (até 20 min) para não travar o YouTube longo."""
    t = float(target_seconds or 0)
    if t <= MASTER_SHORT_CAP and not (landscape and t == 0):
        return MASTER_SHORT_CAP + MASTER_CAP_TOLERANCE
    return min(1200.0, max(600.0, t * 1.5))


def gold_score(lum: float, yrange: float, ydif: float) -> float:
    """Nota objetiva Cena Ouro (0-10): brilho 40%, contraste 30%, movimento 30%; escura (<35) perde 5."""
    score = min(lum, 140) / 14 * 0.4 + min(yrange, 200) / 20 * 0.3 + min(ydif, 20) / 2 * 0.3
    return score - 5 if lum < 35 else score


def _gold_rank(src, shots):
    """Cena Ouro: nota por brilho, contraste, nitidez e movimento; descarta escuras/paradas."""
    scored = []
    for sh in shots[:120]:
        _, a, b = sh
        try:
            r = _subprocess(["ffmpeg", "-hide_banner", "-ss", f"{(a + b) / 2:.2f}", "-i", str(src), "-frames:v", "2", "-vf",
                                "scale=160:-2,signalstats,metadata=print", "-an", "-f", "null", "-"], capture_output=True, text=True, timeout=8)
            yavg = [float(x) for x in re.findall(r"YAVG=([\d.]+)", r.stderr)] or [60]
            ydif = [float(x) for x in re.findall(r"YDIF=([\d.]+)", r.stderr)] or [0]
            yr = [float(h) - float(l) for l, h in re.findall(r"YLOW=([\d.]+).*?YHIGH=([\d.]+)", r.stderr, re.S)] or [100]
            lum = sum(yavg) / len(yavg)
            score = gold_score(lum, max(yr), max(ydif))
        except Exception:
            score = 5
        scored.append((score, sh))
    scored.sort(key=lambda x: -x[0])
    return [sh for sc, sh in scored if sc > 3] or [sh for _, sh in scored]


def _download(url: str, out: Path, *, timeout=(8, 20), budget: float | None = None) -> None:
    tmp = out.with_name(out.name + ".download")
    started = time.monotonic()
    try:
        with requests.get(url, timeout=timeout, stream=True) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if budget is not None and time.monotonic() - started > budget:
                        raise requests.Timeout("orçamento de download esgotado")
                    f.write(chunk)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)


def local_frames(path: Path, n: int = 4):
    """Lê n quadros espalhados pelo clipe (pula vinheta inicial/final). None se não der para ler."""
    try:
        import cv2
        cap = cv2.VideoCapture(str(path))
        total = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        out = []
        pts = [0.15 + 0.7 * i / max(1, n - 1) for i in range(n)] if total > 1 else [0]
        for p in pts:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(total * p))
            ok, fr = cap.read()
            if ok:
                out.append(fr)
        cap.release()
        return out or None
    except Exception:
        return None


def vision_ok(runner, job, path: Path, sc: dict, prod: dict) -> bool:
    """Pede para a IA olhar a mídia baixada e confirmar se mostra o assunto da cena. Se a conferência falhar, aceita (não trava o vídeo)."""
    if (job.get("payload") or {}).get("pilot_mode") is True:
        return False  # piloto não chama Vision; verificação técnica não é prova semântica
    if not runner.cfg.get("check_images", True):
        return True
    sc["_checks"] = sc.get("_checks", 0) + 1
    if sc["_checks"] > 1:  # 1 checagem só; depois aceita (fim da recusa em loop)  # limite por cena (economiza IA); com personagem citado insiste mais
        return True
    thumb = path.with_name(path.stem + "_chk.jpg")
    try:
        # V3: assiste o clipe em 4 momentos (não 1 print congelado) e monta um mosaico 2x2.
        frames = local_frames(path, 4)
        if frames is not None and path.suffix == ".mp4":
            if max(f.mean() for f in frames) < 18:
                runner.log(job, f"cena {sc['idx'] + 1}: clipe escuro/tela preta — descartado localmente", "info", "visuals")
                return False
        if path.suffix == ".mp4" and not runner.cfg.get("cloud_vision_videos", False):
            return True  # V3: vídeo julgado localmente (movimento/brilho), sem tribunal de print na nuvem
        if frames:
            import cv2, numpy as np
            fs = [cv2.resize(f, (256, 144)) for f in (frames + frames * 3)[:4]]
            cv2.imwrite(str(thumb), np.vstack([np.hstack(fs[:2]), np.hstack(fs[2:])]), [cv2.IMWRITE_JPEG_QUALITY, 70])
        else:
            _run(["ffmpeg", "-y", "-i", str(path), "-frames:v", "1", "-vf", "scale=384:-2", "-q:v", "6", str(thumb)])
        img = "data:image/jpeg;base64," + base64.b64encode(thumb.read_bytes()).decode()
        q = sc.get("visual_query") or ""
        desc = (f"{sc.get('visual_description') or q} | narração: {(sc.get('narration') or '')[:200]}"
                " | A imagem é um mosaico de 4 momentos do mesmo clipe: aprove se o assunto aparece em QUALQUER um deles.")
        r = runner.api.call("check_image", job_id=job["id"], image=img, description=desc, topic=prod.get("topic") or prod.get("title") or "",
                            characters=", ".join(dict.fromkeys(proper_names(q))))
    except Exception as e:
        runner.log(job, f"conferência de imagem indisponível ({str(e)[:120]}); usando a mídia mesmo assim", "warn", "visuals")
        return True
    finally:
        thumb.unlink(missing_ok=True)
    if not r.get("match"):
        runner.log(job, f"cena {sc['idx'] + 1}: mídia recusada pela IA — {r.get('reason', '')[:150]}", "info", "visuals")
    return bool(r.get("match"))


def pexels_search(key: str, query: str, orientation: str) -> list[dict]:
    r = requests.get("https://api.pexels.com/v1/search", headers={"Authorization": key},
                     params={"query": query, "orientation": orientation, "per_page": 15}, timeout=30)
    if r.status_code == 429:
        raise RuntimeError("Pexels: limite de requisições atingido, tentando depois")
    r.raise_for_status()
    return r.json().get("photos", [])


def pexels_videos(key: str, query: str, orientation: str) -> list[dict]:
    r = requests.get("https://api.pexels.com/videos/search", headers={"Authorization": key},
                     params={"query": query, "orientation": orientation, "per_page": 10, "size": "medium"}, timeout=30)
    if r.status_code == 429:
        raise RuntimeError("limite de requisições atingido")
    r.raise_for_status()
    return r.json().get("videos", [])


def pixabay_videos(key: str, query: str) -> list[dict]:
    r = requests.get("https://pixabay.com/api/videos/", params={"key": key, "q": query[:100], "per_page": 10, "safesearch": "true"}, timeout=30)
    r.raise_for_status()
    return r.json().get("hits", [])


def pixabay_images(key: str, query: str, orientation: str) -> list[dict]:
    o = "vertical" if orientation == "portrait" else "horizontal" if orientation == "landscape" else "all"
    r = requests.get("https://pixabay.com/api/", params={"key": key, "q": query[:100], "orientation": o, "image_type": "photo", "per_page": 15, "safesearch": "true"}, timeout=30)
    r.raise_for_status()
    return r.json().get("hits", [])


def _pixabay(runner, job, key, q, orientation, w, h, work, sc, prod, recent, window):
    lic = "Pixabay Content License (uso gratuito, atribuição opcional)"
    try:
        for v in pixabay_videos(key, q):
            pid = f"pixabayv:{v['id']}"
            if pid in recent[-window * 3:] or not relevant(q, v.get("tags", "")):
                continue
            vs = v.get("videos", {})
            f = next((vs[k] for k in ("medium", "large", "small") if vs.get(k, {}).get("url")), None)
            if not f:
                continue
            vout = work / f"vid_{sc['idx']:03d}.mp4"
            _download(f["url"], vout)
            if not vision_ok(runner, job, vout, sc, prod):
                recent.append(pid)
                continue
            aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "video", "source": "pixabay", "source_url": v.get("pageURL"), "license": lic, "attribution": f"Vídeo de {v.get('user', '')} no Pixabay", "local_path": str(vout), "description": q})["id"]
            return {"id": aid, "key": pid}
    except Exception as e:
        runner.log(job, f"Pixabay vídeos: {e}", "warn", "visuals")
    try:
        out = work / f"img_{sc['idx']:03d}.jpg"
        for ph in pixabay_images(key, q, orientation):
            pid = f"pixabay:{ph['id']}"
            if pid in recent[-window * 3:] or not relevant(q, ph.get("tags", "")):
                continue
            _download(ph.get("largeImageURL") or ph["webformatURL"], out)
            if not vision_ok(runner, job, out, sc, prod):
                recent.append(pid)
                continue
            aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image", "source": "pixabay", "source_url": ph.get("pageURL"), "license": lic, "attribution": f"Foto de {ph.get('user', '')} no Pixabay", "local_path": str(out), "description": q})["id"]
            return {"id": aid, "key": pid}
    except Exception as e:
        runner.log(job, f"Pixabay fotos: {e}", "warn", "visuals")
    return None


STOP = {"a", "an", "the", "of", "in", "on", "with", "and", "close", "up", "closeup", "shot", "view", "slow", "motion"}


def relevant(query: str, text: str) -> bool:
    """O assunto principal (primeira palavra útil da busca) precisa aparecer nas etiquetas da mídia — evita pessoas/outros bichos."""
    words = [w for w in query.lower().split() if w not in STOP and len(w) > 2]
    if not words:
        return True
    t = (text or "").lower()
    return words[0].rstrip("s") in t


UA = {"User-Agent": "EstudioAutomatico/0.4 (agente local; contato pelo painel)"}
SEARCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "pt-BR,pt;q=0.9",
}
_PROVIDER_LOCK = threading.Lock()
_PROVIDER_NEXT = {}
_PROVIDER_COOLDOWN = {}
SEARCH_INTERVAL = 0.4


def _search_get(provider, url, **kwargs):
    """Space request starts across all workers; skip a rate-limited provider, not the scene."""
    with _PROVIDER_LOCK:
        now = time.monotonic()
        if _PROVIDER_COOLDOWN.get(provider, 0) > now:
            raise requests.RequestException(f"{provider}: pausa após limite de requisições")
        slot = max(now, _PROVIDER_NEXT.get(provider, 0))
        _PROVIDER_NEXT[provider] = slot + SEARCH_INTERVAL
    if slot > now:
        time.sleep(slot - now)
    with _PROVIDER_LOCK:
        if _PROVIDER_COOLDOWN.get(provider, 0) > time.monotonic():
            raise requests.RequestException(f"{provider}: pausa após limite de requisições")
    r = requests.get(url, **kwargs)
    if r.status_code == 429:
        try:
            delay = min(120, max(5, float(r.headers.get("Retry-After", "30"))))
        except (TypeError, ValueError):
            delay = 30
        with _PROVIDER_LOCK:
            _PROVIDER_COOLDOWN[provider] = time.monotonic() + delay
        raise requests.RequestException(f"{provider}: HTTP 429; usando alternativas")
    return r


def wikimedia_search(query: str) -> list[dict]:
    """Wikimedia Commons: fotos históricas, mapas, documentos (domínio público / CC). Sem chave."""
    r = _search_get("wikimedia", "https://commons.wikimedia.org/w/api.php", headers=UA, timeout=8, params={
        "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
        "gsrnamespace": 6, "gsrlimit": 15, "prop": "imageinfo", "iiprop": "url|extmetadata|size", "iiurlwidth": 1920})
    r.raise_for_status()
    out = []
    for pg in (r.json().get("query", {}).get("pages", {}) or {}).values():
        ii = (pg.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata", {})
        if not ii.get("thumburl") or (ii.get("width") or 0) < 640:
            continue
        lic = (meta.get("LicenseShortName", {}) or {}).get("value", "ver página")
        artist = re_tags((meta.get("Artist", {}) or {}).get("value", ""))
        out.append({"id": f"wiki:{pg['pageid']}", "url": ii["thumburl"], "page": ii.get("descriptionurl"), "license": f"Wikimedia Commons — {lic}", "attribution": f"{artist or 'autor na página'} / Wikimedia Commons", "text": pg.get("title", "")})
    return out


def openverse_search(query: str) -> list[dict]:
    """Openverse: milhões de imagens Creative Commons. Sem chave (limite baixo por minuto)."""
    r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=30, params={"q": query, "page_size": 15, "mature": "false"})
    r.raise_for_status()
    return [{"id": f"ov:{h['id']}", "url": h["url"], "page": h.get("foreign_landing_url"), "license": f"{(h.get('license') or '').upper()} {h.get('license_version') or ''} (Openverse)",
             "attribution": f"{h.get('creator') or 'autor'} — {h.get('provider') or ''}", "text": " ".join([h.get("title") or ""] + [t.get("name", "") for t in h.get("tags") or []])}
            for h in r.json().get("results", []) if (h.get("width") or 0) >= 640]


def nasa_search(query: str) -> list[dict]:
    """NASA Image Library: espaço, astronomia, foguetes. Domínio público."""
    r = requests.get("https://images-api.nasa.gov/search", headers=UA, timeout=30, params={"q": query, "media_type": "image"})
    r.raise_for_status()
    out = []
    for it in r.json().get("collection", {}).get("items", [])[:15]:
        d = (it.get("data") or [{}])[0]
        link = next((l["href"] for l in it.get("links") or [] if l.get("rel") == "preview"), None)
        if link:
            out.append({"id": f"nasa:{d.get('nasa_id')}", "url": link.replace("~thumb", "~large"), "page": f"https://images.nasa.gov/details/{d.get('nasa_id')}", "license": "NASA (domínio público)", "attribution": f"NASA — {d.get('center') or ''}", "text": " ".join([d.get("title") or ""] + (d.get("keywords") or []))})
    return out


def archive_search(query: str) -> list[dict]:
    """Internet Archive: fotos e acervos históricos (muitos em domínio público — conferir a página)."""
    r = requests.get("https://archive.org/advancedsearch.php", headers=UA, timeout=30, params={
        "q": f"({query}) AND mediatype:image", "fl[]": ["identifier", "title", "subject", "licenseurl"], "rows": 15, "output": "json"})
    r.raise_for_status()
    out = []
    for d in r.json().get("response", {}).get("docs", []):
        lic = d.get("licenseurl") or ""
        if "publicdomain" not in lic and "creativecommons" not in lic:
            continue  # sem licença clara (ex.: capas de filme) não entra
        i = d["identifier"]
        subj = d.get("subject") or []
        out.append({"id": f"ia:{i}", "url": f"https://archive.org/services/img/{i}", "page": f"https://archive.org/details/{i}", "license": lic,
                    "attribution": "Internet Archive", "text": " ".join([str(d.get("title") or "")] + (subj if isinstance(subj, list) else [str(subj)]))})
    return out


def re_tags(html: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", html or "").strip()[:120]


SPACE = ("space", "planet", "galaxy", "nasa", "rocket", "moon", "mars", "star", "astronaut", "nebula", "earth orbit", "satellite")
OPEN_SOURCES = {"archive": archive_search, "wikimedia": wikimedia_search, "openverse": openverse_search, "nasa": nasa_search}


def _open_pick(runner, job, q, work, sc, prod, recent, window, order):
    out = work / f"img_{sc['idx']:03d}.jpg"
    for name in order:
        if name == "nasa" and not any(w in q.lower() for w in SPACE):
            continue
        try:
            for c in OPEN_SOURCES[name](q):
                if not relevant(q, c["text"]) or not _photo_claim(recent, c["id"], sc["idx"], window * 3):
                    continue
                try:
                    _download(c["url"], out)
                except Exception:
                    _photo_unclaim(recent, c["id"], sc["idx"])
                    continue
                if not vision_ok(runner, job, out, sc, prod):
                    recent.append(c["id"])
                    continue
                aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image", "source": name, "source_url": c["page"], "license": c["license"], "attribution": c["attribution"], "local_path": str(out), "description": q})["id"]
                return {"id": aid, "key": c["id"]}
        except Exception as e:
            runner.log(job, f"{name}: {e}", "warn", "visuals")
    return None


HISTORY = ("war", "ww2", "wwii", "world war", "soldier", "nazi", "hitler", "battle", "ancient", "medieval", "empire", "historic", "history", "18", "19", "king", "queen", "revolution", "map")


def open_order(q: str, topic: str) -> list[str]:
    """Para temas históricos, acervos (Wikimedia) vêm antes; para o resto, Openverse."""
    t = f"{q} {topic}".lower()
    # Nome próprio (pessoa/programa/filme): bancos abertos só trazem animais e paisagens.
    if re.search(r"\b[A-ZÀ-Ú][a-zà-ú]+\s+[A-ZÀ-Ú][a-zà-ú]+", f"{q} {topic}") or any(w in t for w in ("apresentador", "tv ", "televis", "ator", "atriz", "cantor", "filme", "novela", "famos")):
        return ["wikimedia"]
    if any(w in t for w in SPACE):
        return ["nasa", "wikimedia", "openverse"]
    if any(w in t for w in HISTORY):
        return ["wikimedia", "archive", "openverse"]
    return ["openverse", "wikimedia"]


def _best_file(files: list[dict], w: int, h: int) -> dict | None:
    """Menor arquivo MP4 que ainda cubra a resolução do vídeo final (evita downloads enormes)."""
    mp4 = [f for f in files if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
    ok = sorted([f for f in mp4 if f["width"] * f["height"] >= w * h * 0.5], key=lambda f: f["width"] * f["height"])
    return ok[0] if ok else (max(mp4, key=lambda f: f["width"] * f["height"]) if mp4 else None)


POP = ("marvel", "dc ", "dc comics", "hero", "herói", "heroi", "super", "avengers", "vingadores", "spider", "aranha", "batman", "superman", "x-men", "wolverine",
       "deadpool", "iron man", "homem de ferro", "thor", "hulk", "captain", "capitão", "star wars", "disney", "pixar", "anime", "naruto", "dragon ball", "pokemon",
       "game", "jogo", "minecraft", "gta", "fortnite", "filme", "movie", "film", "série", "serie", "netflix", "trailer", "scene", "celebr", "famoso", "futebol",
       "football", "soccer", "nba", "ufc", "messi", "neymar", "ronaldo", "music", "música", "cantor", "rapper", "hollywood", "harry potter", "senhor dos anéis")


def is_pop(q: str, topic: str) -> bool:
    t = f" {q} {topic} ".lower()
    return any(w in t for w in POP)


def _scene_secs(sc: dict) -> float:
    return max(3.0, min(12.0, len((sc.get("narration") or "").split()) / 2.5 + 1.0))


def proper_names(q: str) -> list[str]:
    """Nomes próprios da busca (ex.: 'Homelander', 'Peter Parker'), em minúsculas."""
    import re
    stop = {"the", "a", "o", "os", "as", "de", "da", "do", "cena", "scene", "movie", "filme", "trailer", "série", "series"}
    return [w.lower() for w in re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú'-]{2,}", q) if w.lower() not in stop]


_YT_CACHE: dict = {}
# V6: buscas do YouTube guardadas no PC por 7 dias — personagem repetido não espera busca de novo.
import threading as _th, time as _tm
_YT_FILE = Path(__file__).parent / "cache" / "yt_search.json"
_YT_LOCK = _th.Lock()
try:
    _YT_DISK = {k: v for k, v in json.loads(_YT_FILE.read_text(encoding="utf-8")).items() if _tm.time() - v.get("t", 0) < 7 * 86400}
except Exception:
    _YT_DISK = {}
_YT_CACHE.update({k: v["e"] for k, v in _YT_DISK.items()})


def _yt_remember(search: str, entries: list) -> None:
    with _YT_LOCK:
        _YT_CACHE[search] = entries
        if not entries:
            return
        _YT_DISK[search] = {"t": _tm.time(), "e": [{k: e.get(k) for k in ("id", "title", "duration")} for e in entries]}
        try:
            _YT_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _YT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(_YT_DISK), encoding="utf-8")
            tmp.replace(_YT_FILE)
        except OSError:
            pass
import re as _re
_ANIM_WORDS = r"cartoon|animated|animation|animada|desenho|anime"
_ANIM_NEG = "-cartoon -animated -animation -animada -desenho -anime"
_BASE_BANNED = r"interview|entrevista|podcast|cortes?|react|reaction|reação|legendado|subtitles?|lyrics?|toys?|brinquedos?|unboxing|figures?|boneco|action figure|lego|review|gameplay|walkthrough|ps5|ps4|xbox|fortnite|mod|cam|camrip|gaming|playthrough|minecraft|roblox|gta|fan ?made|ai generated|making[\s-]+of|behind[\s-]+the[\s-]+scenes|(?:movie[\s-]+)?recap|fan[\s-]+trailer|concept[\s-]+trailer|trailer[\s-]+concept|teaser[\s-]+concept|speed[\s-]?art|tribute|bastidores|resumo[\s-]+(?:narrado|do[\s-]+filme)|trailer[\s-]+conceitual"
BANNED_TITLE = _re.compile(rf"(?i)\b({_ANIM_WORDS}|{_BASE_BANNED})\b")
BANNED_TITLE_ANIM_OK = _re.compile(rf"(?i)\b({_BASE_BANNED})\b")
_NEG_BASE = "-lego -gaming -walkthrough -interview -entrevista -podcast -toy -unboxing -figure -review -gameplay -reaction -game -ps5 -fortnite -mod"
_NEG = f"{_ANIM_NEG} {_NEG_BASE}"
# Nichos cujo universo É animação/HQ: nesses, "anime/animation/cartoon" é conteúdo legítimo, não poluição.
_ANIM_NICHE = _re.compile(r"(?i)\b(anime|animes|mang[aá]s?|hq|hqs|quadrinhos?|comics?|marvel|dc|super-?her[óo]is?|super-?heroes?|heróis?|heroes?|vil[aã]o|villain|desenhos?|cartoons?|anima[çc][ãa]o|animation|animated|pixar|disney|dreamworks|naruto|dragon ball|one piece|hunter x hunter|pok[eé]mon|ghibli)\b")


def anim_niche(*texts, dna: dict | None = None) -> bool:
    """Tema/DNA do canal pertence a HQ/anime/animação? Então animação não é termo negativo."""
    d = dna or {}
    blob = " ".join([*(str(t or "") for t in texts), str(d.get("niche") or ""), str(d.get("genre") or "")])
    return bool(_ANIM_NICHE.search(blob))


def neg_terms(anim_ok: bool) -> str:
    return _NEG_BASE if anim_ok else _NEG


def banned_title(anim_ok: bool):
    return BANNED_TITLE_ANIM_OK if anim_ok else BANNED_TITLE


def _yt_searches(q: str, dna: dict | None = None, anim_ok: bool = False) -> list:
    """Consulta contextual inteira (sujeito+ação+obra+ano); aspas só em entidade de 2+ palavras comprovada
    (nunca em palavra isolada/verbo de início de frase); termos negativos dependem do nicho."""
    from selection_rules import name_phrases
    _nm = [n for n in name_phrases(q) if len(n.split()) >= 2]
    _qq = _re.sub(r"(?<!\w)" + _re.escape(_nm[0]) + r"(?!\w)", lambda m: '"' + m.group() + '"', q, count=1) if _nm else q
    style = "cinematic scene" if "cinem" in str((dna or {}).get("media_rule") or "").lower() else "scene"
    neg = neg_terms(anim_ok)
    # Two bounded, independent searches. Never concatenate an alternative's prose.
    words = q.split()
    alternate = " ".join(words[:8]) if len(words) > 12 else f"{_qq} {style}"
    return list(dict.fromkeys([f"ytsearch8:{_qq} {neg}", f"ytsearch8:{alternate} {neg}"]))


_BW_SCORE: dict = {}


def _stream_slice(vid: str, start: float, secs: float, raw: Path) -> bool:
    """Stream Slicing: pega o link direto do vídeo (sem baixar) e o FFmpeg puxa só os segundos da cena."""
    try:
        urls = _ytdlp(["-g", "-f", VIDEO_FORMAT, "--no-playlist",
                       f"https://www.youtube.com/watch?v={vid}"]).strip().splitlines()
        if not urls or not urls[0].startswith("http"):
            return False
        _subprocess(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start}", "-i", urls[0],
                        "-t", f"{secs:.2f}", "-an", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18",
                        str(raw)], capture_output=True, timeout=25)
        return raw.exists() and raw.stat().st_size > 20000
    except Exception:
        raw.unlink(missing_ok=True)
        return False


def _best_window(raw: Path, need: float, documentary: bool = False) -> float | None:
    """Escolhe janela completa sem preto uniforme ou congelamento; pouca luz/movimento não é defeito.
    Estatísticas técnicas não comprovam personagem, ação, vinheta ou relevância semântica."""
    import re
    try:
        r = _subprocess(["ffmpeg", "-hide_banner", "-i", str(raw), "-vf", "fps=4,scale=160:-2,signalstats,metadata=print",
                            "-an", "-f", "null", "-"], capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    ys = [float(x) for x in re.findall(r"signalstats\.YAVG=([\d.]+)", r.stderr)]
    ds = [float(x) for x in re.findall(r"signalstats\.YDIF=([\d.]+)", r.stderr)]
    lo = [float(x) for x in re.findall(r"signalstats\.YMIN=([\d.]+)", r.stderr)]
    hi = [float(x) for x in re.findall(r"signalstats\.YMAX=([\d.]+)", r.stderr)]
    n, win = min(len(ys), len(ds)), max(1, int(need * 4))
    if n < win or len(lo) < n or len(hi) < n or r.returncode != 0:
        return None
    best, best_s = None, -1e9
    for i in range(0, n - win + 1, 2):
        y, d = ys[i:i + win], ds[i:i + win]
        # Limited-range black is ~16. Dark detailed footage is not a black screen.
        black = sum(1 for j in range(i, i + win) if ys[j] <= 18 and hi[j] <= 20 and hi[j] - lo[j] <= 2)
        # Ignore the first inter-frame delta: it can refer to a previous shot.
        frozen = sum(1 for v in d[1:] if v <= 0.001) / max(1, win - 1)
        if black >= max(1, win // 4) or frozen >= 0.98:
            continue
        cuts = sum(1 for v in d[1:] if v > 35)  # Scene Detect: pico de YDIF = corte de câmera
        # Do not reward brightness or force action over contemplative reference aesthetics.
        score = -black - 6 * cuts
        if score > best_s:
            best, best_s = i / 4.0, score
    _BW_SCORE[str(raw)] = best_s
    return best


def prefetch_youtube_searches(queries: list, workers: int = 4) -> None:
    """Faz as buscas do YouTube de todas as cenas ao mesmo tempo (4 por vez); a cena depois só baixa o trecho."""
    from concurrent.futures import ThreadPoolExecutor

    def one(search):
        try:
            _yt_remember(search, json.loads(_ytdlp(["--flat-playlist", "-J", search])).get("entries") or [])
        except Exception:
            pass
    todo = list(dict.fromkeys(s for q in queries if q for s in _yt_searches(q)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, todo))


def youtube_clip(runner, job, q: str, sc: dict, out: Path, used: set) -> dict | None:
    """Busca no YouTube priorizando Shorts/clipes curtos (o personagem fica em cena o tempo todo) e baixa só o trecho da cena."""
    import random
    entries = []
    _anim = anim_niche(sc.get("_topic"), q, dna=sc.get("_dna"))
    for search in _yt_searches(q, sc.get("_dna"), _anim):
        try:
            with _YT_LOCK:
                cached = _YT_CACHE.get(search)
            if cached is not None:
                entries += cached
                continue
            data = json.loads(_ytdlp(["--flat-playlist", "-J", search]))
            entries += data.get("entries") or []
            _yt_remember(search, data.get("entries") or [])
        except Exception as e:
            runner.log(job, f"YouTube busca: {str(e)[:150]}", "warn", "visuals")
    if not entries:
        return None
    # Clipes curtos primeiro: em vídeos longos um corte cai quase sempre no momento errado.
    entries.sort(key=lambda e: (0 if (e.get("duration") or 999) <= 60 else 1 if (e.get("duration") or 180) <= 90 else 2))
    need = _scene_secs(sc)
    from selection_rules import video_candidate_relevance
    eligible = []
    seen_candidates = set()
    for e in entries:
        if not e.get("id") or e["id"] in seen_candidates or e["id"] in (sc.get("_rejected") or ()) or banned_title(_anim).search(e.get("title") or ""):
            continue
        seen_candidates.add(e["id"])
        decision = video_candidate_relevance(e, sc, q)
        if decision["ok"] and decision.get("status") == "eligible":
            eligible.append((decision["score"], e))
        else:
            runner.log(job, f"cena {sc.get('idx', 0) + 1}: candidato {e.get('id')} {decision.get('status', 'rejected')}: {decision['reason']}", "info", "visuals")
    entries = [e for _, e in sorted(eligible, key=lambda item: -item[0])]
    from concurrent.futures import ThreadPoolExecutor

    reg = _intervals(used)

    def plan(e):
        """Reserva um trecho livre do vídeo (não o vídeo inteiro): outra cena pode usar outro intervalo dele."""
        vid, dur = e.get("id"), e.get("duration")
        if not vid or (dur and (dur < 5 or dur > 1200)):
            return None
        src = f"yt:{vid}"
        known = bool(dur)
        dur = float(dur or 180)
        with _SELECTION_LOCK:
            if reg.blocked(src):
                return None
            # Clipe curto ainda sem uso: baixa inteiro e reserva só a janela escolhida depois da análise local.
            if known and dur <= 60 and not reg.used(src):
                return (e, vid, 0.0, 0.0, True, None) if reg.acquire(src) else None
            for _ in range(12):
                if dur <= need + 1:
                    start = 0.0
                elif dur <= 90:
                    start = round(random.uniform(0.5, max(0.5, min(dur * 0.66, dur - need - 0.5))), 1)
                else:
                    start = round(random.uniform(dur * 0.2, max(dur * 0.2, dur * 0.6 - need)), 1)
                extra = min(12.0, max(0.0, dur - start - need))  # janela maior p/ re-scan local sem novo download
                span = (start, start + need + extra)
                if reg.reserve(src, *span):
                    return e, vid, start, extra, False, span
                if dur <= need + 1:
                    break
        return None

    def fetch(pl, k):
        e, vid, start, extra, full, _span = pl
        raw = out.with_name(f"{out.stem}_scan{k}.mp4")
        raw.unlink(missing_ok=True)
        if full:
            # Clipe curto: baixa inteiro (poucos MB, 2-3 s) e corta local — o YouTube não estrangula.
            try:
                _ytdlp(["-f", VIDEO_FORMAT,
                        "--remux-video", "mp4", "--no-playlist", "-o", str(raw), f"https://www.youtube.com/watch?v={vid}"])
            except Exception as ex:
                return pl, raw, str(ex)[:150], None
        elif not _stream_slice(vid, start, need + extra, raw):
            try:
                _ytdlp(["-f", VIDEO_FORMAT, "--merge-output-format", "mp4",
                        "--download-sections", f"*{start}-{start + need + extra}", "--force-keyframes-at-cuts",
                        "--remux-video", "mp4", "--no-playlist", "-o", str(raw), f"https://www.youtube.com/watch?v={vid}"])
            except Exception as ex:
                return pl, raw, str(ex)[:150], None
        if not (raw.exists() and raw.stat().st_size > 20000):
            return pl, raw, "arquivo vazio", None
        if not _video_ok(raw):
            return pl, raw, "vídeo abaixo de 720p ou ilegível", None
        documentary = bool(re.search(r"(?i)hist[oó]ri|document|arquivo|historic|archive|jornal|retrato", q + " " + (sc.get("narration") or "")))
        return pl, raw, None, _best_window(raw, need, documentary=documentary)

    plans = []
    for e in entries:
        candidate = plan(e)
        if candidate:
            plans.append(candidate)
        if len(plans) >= 5:  # até 5 vídeos diferentes antes de desistir do YouTube
            break
    # One candidate per scene; parallelism belongs to the outer scene pool, not nested batches.
    untouched = list(plans)

    def give_back():
        # Candidato planejado e não processado devolve a reserva: não bane vídeo que nunca foi usado.
        for pl in untouched:
            if pl[5]:
                reg.release(f"yt:{pl[1]}", *pl[5])
            reg.done(f"yt:{pl[1]}")
        untouched.clear()

    with ThreadPoolExecutor(max_workers=1) as ex:
        # Uma rodada só (3 candidatos): mais que isso aciona bloqueio do YouTube e trava a Etapa 5.
        # Um candidato por vez (sem rajada que bloqueia o YouTube); escuro/parado/erro → próximo vídeo.
        for i in range(0, min(len(plans), 5)):
            res = list(ex.map(lambda t: fetch(*t), [(pl, i + j) for j, pl in enumerate(plans[i:i + 1])]))
            good = []
            for pl, raw, err, off in res:
                src = f"yt:{pl[1]}"
                if pl in untouched:
                    untouched.remove(pl)
                if err:
                    # Fonte que falhou não é baixada de novo por outra cena.
                    if pl[5]:
                        reg.release(src, *pl[5])
                    reg.block(src)
                    runner.log(job, f"YouTube download {pl[1]}: {err}", "warn", "visuals")
                    continue
                if off is None:
                    # Clipe inteiro inválido bloqueia a fonte; em vídeo longo só o trecho analisado fica indisponível.
                    if pl[4]:
                        reg.block(src)
                    runner.log(job, f"cena {sc.get('idx', 0) + 1}: trecho escuro/parado em {pl[1]} — descartado localmente", "info", "visuals")
                    continue
                final = (round(pl[2] + off, 1), round(pl[2] + off, 1) + need)
                with _SELECTION_LOCK:
                    if pl[5]:
                        reg.release(src, *pl[5])
                    took = reg.reserve(src, *final)
                    reg.done(src)
                if not took:
                    runner.log(job, f"cena {sc.get('idx', 0) + 1}: trecho {final[0]:.1f}s de {pl[1]} já usado por outra cena — descartado", "info", "visuals")
                    continue
                good.append((_BW_SCORE.get(str(raw), 0), pl, raw, off))
            good.sort(key=lambda g: -g[0])
            for _, _, raw, _ in good[1:]:
                raw.unlink(missing_ok=True)
            for _, _, raw, _ in [r for r in [(0, 0, x[1], 0) for x in res] if not any(r[2] == g[2] for g in good[:1])]:
                raw.unlink(missing_ok=True)
            if not good:
                continue
            _, (e, vid, start, _x, _full, _span), raw, off = good[0]
            out.unlink(missing_ok=True)
            try:
                _run(["ffmpeg", "-y", "-ss", f"{off:.2f}", "-i", str(raw), "-t", f"{need:.2f}", "-c:v", "libx264",
                           "-preset", "veryfast", "-crf", "20", "-c:a", "aac", str(out)])
            except Exception:
                raw.replace(out)
            raw.unlink(missing_ok=True)
            start = round(start + off, 1)
            if out.exists() and out.stat().st_size > 20000:
                give_back()
                return {"interval": [start, round(start + need, 2)], "id": f"yt:{vid}:{start}", "page": f"https://www.youtube.com/watch?v={vid}&t={int(start)}", "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "", "selection": {"reason": "metadata_eligible_not_visual_approval", "visual_verified": False}}
    give_back()
    return None


def _tiktok_search(q: str) -> list[dict]:
    """Acha links de vídeos do TikTok pelo Bing (sem TikWM). O download é feito pelo yt-dlp com os cookies da conta."""
    import re, html as _h
    r = requests.get("https://www.bing.com/search", timeout=25,
                     params={"q": f"site:tiktok.com {q[:80]}", "setlang": "pt-br", "cc": "BR", "count": 30},
                     headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                              "Accept-Language": "pt-BR,pt;q=0.9"})
    if r.status_code != 200:
        raise RuntimeError(f"Bing HTTP {r.status_code}")
    out, seen = [], set()
    for m in re.finditer(r"https?://(?:www\.)?tiktok\.com/@([\w.\-]+)/video/(\d+)", _h.unescape(r.text)):
        if m.group(2) not in seen:
            seen.add(m.group(2))
            out.append({"id": m.group(2), "author": m.group(1), "url": m.group(0)})
    return out


def tiktok_clip(runner, job, q: str, sc: dict, out: Path, used: set) -> dict | None:
    """Busca vídeos do TikTok (links via Bing, download direto pelo yt-dlp + cookies) e corta só o trecho da cena."""
    import random
    from analyzer import fetch_tiktok
    need = _scene_secs(sc)
    if getattr(runner, "_tt_blocked", False):
        return None
    try:
        vids = _tiktok_search(q)
    except Exception as e:
        runner.log(job, f"Busca TikTok falhou ({str(e)[:100]})", "warn", "visuals")
        return None
    raw = out.with_name(out.stem + "_tt.mp4")
    fails = 0
    reg = _intervals(used)
    for v in vids[:5]:
        vid = v["id"]
        src, span = f"tt:{vid}", None
        if not reg.acquire(src):
            continue
        try:
            fetch_tiktok(v["url"], raw)
            dur = media.duration(raw)
            for _ in range(12):
                start = round(random.uniform(0, max(0.0, dur - need - 0.5)), 1) if dur > need + 1 else 0.0
                if reg.reserve(src, start, start + need):
                    span = (start, start + need)
                    break
                if dur <= need + 1:
                    break
            if span is None:
                runner.log(job, f"cena {sc.get('idx', 0) + 1}: TikTok {vid} sem trecho livre — já usado por outra cena", "info", "visuals")
                continue
            _run(["ffmpeg", "-y", "-ss", f"{start}", "-i", str(raw), "-t", f"{need:.2f}", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", str(out)])
        except Exception as ex:
            fails += 1
            reg.block(src)  # fonte que falhou não é baixada de novo por outra cena
            runner.log(job, f"TikTok download {vid}: {str(ex)[:150]}", "warn", "visuals")
            if "403" in str(ex) or fails >= 3:
                runner._tt_blocked = True  # bloqueio: não perde mais tempo nas próximas cenas
                return None
            continue
        finally:
            raw.unlink(missing_ok=True)
            reg.done(src)
        if out.exists() and out.stat().st_size > 20000 and _video_ok(out):
            return {"interval": [span[0], round(span[1], 2)], "id": f"tt:{vid}:{start}", "page": v["url"], "title": "", "channel": f"@{v['author']}"}
        reg.block(src)  # corte ilegível ou abaixo de 720p: fonte descartada
    return None


def _google_cookies() -> dict:
    """Lê o google.txt (formato Netscape) enviado na aba Contas."""
    from analyzer import COOKIES
    f = COOKIES.get("google")
    out = {}
    if not f or not Path(f).exists():
        return out
    for line in Path(f).read_text(encoding="utf-8", errors="ignore").splitlines():
        parts = line.split("\t")
        if len(parts) >= 7 and "google" in parts[0]:
            out[parts[5]] = parts[6].strip()
    return out


class _GoogleResults(HTMLParser):
    """Only result-owned metadata; never use the page/query title as photo evidence."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "a":
            href = a.get("href") or ""
            qs = parse_qs(urlparse(href).query)
            url = a.get("data-ou") or (qs.get("imgurl") or [None])[0]
            page = a.get("data-ru") or (qs.get("imgrefurl") or [None])[0]
            self.current = None
            if url and page:
                self.current = {"id": f"web:{url}", "url": url, "page": page,
                                "text": a.get("data-pt") or a.get("aria-label") or "", "preview_url": None}
                self.results.append(self.current)
        if tag == "img" and self.current is not None:
            self.current["preview_url"] = a.get("data-src") or a.get("src")
            self.current["text"] += " " + (a.get("alt") or "")

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"] += " " + data.strip()

    def handle_endtag(self, tag):
        if tag == "a":
            self.current = None


def _google_results(body):
    parser = _GoogleResults()
    parser.feed(body)
    out = parser.results
    # JSON payloads pair thumbnail + original with metadata inside each result record.
    # Unknown/JS-only layouts fail closed instead of inventing titles from the query.
    def strings(node):
        if isinstance(node, str):
            yield node
        elif isinstance(node, (list, dict)):
            for value in (node.values() if isinstance(node, dict) else node):
                yield from strings(value)

    def walk(node):
        if isinstance(node, list):
            pairs = [v for v in node if isinstance(v, list) and len(v) == 3 and isinstance(v[0], str)
                     and v[0].startswith("https://") and isinstance(v[1], int) and isinstance(v[2], int)]
            metadata = [v for v in node if isinstance(v, dict)]
            if len(pairs) >= 2 and metadata:
                preview, original = pairs[:2]
                values = list(strings(metadata))
                pages = [v for v in values if v.startswith("https://") and v not in (preview[0], original[0])
                         and not any(x in urlparse(v).netloc for x in ("gstatic.com", "google.com", "googleusercontent.com"))]
                titles = [v for v in values if not v.startswith("http") and len(v.split()) >= 3]
                if pages and titles:
                    out.append({"id": f"web:{original[0]}", "url": original[0], "preview_url": preview[0],
                                "page": pages[0], "text": " ".join(titles)})
                return
            for value in node:
                walk(value)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)

    for match in re.finditer(r'AF_initDataCallback\(\{.*?\bdata\s*:', body):
        try:
            data, _ = json.JSONDecoder().raw_decode(body[match.end():].lstrip())
            walk(data)
        except (ValueError, RecursionError):
            continue
    return list({c["url"]: c for c in out}.values())[:30]


def google_images(q: str) -> list[dict]:
    """Public search; optional cookies enhance an existing session but are never required."""
    r = _search_get("google", "https://www.google.com/search",
                    params={"q": q, "tbm": "isch", "hl": "pt-BR", "gl": "br", "tbs": "isz:l"},
                    headers=SEARCH_HEADERS, cookies=_google_cookies(), timeout=(2, 4))
    return _google_results(r.text) if r.status_code == 200 else []


_WEB_CACHE: dict = {}


def prefetch_web_images(queries: list, workers: int = 8) -> None:
    """Busca as fotos de várias cenas ao mesmo tempo (8 de uma vez)."""
    from concurrent.futures import ThreadPoolExecutor
    todo = [q for q in dict.fromkeys(queries) if q and q not in _WEB_CACHE]
    def one(q):
        try:
            web_images(q)
        except Exception:
            pass
    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(one, todo))


def web_images(q: str) -> list[dict]:
    with _query_lock(("web", q)):
        with _CACHE_LOCK:
            cached = _WEB_CACHE.get(q)
        if cached is not None:
            return cached
        r = _web_images_raw(q)
        if r:  # A transient block must not become a permanently cached empty search.
            with _CACHE_LOCK:
                _WEB_CACHE[q] = r
        return r


def _bing_results(body):
    out, seen = [], set()
    for raw in re.findall(r'm="(\{.*?\})"', body):
        try:
            d = json.loads(html.unescape(raw))
        except ValueError:
            continue
        url, page = d.get("murl"), d.get("purl")
        text = " ".join(x for x in (d.get("t"), d.get("desc")) if isinstance(x, str))
        if url and page and text and url not in seen:
            seen.add(url)
            out.append({"id": f"web:{url}", "url": url, "preview_url": d.get("turl"), "page": page, "text": text})
    return out[:35]


def _web_images_raw(q: str) -> list[dict]:
    """Bing fast route first; public Google if no useful results. Never truncate names here."""
    from selection_rules import commercial_reason
    for endpoint, extra in (("https://www.bing.com/images/async", {"mmasync": 1, "count": 35}),
                            ("https://www.bing.com/images/search", {"form": "HDRSC2"})):
        try:
            r = _search_get("bing", endpoint, params={"q": q, "first": 0, "setlang": "pt-br", "cc": "BR", "adlt": "strict", **extra},
                            headers=SEARCH_HEADERS, timeout=(2, 4))
            out = _bing_results(r.text) if r.status_code == 200 else []
            out = [c for c in out if not commercial_reason(c["url"], c["page"], c["text"])]
            if out:
                return out
        except requests.RequestException:
            continue
    try:
        return google_images(q)
    except requests.RequestException:
        return []


def scene_frame(sc: dict, prod: dict) -> str:
    """Proporção da cena segundo o DNA (frame_mix); sem DNA alterna vertical/horizontal."""
    ps = prod.get("settings") or {}
    if ps.get("format", "short") == "long":
        return "16:9"
    mix = [f for f in (ps.get("frame_mix") or []) if f in ("9:16", "16:9", "1:1", "3:4")]
    from selection_rules import vertical_frames
    scenes = prod.get("_scenes") or [sc]
    return vertical_frames(scenes, mix, ps.get("scene_frames")).get(sc.get("idx", 0), "9:16")


def _video_ok(path: Path) -> bool:
    try:
        probe = _subprocess(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=height", "-of", "json", str(path)], capture_output=True, text=True, timeout=10)
        return probe.returncode == 0 and any(int(v.get("height") or 0) >= 720 for v in json.loads(probe.stdout).get("streams", []))
    except Exception:
        return False


def _img_ok(path: Path, min_side: int = 480, max_side: int = 720) -> bool:
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.load()
            return min(im.size) >= min_side and max(im.size) >= max_side
    except Exception:
        return False


def _upscale_preview(path: Path) -> bool:
    """Miniatura nítida (lado menor >= 400px) é ampliada com Lanczos até 480×720 em vez de deixar a cena vazia."""
    if not _img_ok(path, 400, 400):
        return False
    try:
        from PIL import Image, ImageFilter
        with Image.open(path) as im:
            im = im.convert("RGB")
            k = max(480 / min(im.size), 720 / max(im.size), 1.0)
            im = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS).filter(ImageFilter.UnsharpMask(1.2, 60, 2))
            im.save(path, "JPEG", quality=93)
        return _img_ok(path)
    except Exception:
        return False


def _verticalize(path: Path, w: int, h: int) -> bool:
    """Foto horizontal em cena vertical: foto inteira centralizada sobre fundo desfocado da própria foto (nunca apagada)."""
    try:
        from PIL import Image, ImageFilter
        with Image.open(path) as im:
            im = im.convert("RGB")
            k = max(w / im.size[0], h / im.size[1])
            bg = im.resize((round(im.size[0] * k), round(im.size[1] * k)), Image.LANCZOS)
            l, t = (bg.size[0] - w) // 2, (bg.size[1] - h) // 2
            bg = bg.crop((l, t, l + w, t + h)).filter(ImageFilter.GaussianBlur(28))
            f = min(w / im.size[0], h * 0.62 / im.size[1])
            fg = im.resize((round(im.size[0] * f), round(im.size[1] * f)), Image.LANCZOS)
            bg.paste(fg, ((w - fg.size[0]) // 2, (h - fg.size[1]) // 2))
            bg.save(path, "JPEG", quality=93)
        return True
    except Exception:
        return False


def _overlaps(a, b) -> bool:
    """Mesma fonte e intervalos que se cruzam = mesma tomada."""
    sa = a[0] if len(a) == 3 else None
    sb = b[0] if len(b) == 3 else None
    return sa == sb and a[-2] < b[-1] and b[-2] < a[-1]


MASTER_EDGE = 0.1   # folga técnica em cada ponta da tomada (corte de cena impreciso)
MASTER_FRAME = 0.1  # tolerância do arquivo: o FFmpeg arredonda a duração para quadros inteiros


def free_master_shot(master: dict, need: float = 0.0, accept=None):
    """Tomada mais longa não usada nem sobreposta a uma usada; None quando esgotou (nunca recicla).
    Com `need`, só serve a tomada que cobre a fala inteira dentro dos próprios limites (folga MASTER_EDGE em cada
    ponta); `accept` recusa a tomada cujo trecho já foi usado por outra cena, sem gastá-la."""
    used = master.setdefault("used", set())
    free = [x for x in master.get("shots") or [] if x not in used and not any(_overlaps(x, u) for u in used)
            and (not need or x[-1] - x[-2] >= need + 2 * MASTER_EDGE)]
    for pick in sorted(free, key=lambda x: x[-2] - x[-1]):
        if accept is None or accept(pick):
            used.add(pick)
            return pick
    return None


def master_source(master: dict, pick) -> tuple:
    """(arquivo local, página de origem) da tomada: cada vídeo-mestre mantém a própria procedência."""
    src = pick[0] if len(pick) == 3 else master.get("path")
    page = (master.get("sources") or {}).get(str(src))
    if not page and master.get("vid") and master.get("vid") != "base" and len(master.get("links") or []) <= 1:
        page = f"https://www.youtube.com/watch?v={master['vid']}"
    return src, page


def _clip_secs(path: Path) -> float:
    try:
        r = _subprocess(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=15)
        return float(r.stdout.strip() or 0)
    except Exception:
        return 0.0


def dna_video_only(sc: dict, prod: dict) -> bool:
    """DNA da referência exige só vídeo (plano V2 ou settings legados). Nunca vira 'mixed' em silêncio."""
    ps = prod.get("settings") or {}
    return (sc.get("_dna") or {}).get("media_rule") == "video_only" or ps.get("media_rule") == "video_only" or ps.get("video_only") is True


def _web_pick(runner, job, q, work, sc, prod, recent, window, yt_used):
    """Mídia real do assunto: TikTok/YouTube conforme a proporção da cena, depois imagem da web (nunca em video_only)."""
    ps = prod.get("settings") or {}
    strict_video = dna_video_only(sc, prod)
    image_only = not strict_video and (bool(ps.get("image_only")) or ps.get("media_rule") == "image_only" or bool(re.search(r"(?i)\b(foto|fotos|photo|arquivo|jornal|retrato)\b", q)))
    video_only = strict_video or not image_only and (bool(ps.get("video_only")) or is_pop(q, prod.get("topic") or ""))
    sources = []
    # Igual à referência: canal de fotos não busca vídeo; referência do YouTube nunca busca TikTok.
    # TikTok só quando a referência é comprovadamente do TikTok.
    if not image_only and runner.cfg.get("tiktok_clips", True) and ps.get("ref_platform") == "tiktok":
        sources.append(("tiktok", tiktok_clip))
    if not image_only and runner.cfg.get("youtube_clips", True):
        sources.append(("youtube", youtube_clip))
    # Cena 9:16 → TikTok/Shorts primeiro (vertical nativo); 16:9, 1:1, 3:4 → YouTube HD primeiro. A outra é plano B.
    if scene_frame(sc, prod) != "9:16":
        sources.reverse()
    vout = work / f"vid_{sc['idx']:03d}.mp4"
    # Gancho segue a referência: se o canal usa vídeo, o gancho insiste em clipes antes de qualquer foto.
    if sc.get("idx", 0) == 0 and not image_only and sources:
        video_only = True
    if not video_only:
        sources = sources[:1]  # misto: 1 tentativa de vídeo, depois foto HD direto
    for name, fn in sources:
        tries = 2 if video_only else 1
        # Reprovado pelo Gemini: busca um substituto na mesma fonte, até MAX_VERIFY_CANDIDATES por cena.
        while tries > 0 and sc.get("_verify_rejected", 0) < MAX_VERIFY_CANDIDATES:
            try:
                c = fn(runner, job, q, sc, vout, yt_used)
            except Exception as exc:
                runner.log(job, f"cena {sc['idx'] + 1}: {name} indisponível — {str(exc)[:150]}", "warn", "visuals")
                break
            if not c:
                break
            if not _video_ok(vout):
                tries -= 1
                continue
            # Metadados e sinal técnico só elegem candidatos, nunca comprovam personagem/ação.
            selection = {**(c.get("selection") or {}), "visual_verified": False,
                         "review_status": "pending", "reason": "metadata_eligible_not_visual_approval"}
            lic = "Trecho curto do TikTok — uso transformativo/comentário; verifique antes de monetizar" if name == "tiktok" else "Trecho curto do YouTube — uso transformativo/comentário; verifique antes de monetizar"
            try:
                aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "video", "source": name, "source_url": c["page"],
                                      "license": lic, "attribution": f"{c['channel']} — {c['title']}"[:200], "local_path": str(vout), "description": q,
                                      "meta": {"selection": selection}})["id"]
            except CandidateRejected:
                if name == "youtube":
                    sc.setdefault("_rejected", []).append(str(c["id"]).split(":")[1])
                runner.log(job, f"cena {sc['idx'] + 1}: candidato reprovado na verificação visual — buscando substituto "
                                f"({sc.get('_verify_rejected', 0)}/{MAX_VERIFY_CANDIDATES})", "warn", "visuals")
                continue
            runner.log(job, f"cena {sc['idx'] + 1}: vídeo candidato, pendente de revisão visual humana", "warn", "visuals")
            return {"id": aid, "key": c["id"], "selection": selection}
    vout.unlink(missing_ok=True)
    if strict_video:
        runner.log(job, f"cena {sc['idx'] + 1}: no_video_found — DNA video_only proíbe foto; cena vai para revisão", "warn", "visuals")
        return None
    if video_only:
        runner.log(job, f"cena {sc['idx'] + 1}: vídeos esgotados — fallback para foto HD", "warn", "visuals")
    return pick_web_image(runner, job, q, work, sc, prod, recent, window)


_LANDSCAPE_LOCK = threading.Lock()


def _img_dims(path: Path):
    try:
        from PIL import Image
        with Image.open(path) as im:
            return im.size
    except Exception:
        return (0, 0)


def _download_image(c, path, runner, job, idx):
    """Direct original bytes, then the same result's preview. No article-page visit or upscale."""
    # Sites de notícia/esporte levam 1,5–3 s: 4 s para a original, 3 s para a miniatura.
    urls = [(c["url"], "original", (2, 4), 4.0)]
    preview = c.get("preview_url")
    if preview and preview != c["url"] and urlparse(preview).scheme == "https":
        urls.append((preview, "preview", (2, 3), 3.0))
    for url, source, timeout, budget in urls:
        try:
            _download(url, path, timeout=timeout, budget=budget)
            if _img_ok(path):
                return {"download_source": source, "download_url": url, "dimensions": list(_img_dims(path))}
            if source == "preview" and _upscale_preview(path):
                runner.log(job, f"cena {idx + 1}: miniatura nítida ampliada com qualidade (original indisponível)", "info", "visuals")
                return {"download_source": "preview_upscaled", "download_url": url, "dimensions": list(_img_dims(path))}
            runner.log(job, f"cena {idx + 1}: {source} recusada — imagem inválida ou abaixo de 720×480", "warn", "visuals")
        except Exception as exc:
            runner.log(job, f"cena {idx + 1}: {source} indisponível ({type(exc).__name__}); tentando alternativa", "warn", "visuals")
        path.unlink(missing_ok=True)
    return None


def pick_web_image(runner, job, q, work, sc, prod, recent, window, strict: bool = True):
    """Foto HD com relevância obrigatória: coleta candidatos de buscas ligadas à cena, rejeita comercial/homônimo/contexto
    errado pelo metadado ANTES de baixar, compara todos (exato > genérico, maior score) e só então baixa o melhor.
    strict=False é o caminho de garantia: mesmas regras e mesmo histórico de repetição, mas a foto sai só como
    candidata (visual_verified False) e a cena fica em needs_review — metadado não aprova sozinho."""
    from selection_rules import canonical_source, context_category, scene_context, scene_queries, relevance, aspect_class, landscape_budget
    topic = prod.get("topic") or prod.get("title") or ""
    ctx = scene_context(sc, q)
    cat = context_category(topic, sc.get("narration") or "", ctx["query"]) if ctx["names"] else None
    ps = prod.get("settings") or {}
    w, h = (1080, 1920) if ps.get("format", "short") != "long" and (prod.get("aspect") or "9:16") != "16:9" else (1920, 1080)
    vertical = h > w
    hook = sc.get("idx", 0) == 0
    out = work / f"img_{sc['idx']:03d}.jpg"
    landscape_backup = None
    t0 = time.time()
    pool, seen_ids, reasons = [], set(), {}
    queries = scene_queries(ctx, q)
    for n_q, qq in enumerate(queries):
        try:
            cands = web_images(qq)
        except Exception as e:
            runner.log(job, f"cena {sc['idx'] + 1}: busca '{qq}' indisponível — {str(e)[:120]}", "warn", "visuals")
            continue
        for c in cands:
            canon = _web_photo_key(c)
            if c["id"] in seen_ids or canon in seen_ids or canon in recent[-window * 3:]:
                continue  # mesma imagem vinda de outra busca/endereço: não é avaliada nem baixada de novo
            seen_ids.update((c["id"], canon))
            r = relevance(c, ctx, cat)
            if not r["ok"]:
                reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
                continue
            pool.append((0 if r["match"] == "exact" else 1, -r["score"], n_q, c, r, qq))
        # Para cedo só com candidatos exatos suficientes; senão continua comparando nas próximas buscas.
        if sum(1 for x in pool if x[0] == 0) >= 3:
            break
    if reasons:
        runner.log(job, f"cena {sc['idx'] + 1}: candidatos rejeitados por motivo — " + ", ".join(f"{k}={v}" for k, v in sorted(reasons.items())), step="visuals")
    pool.sort(key=lambda x: x[:3])
    tried = 0
    for _, _, n_q, c, r, qq in pool:
        if tried >= 6:
            break
        # Reserva antes de baixar: outro worker que chegue à mesma foto é recusado aqui, sem download duplicado.
        if not _photo_claim(recent, _web_photo_key(c), sc["idx"], window * 3):
            continue
        tried += 1
        tmp = work / f"img_{sc['idx']:03d}_cand.jpg"
        downloaded = _download_image(c, tmp, runner, job, sc["idx"])
        if not downloaded:
            _photo_unclaim(recent, _web_photo_key(c), sc["idx"])
            continue
        r = {**r, **downloaded}
        cls = aspect_class(*_img_dims(tmp))
        if vertical and cls == "16:9":
            # Horizontal só como exceção: nunca no hook; guarda como reserva e procura vertical/quadrada.
            if landscape_backup is None:
                landscape_backup = (tmp.replace(work / f"img_{sc['idx']:03d}_land.jpg"), c, qq, r)
            else:
                tmp.unlink(missing_ok=True)
                _photo_unclaim(recent, _web_photo_key(c), sc["idx"])
            continue
        tmp.replace(out)
        runner.log(job, f"cena {sc['idx'] + 1}: foto {'aprovada' if strict else 'candidata de garantia, pendente de revisão'} ({cls}) busca '{qq}' [{n_q + 1}ª], relevância {r['reason']}, {len(pool)} candidatos válidos comparados, {time.time() - t0:.1f}s", step="visuals")
        if landscape_backup:
            landscape_backup[0].unlink(missing_ok=True)
        return _register_img(runner, prod, out, c, q, r, candidate=not strict)
    if landscape_backup:
        counter = prod.setdefault("_landscape_used", [0])
        total = len(prod.get("_scenes") or []) or 16
        with _LANDSCAPE_LOCK:
            allowed = counter[0] < landscape_budget(total)
            if allowed:
                counter[0] += 1
        path, c, qq, r = landscape_backup
        path.replace(out)
        if allowed and not hook:
            runner.log(job, f"cena {sc['idx'] + 1}: exceção 16:9 usada (sem alternativa vertical para '{qq}'), relevância {r['reason']}", "warn", "visuals")
            return _register_img(runner, prod, out, c, q, r, candidate=not strict)
        # Acima do limite de horizontais (ou no gancho): vira vertical com fundo desfocado — foto boa nunca é apagada.
        if _verticalize(out, w, h):
            runner.log(job, f"cena {sc['idx'] + 1}: foto 16:9 adaptada para vertical (fundo desfocado), relevância {r['reason']}", "info", "visuals")
            return _register_img(runner, prod, out, c, q, {**r, "adapted": "blur_vertical"}, candidate=not strict)
        out.unlink(missing_ok=True)
    runner.log(job, f"cena {sc['idx'] + 1}: nenhuma foto relevante ({cat or 'sem categoria'}) após {len(queries)} buscas ligadas à cena; sem aprovação por falta de opção", "warn", "visuals")
    return None


def _register_img(runner, prod, out, c, q, rel=None, candidate=False):
    meta = {"selection": {k: rel[k] for k in ("reason", "score", "match", "download_source", "download_url", "dimensions", "adapted") if k in rel}} if rel else {}
    meta["selection"] = {**(meta.get("selection") or {}), "photo_key": _web_photo_key(c), "photo_url": c["url"]}
    if candidate:
        # Garantia: elegível só por metadado — o checkpoint publica a cena como needs_review.
        meta["selection"] = {**(meta.get("selection") or {}), "visual_verified": False, "review_status": "pending", "guarantee": True}
    aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image", "source": "web", "source_url": c["page"],
                          "license": "Imagem da web — direitos do autor original; verifique antes de monetizar", "attribution": (c.get("text") or "web")[:200], "local_path": str(out), "description": q, "meta": meta})["id"]
    return {"id": aid, "key": _web_photo_key(c)}


_HOOK = r"\b(revela|revelou|segredo|segredos|que ninguém notou|ninguém|nunca|jamais|mexa|com|você|voce|não|nao|sabia|verdade|incrível|incrivel|chocante|mais forte|top \d+|\d+|o|a|os|as|de|do|da|dos|das|que|por|isso|quem|como|porque|why|the|of|secret|nobody|noticed)\b"


def _subject(topic: str) -> str:
    """Tira o gancho do título ('IRON MAN REVELA SEGREDO...' → 'Iron Man')."""
    import re as _re
    topic = _re.split(r"(?i)\b(gancho|[âa]ngulo)\s*:", topic)[0]
    topic = _re.sub(r"#\w+", " ", topic)
    names = [n for n in proper_names(topic) if n.lower() not in ("gancho", "ângulo", "angulo")]
    if names:
        return " ".join(names[:2]).title()
    t = _re.sub(_HOOK, " ", topic.lower())
    t = _re.sub(r"[^\wÀ-ÿ ]", " ", t)
    return " ".join(t.split()[:3]).title() or topic[:40]


_STOP = set("ele ela eles elas não nao isso esse essa sim já ja o a os as um uma de do da dos das e em no na nos nas com por para que se seu sua com sobre muito mais quando onde como the of and with in on at".split())
_VAGUE = set("expressao expressão chocado chocada anunciando dramatico dramático olhando cena momento close tensao tensão misterioso misteriosa sombrio epico épico conceito simbolizando representando enquanto frente".split())


def _anchor(sc: dict) -> str:
    """Âncora no protagonista: se a busca não cita ninguém, injeta o nome real citado na fala (nunca metáfora solta)."""
    q = sc.get("visual_query") or sc.get("narration", "")[:60]
    if proper_names(q):
        return q
    nm = list(dict.fromkeys(re.findall(r"\b[A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú'-]{2,}(?: [A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú'-]{2,})*", (sc.get("narration") or "")[1:])))
    return (" ".join(nm[:2]) + " " + q).strip() if nm else q


def _clean_q(q: str, topic: str = "") -> str:
    """Busca concreta preservando nomes, anos, ação e contexto (Fase 1); só remove palavras vazias e adjetivos poéticos."""
    words = [w for w in re.sub(r"[^\wÀ-ÿ' -]", " ", q).split() if (w.isdigit() and len(w) <= 4) or (w.lower() not in _STOP and w.lower() not in _VAGUE and (len(w) > 2 or (w.isupper() and len(w) == 2)))]
    return " ".join(list(dict.fromkeys(words))[:24]).strip()


def scene_query(sc: dict, topic: str = "") -> str:
    """Entidade real + ação visual (EN) + obra/universo + ano. A narração em PT só fornece nomes/anos,
    nunca verbos soltos; sem ação/visual_query a narração limpa é o último recurso."""
    d = sc.get("_direction") or sc.get("direction") or {}
    narr = sc.get("narration") or ""
    base = sc.get("visual_query") or ""
    action = d.get("action") or sc.get("visual_description") or ""
    from query_rules import INTERNATIONAL, english_context, translate_known
    # Topic decides niche elsewhere, never supplies query words. Scene-owned context only.
    international = bool(INTERNATIONAL.search(" ".join([base, action])) or re.search(r"(?i)\b(doctor strange|doutor estranho|sinister strange|multiverso|multiverse|wanda|thanos)\b", base + " " + action))
    if international:
        from selection_rules import _norm
        translations = {"doutor estranho": "Doctor Strange", "feiticeira escarlate": "Scarlet Witch",
            "nova iorque": "New York", "multiverso da loucura": "Multiverse of Madness",
            "guerra infinita": "Infinity War", "batalha em titan": "Titan battle",
            "conjura": "casting spells", "conjurando": "casting spells", "feitiços": "spells",
            "portais místicos": "magic portals", "olho de agamotto": "Eye of Agamotto",
            "versão corrompida": "Sinister Strange"}
        def translated(text):
            for pt, en in sorted(translations.items(), key=lambda item: -len(item[0])):
                text = re.sub(r"(?<!\w)" + re.escape(pt) + r"(?!\w)", en, text, flags=re.I)
            return translate_known(text)
        def clean_international(text):
            value = translated(text)
            # Untranslated prose cannot become an entity just by capitalization.
            if _looks_pt(text) or re.search(r"(?i)\b(conjura|abre|elimina|caminha|discutem|mundos|corpo|usando|sofrida|seriedade|terra|olhos)\b", text):
                from query_rules import TRANSLATIONS
                kept = []
                for pt, en in {**TRANSLATIONS, **translations}.items():
                    if re.search(r"(?<!\w)" + re.escape(_norm(pt)) + r"(?!\w)", _norm(text)):
                        kept.append(en)
                # Preserve known English entities/places already present in PT direction.
                for term in ("Doctor Strange", "Stephen Strange", "Sinister Strange", "Thanos", "Wanda", "Darkhold", "Dormammu", "Titan", "New York", "Steve Rogers", "Spider-Man", "Superman", "Batman", "Naruto", "DC Comics"):
                    if re.search(r"(?i)(?<!\w)" + re.escape(term) + r"(?!\w)", text):
                        kept.append(term)
                return " ".join(dict.fromkeys(kept))
            return value
        base = clean_international(base)
        extra = clean_international(action)
        years = re.findall(r"\b(?:19|20)\d{2}\b", " ".join([narr, action, base]))
        # Narration contributes years only; entities belong to the scene query/direction.
        return _clean_q(" ".join([base, extra, *years]))
    from selection_rules import name_phrases
    names = list(dict.fromkeys(n for part in (base, narr, action) for n in name_phrases(part)))[:2]
    years = list(dict.fromkeys(re.findall(r"\b(?:19|20)\d{2}\b", " ".join([narr, base, action]))))[:1]
    # visual_query (EN) primeiro; a ação do diretor complementa só se for em inglês
    # ação em PT: só substantivos/nomes/anos (obra, objeto, lugar), nunca verbos soltos
    en_action = action if action and not _looks_pt(action) else " ".join(
        w for w in (action or "").split() if not _re_verb.search(w.lower().strip(".,!?")))
    body = _clean_q(" ".join(x for x in [base, en_action] if x)) if (base or en_action) else _clean_q(action or narr[:80])
    low = body.lower()
    head = [n for n in names if n.lower() not in low]
    tail = [x for x in years if x.lower() not in low]
    return _clean_q(" ".join(head + [body] + tail)) or _clean_q(narr[:80])


_PT_MARK = re.compile(r"(?i)[ãõçáéíóúâêô]|\b(o|os|as|um|uma|do|da|dos|das|no|na|com|para|pelo|pela|que|não|ele|ela|seu|sua|em)\b")


_re_verb = re.compile(r"^[a-zà-ú]{2,}(ar|er|ir|ando|endo|indo|ou|ava|aram|eram)$")


def _looks_pt(t: str) -> bool:
    return len(_PT_MARK.findall(t or "")) >= 2



def _master_subs(out, link, work):
    """Legendas (auto) do vídeo base, grátis via yt-dlp: [(ini, fim, texto)] para casar fala × trecho."""
    import re as _re
    base = work / f"{out.stem}_subs"
    try:
        _ytdlp(["--skip-download", "--write-auto-subs", "--write-subs", "--sub-langs", "pt.*,en.*",
                "--sub-format", "vtt", "--no-playlist", "-o", str(base), link])
    except Exception:
        pass
    cues = []
    for f in sorted(work.glob(f"{base.name}*.vtt")):
        txt = f.read_text(encoding="utf-8", errors="ignore")
        for m in _re.finditer(r"(\d+):(\d+):([\d.]+) --> (\d+):(\d+):([\d.]+)[^\n]*\n(.+?)(?:\n\n|$)", txt, _re.S):
            a = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
            b = int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6])
            cues.append((a, b, _re.sub(r"<[^>]+>", "", m[7]).lower()))
        if cues:
            break
    return cues


def _scene_terms(sc) -> set:
    import re as _re
    txt = f"{sc.get('narration') or ''} {sc.get('visual_query') or ''}"
    names = {n.lower() for n in proper_names(txt)}
    words = {w for w in _re.findall(r"[a-zà-ú]{5,}", txt.lower())}
    return {"!" + n for n in names} | {"!" + w for n in names for w in n.split() if len(w) > 2} | words


def _shot_score(m, shot, terms) -> float:
    cues = (m.get("subs") or {}).get(str(shot[0]) if len(shot) == 3 else str(m["path"])) or []
    a, b = shot[-2], shot[-1]
    txt = " ".join(c[2] for c in cues if c[1] >= a - 1.5 and c[0] <= b + 1.5)
    if not txt:
        return 0.0
    names = {t for t in terms if t.startswith("!")}
    return float(sum((3 if t in names else 1) for t in terms if t.lstrip("!") in txt))


def _master_pack(runner, job, topic: str, work: Path, links: list | None = None, max_dur: float = MASTER_SHORT_CAP + MASTER_CAP_TOLERANCE) -> dict | None:
    """Baixa vídeo(s)-mestre (links do usuário ou busca do tema) e detecta os cortes reais com FFmpeg."""
    import re as _re, subprocess
    subs = {}
    if links:
        packs = []
        for i, link in enumerate(links[:2]):
            out = work / f"master_{i}.mp4"
            try:
                out.unlink(missing_ok=True)
                _ytdlp(["-f", VIDEO_FORMAT, "--merge-output-format", "mp4",
                        "--no-playlist", "-o", str(out), link])
            except Exception as ex:
                runner.log(job, f"vídeo base {i + 1}: não baixou ({str(ex)[:120]})", "warn", "visuals")
                continue
            if not out.exists():
                continue
            r = _subprocess(["ffmpeg", "-hide_banner", "-i", str(out), "-vf", "scale=-2:240,select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"],
                               capture_output=True, text=True)
            cuts = [float(x) for x in _re.findall(r"pts_time:([\d.]+)", r.stderr)]
            dm = _re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
            dur = int(dm[1]) * 3600 + int(dm[2]) * 60 + float(dm[3]) if dm else (cuts[-1] if cuts else 0)
            pts = [0.0] + cuts
            shots = [(out, a, b) for a, b in zip(pts, pts[1:] + [dur]) if b - a >= 1.0]
            subs[str(out)] = _master_subs(out, link, work)
            runner.log(job, f"vídeo base {i + 1}: {len(shots)} tomadas, {len(subs[str(out)])} falas legendadas", step="visuals")
            packs += shots
        if packs:
            # intercala os dois vídeos para distribuir pelo roteiro
            return {"path": None, "shots": packs, "used": set(), "vid": "base", "title": "vídeo base", "channel": "", "links": links, "user": True, "subs": subs}
        return None
    subj = _subject(topic)
    names = [n for n in proper_names(_re.split(r"(?i)\b(gancho|[âa]ngulo)\s*:", topic)[0]) if len(n) > 2]
    ents = list(dict.fromkeys([subj] + [n.title() for n in names]))[:2]
    runner.log(job, f"vídeo-mestre: assuntos = {ents}", step="visuals")
    runner.update(job, wait_reason="Baixando e escaneando vídeos base…")
    packs, got, pages = [], set(), []
    _anim = anim_niche(topic)
    for qi in range(2):
        ent = ents[qi % len(ents)]
        entries = []
        for q in ((" ".join(topic.split()[:8]) if qi == 0 else ent), f"{ent} movie scenes live action", f"{ent} filme cenas", f"{ent} live action edit"):
            try:
                entries += json.loads(_ytdlp(["--flat-playlist", "-J", f"ytsearch8:{q} {neg_terms(_anim)}"])).get("entries") or []
                entries = [x for x in entries if not banned_title(_anim).search(x.get("title") or "")]
            except Exception as e:
                runner.log(job, f"vídeo-mestre: busca '{q}' falhou ({str(e)[:100]})", "warn", "visuals")
            if len(entries) >= 4:
                break
        out = work / f"master_{len(pages)}.mp4"
        for e in entries:
            vid, dur = e.get("id"), e.get("duration") or 0
            if not vid or vid in got or (dur and (dur < 45 or dur > max_dur)):
                continue
            try:
                out.unlink(missing_ok=True)
                _ytdlp(["-f", VIDEO_FORMAT, "--merge-output-format", "mp4",
                        "--no-playlist", "-o", str(out), f"https://www.youtube.com/watch?v={vid}"])
            except Exception as ex:
                runner.log(job, f"vídeo-mestre {vid}: {str(ex)[:120]}", "warn", "visuals")
                continue
            if not out.exists() or out.stat().st_size < 100000:
                continue
            r = _subprocess(["ffmpeg", "-hide_banner", "-i", str(out), "-vf", "scale=-2:240,select='gt(scene,0.3)',showinfo", "-an", "-f", "null", "-"],
                               capture_output=True, text=True)
            cuts = [float(x) for x in _re.findall(r"pts_time:([\d.]+)", r.stderr)]
            dm = _re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
            d = int(dm[1]) * 3600 + int(dm[2]) * 60 + float(dm[3]) if dm else float(dur or (cuts[-1] if cuts else 0))
            pts = [0.0] + cuts
            shots = [(out, a, b) for a, b in zip(pts, pts[1:] + [d]) if b - a >= 1.0 and a > d * 0.03 and b < d * 0.97]
            shots = _gold_rank(out, shots)[:60]
            if not shots:
                continue
            got.add(vid)
            pages.append(f"https://www.youtube.com/watch?v={vid}")
            packs += shots
            subs[str(out)] = _master_subs(out, pages[-1], work)
            runner.log(job, f"vídeo-mestre {len(pages)}: {e.get('title', '')[:80]} — {len(shots)} tomadas", step="visuals")
            break
    if packs:
        return {"path": packs[0][0], "shots": packs, "used": set(), "vid": got and next(iter(got)) or "", "title": "vídeos-mestres", "channel": "YouTube",
                "links": pages, "auto": True, "subs": subs, "sources": {str(work / f"master_{i}.mp4"): pg for i, pg in enumerate(pages)}}
    return None


def _master_clip(runner, job, m: dict, sc: dict, vout: Path, prod: dict, used=None) -> dict | None:
    """Corta a cena de dentro de UMA tomada do mestre: início e fim ficam nos limites dela (folga MASTER_EDGE) e o
    trecho é reservado em UsedIntervals (o mesmo registro do YouTube e da garantia) antes do FFmpeg. Tomada menor
    que a fala não serve; extração inválida devolve a reserva. Até 3 tentativas locais."""
    need = _scene_secs(sc)
    reg = used if isinstance(used, UsedIntervals) else m.setdefault("_spans", UsedIntervals())
    srcof = lambda s: str(s[0]) if len(s) == 3 else str(m["path"])
    ln = lambda s: s[-1] - s[-2]

    def keyof(s):
        src, page = master_source(m, s)
        return page or str(src)

    def span(s):
        start = round(s[-2] + MASTER_EDGE, 2)
        return start, round(start + need, 2)

    with _SELECTION_LOCK:
        taken = m.setdefault("used", set())
        fits = lambda s: span(s)[1] + MASTER_EDGE <= s[-1] and reg.free(keyof(s), *span(s))
        free = [s for s in m["shots"] if s not in taken and fits(s)]
        if m.get("user") or m.get("auto"):
            # intercala os vídeos base: cena 1 no vídeo 1, cena 2 no vídeo 2...
            srcs = sorted({srcof(s) for s in m["shots"]})
            turn = m.get("turn", 0)
            m["turn"] = turn + 1
            if srcs:
                want = srcs[turn % len(srcs)]
                free.sort(key=lambda s: (srcof(s) != want, s[-2]))
        else:
            free.sort(key=lambda s: -ln(s))
        # Fala × trecho: tomada onde o personagem/assunto citado aparece na legenda do vídeo base vem primeiro
        terms = _scene_terms(sc)
        if terms and m.get("subs"):
            hit = sorted(((_shot_score(m, s, terms), s) for s in free), key=lambda x: -x[0])
            best = [s for sc_, s in hit if sc_ > 0][:3]
            if best:
                runner.log(job, f"cena {sc['idx'] + 1}: trecho casado com a fala", step="visuals")
                free = best + [s for s in free if s not in best]
    if not free and m.get("shots"):
        runner.log(job, f"cena {sc['idx'] + 1}: nenhuma tomada livre do vídeo-mestre cobre {need:.1f}s dentro dos próprios limites", step="visuals")
    for shot in free[:3]:
        start, end = span(shot)
        with _SELECTION_LOCK:
            if shot in taken or not reg.reserve(keyof(shot), start, end):
                continue
            taken.add(shot)
        src = shot[0] if len(shot) == 3 else m["path"]
        try:
            vout.unlink(missing_ok=True)
            _subprocess(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.2f}", "-i", str(src),
                            "-t", f"{need:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-an", str(vout)])
            ok = vout.exists() and vout.stat().st_size > 20000
            real = _clip_secs(vout) if ok else 0.0
        except BaseException:
            reg.release(keyof(shot), start, end)
            raise
        # Duração medida no arquivo: nunca passa da fala (tolerância de 1 quadro) nem do fim da tomada.
        if ok and real and (real > need + MASTER_FRAME or start + real > shot[-1]):
            ok = False
        if not ok:
            reg.release(keyof(shot), start, end)
            vout.unlink(missing_ok=True)
            runner.log(job, f"cena {sc['idx'] + 1}: tomada do mestre descartada (arquivo inválido ou fora da janela: {real:.2f}s)", "warn", "visuals")
            continue
        # Nem escolha da fonte nem histórico comprovam o conteúdo desta tomada.
        # Elegibilidade local; o checkpoint valida a resolução antes da publicação.
        selection = {"visual_verified": False, "review_status": "pending", "reason": "master_clip_not_visual_approval",
                     "interval": [start, round(start + (real or need), 2)], "shot": [shot[-2], shot[-1]],
                     "source_key": UsedIntervals.key(keyof(shot))}
        # S2-B: origem e intervalo absoluto do corte, para a verificação temporal enxergar o contexto externo (só lido com a flag).
        _TEMPORAL_SOURCES[Path(vout).name] = (str(src), list(selection["interval"]))
        if m.get("user") or m.get("auto"):
            i = int(Path(src).stem.split("_")[-1])
            return {"id": f"base{i}:{start:.1f}", "page": m["links"][i], "selection": selection}
        return {"id": f"master:{m['vid']}:{start:.1f}", "page": f"https://www.youtube.com/watch?v={m['vid']}&t={int(start)}", "selection": selection}
    return None



def _live_thumb(runner, src, asset_id, prod_id, idx):
    """Miniatura da cena para o painel. Nunca interrompe a produção."""
    try:
        src = Path(src)
        vid = src.with_name(src.stem.replace("img_", "vid_") + ".mp4")
        if vid.exists() and (not src.exists() or vid.stat().st_mtime >= src.stat().st_mtime):
            src = vid  # cena em vídeo: a miniatura sai do .mp4 real
        if not src.exists():
            return
        jpg = src.with_name(src.stem + "_live.jpg")
        _run(["ffmpeg", "-y", "-ss", "0.5", "-i", str(src), "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "7", str(jpg)])
        if not jpg.exists():
            _run(["ffmpeg", "-y", "-i", str(src), "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "7", str(jpg)])
        if not jpg.exists():
            return
        up = runner.api.call("upload_url", name=f"thumbs/{prod_id}-{idx}.jpg")
        r = requests.put(up["signed_url"], data=jpg.read_bytes(), headers={"Content-Type": "image/jpeg", "x-upsert": "true"}, timeout=30)
        r.raise_for_status()
        runner.api.call("set_asset_thumb", asset_id=asset_id, path=up["path"])
        jpg.unlink(missing_ok=True)
    except Exception:
        pass


from visual_checkpoint import CandidateRejected  # noqa: E402

MAX_VERIFY_CANDIDATES = 3      # vídeos reprovados pelo Gemini por cena antes de desistir (cada um: no máximo 2 chamadas)
_TEMPORAL_SOURCES: dict = {}   # nome do arquivo da cena -> (vídeo de origem, [início, fim] absolutos)
_SOURCE_DIGESTS: dict = {}


def _source_digest(path: Path) -> str:
    from visual_checkpoint import digest
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _SOURCE_DIGESTS:
        _SOURCE_DIGESTS[key] = digest(path)
    return _SOURCE_DIGESTS[key]


def temporal_verify_enabled(runner, settings=None, job=None) -> bool:
    """config.json decide quando traz um booleano (True liga, False desliga no PC). Sem ele, vale a configuração do dono
    vinda do servidor (ai.verify_media) e jobs de piloto controlado ficam fora. O servidor continua sendo a autoridade."""
    local = (getattr(runner, "cfg", None) or {}).get("temporal_verify")
    if isinstance(local, bool):
        return local
    if ((job or {}).get("payload") or {}).get("pilot_mode") is True:
        return False
    return ((settings or {}).get("ai") or {}).get("verify_media") is True


def _temporal_client(runner, work, settings=None, job=None):
    if not temporal_verify_enabled(runner, settings, job):
        return None
    import verify_client  # importado só com a flag ligada: o caminho padrão não muda
    return verify_client.VerifyClient(runner.api.url, getattr(runner.api, "_headers", {}), Path(work) / ".temporal_verify",
                                      slots=_FFMPEG_SLOTS)


def temporal_protected(sc: dict, prod: dict) -> str | None:
    """Escolha humana (mídia manual, opção travada, manual_lock, user_set) nunca passa pela verificação automática."""
    ps = prod.get("settings") or {}
    if (ps.get("scene_media") or {}).get(str(sc.get("idx"))):
        return "scene_media"
    if sc.get("_plan_choice"):
        return "plan_choice"
    plan = prod.get("production_plan")
    rows = [sc] + [r for r in ((plan.get("scenes") if isinstance(plan, dict) else None) or [])
                   if isinstance(r, dict) and r.get("idx") == sc.get("idx")]
    return "manual_lock" if any(r.get("manual_lock") or r.get("user_set") for r in rows) else None


def _temporal_verifier(runner, job, sc, prod, image_only, client):
    """Verificador do vídeo escolhido para a cena, ou None (flag desligada, canal só de imagens, cena protegida).
    Só muda o estado de revisão do vídeo já selecionado: nunca troca a mídia nem libera foto em video_only."""
    if client is None or image_only or temporal_protected(sc, prod):
        return None
    import verify_client
    from visual_checkpoint import digest

    def verifier(path, selection):
        import hashlib
        path = Path(path)
        if sc.get("_verify_rejected", 0) >= MAX_VERIFY_CANDIDATES:
            # Limite de candidatos da cena: não gasta mais chamadas; o vídeo segue só como candidato para revisão humana.
            return {**selection, "visual_verified": False, "review_status": "pending",
                    "temporal": {"decision": "NEEDS_REVIEW", "notes": ["candidate_cap"]}}
        src, iv = _TEMPORAL_SOURCES.get(path.name) or (None, None)
        sel = selection.get("interval")
        if src and sel and [float(x) for x in sel] == [float(x) for x in iv] and Path(src).is_file():
            # Corte de um vídeo de origem local: verifica na origem, com timestamps absolutos e quadros de fora da
            # janela (contexto e sonda de borda). Quadro OUTSIDE continua sem poder comprovar a ação.
            target, window, scope = Path(src), (float(iv[0]), float(iv[1])), "source"
            dur = media.duration(target)
            sha = hashlib.sha256(f"{_source_digest(target)}:{window[0]:.3f}:{window[1]:.3f}".encode()).hexdigest()
        else:
            # Sem origem local (trecho baixado já cortado): só o clipe, sem contexto externo e sem sonda de borda.
            dur = media.duration(path)
            target, window, scope, sha = path, (0.0, dur), "clip", digest(path)
        res = client.verify_candidate(
            job_id=job["id"], production_id=prod["id"], scene_idx=sc["idx"], media_path=target, media_sha256=sha,
            window=window, duration_s=dur,
            request={"subject": prod.get("topic") or "", "action": sc.get("visual_query") or sc.get("narration") or "",
                     "context": sc.get("narration") or ""},
            dna={"media_rule": (sc.get("_dna") or {}).get("media_rule") or (prod.get("settings") or {}).get("media_rule")})
        approved = res["decision"] == "APPROVED"
        sc["_verify_n"] = sc.get("_verify_n", 0) + 1
        sc.setdefault("_verify_first", res["decision"])
        sc["_verify_last"] = res["decision"]
        if res["decision"] == "REJECTED":
            _TEMPORAL_SOURCES.pop(path.name, None)  # o substituto não herda a origem do candidato reprovado
        runner.log(job, f"cena {sc['idx'] + 1}: verificação temporal {res['decision']} ({res['http_calls']} chamada(s))",
                   "info" if approved else "warn", "visuals")
        return {**selection, "visual_verified": approved, "review_status": "approved" if approved else "pending",
                "temporal": {**verify_client.summary(res), "scope": scope}}
    return verifier


def stage5_metrics(scenes, scene_secs, client, total_s) -> dict:
    """Medições reais da execução (nada estimado): tempos por cena, tempo no Gemini, candidatos, chamadas e tokens."""
    secs = list(scene_secs.values())
    st = getattr(client, "stats", None) or {}
    verified = [sc for sc in scenes if sc.get("_verify_first")]
    verify_s = float(st.get("seconds", 0.0))
    return {"total_s": round(total_s, 1), "scenes": len(secs), "avg_scene_s": round(sum(secs) / len(secs), 1) if secs else 0.0,
            "search_s": round(max(0.0, sum(secs) - verify_s), 1), "verify_s": round(verify_s, 1),
            "candidates": sum(sc.get("_verify_n", 0) for sc in scenes), "http_calls": getattr(client, "http_calls", 0) if client else 0,
            "cache_hits": st.get("cache_hits", 0), "tokens_in": st.get("tokens_in", 0), "tokens_out": st.get("tokens_out", 0),
            "verified_scenes": len(verified), "first_try_approved": sum(sc["_verify_first"] == "APPROVED" for sc in verified),
            "replaced": sum(1 for sc in verified if sc.get("_verify_n", 0) > 1 and sc.get("_verify_last") == "APPROVED"),
            "halted": (getattr(client, "halted", None) or {}).get("code")}


def pick_visuals(runner, job, ctx) -> None:

    s, work, prod = ctx["settings"], ctx["work"], ctx["prod"]
    w, h = ctx["w"], ctx["h"]
    orientation = "portrait" if h > w else "landscape" if w > h else "square"
    key = None  # Pexels removido: banco genérico não combina com os canais de referência
    pxb = None  # Pixabay removido: banco genérico só gerava recusas
    window = s["visuals"].get("avoid_repeat_window", 4)
    uploads = [a for a in ctx["assets"] if a["source"] == "upload" and a["kind"] == "image" and a.get("storage_path")]
    recent = _Recent()
    yt_used = UsedIntervals()
    ai_used = 0
    topic = prod.get("topic") or prod.get("title") or ""
    image_only = bool((prod.get("settings") or {}).get("image_only"))
    master = None
    total = len(ctx["scenes"])
    state_lock = threading.RLock()
    progress_lock = threading.Lock()
    completed = [0]
    workers = max(1, min(4, int(runner.cfg.get("visual_workers", 4))))
    prod["_scenes"] = ctx["scenes"]
    prod.setdefault("_landscape_used", [0])
    def valid(path):
        return _video_ok(path) if path.suffix == ".mp4" else _img_ok(path)
    import plan_options as _po
    _plan = ctx.get("production_plan")
    _pdir = ((_plan or {}).get("direction") or {}) if isinstance(_plan, dict) else {}
    _dna = {k: (_pdir.get(k) or {}).get("value") if isinstance(_pdir.get(k), dict) else _pdir.get(k) for k in ("media_rule", "hook_media", "avg_shot_s")}
    _pscenes = {p.get("idx"): p for p in ((_plan or {}).get("scenes") or [])} if isinstance(_plan, dict) else {}
    for sc in ctx["scenes"]:
        sc["_direction"] = (_pscenes.get(sc["idx"]) or {}).get("direction") or {}
        sc["_dna"] = _dna
        sc["_topic"] = topic
        ch = _po.locked_choice(_plan, sc["idx"])
        if ch:
            sc["_plan_choice"] = ch
    plan_opts: dict = {}
    plan_lock = threading.Lock()
    checkpoints = {sc["id"]: SceneCheckpoint(ctx, sc, lambda path, sc=sc:
                   valid(path) and (path.suffix == ".mp4" or not dna_video_only(sc, prod))) for sc in ctx["scenes"]}
    def require_visual_review():
        unverified = [sc["idx"] + 1 for sc in ctx["scenes"] if sc.get("status") == "needs_review"]
        if unverified:
            raise media.MediaError("Etapa 5 aguardando revisão visual humana: cenas " +
                                   ", ".join(map(str, unverified)) + "; candidatos não comprovam personagem/ação.")
    pending = []
    for sc in ctx["scenes"]:
        cp = checkpoints[sc["id"]]
        if cp.discarded:
            runner.log(job, f"cena {sc['idx'] + 1}: checkpoint descartado ({cp.discarded}) — a cena será selecionada de novo", "warn", "visuals")
        recovered = cp.recover(ctx["assets"])
        if recovered:
            _restore_photo_history(recent, cp, ctx["assets"])
            try:
                cp.finish(runner, job, recovered)
                completed[0] += 1
                if recovered.suffix == ".mp4":
                    recent.append(cp.record.get("asset_id"))
                if recovered.suffix == ".mp4":
                    kept = cp.record.get("asset") or next((a for a in ctx["assets"] if a["id"] == cp.record.get("asset_id")), None) or {}
                    yt_used.seed(kept.get("source_url"), _scene_secs(sc))
                runner.log(job, f"cena {sc['idx'] + 1}: checkpoint reaproveitado, sem download", step="visuals")
                continue
            except Exception as exc:
                cp.fail(exc)
        pending.append(sc)
    reused = completed[0]
    if not pending:
        runner.update(job, wait_reason=f"Mídia: {total}/{total} concluídas; {reused} reaproveitadas; 0 falhas")
        require_visual_review()
        return
    needs_selection = any(checkpoints[sc["id"]].recover(ctx["assets"]) is None for sc in pending)
    links = [u for u in ((prod.get("settings") or {}).get("source_urls") or []) if u][:2] if needs_selection else []
    if master is None and links:
        master = _master_pack(runner, job, topic, work, links) or False
    # Vídeo-mestre só para personagem único; listas/vários nomes buscam cena a cena.
    if needs_selection and master is None and not image_only and runner.cfg.get("master_video", True):
        # Protagonista lido do roteiro (corrige tema digitado errado, ex.: "deadpol" -> Deadpool).
        from collections import Counter
        _cnt = Counter(n for x in ctx["scenes"] for n in set(proper_names(x.get("visual_query") or "")))
        _scene_txt = " ".join((x.get("visual_query") or "") for x in ctx["scenes"])
        _hero = _cnt.most_common(1)[0][0] if _cnt else ""
        _pop = is_pop(topic, topic) or is_pop(_scene_txt, _hero)
        _single = len(set(proper_names(topic))) <= 1 and len(_cnt) <= 3
        if _pop and _single:
            master = _master_pack(runner, job, _hero or topic, work, max_dur=master_max_seconds((prod.get("settings") or {}).get("target_seconds") or 0, w > h)) or False
            if master:
                master["hero"] = _hero
        else:
            master = False
    def process_scene(n_sc, sc, work, runner):
        # Every scene owns its numbered files; only shared selection/publication is locked.
        print(f"[visuals] worker: cena {n_sc} de {total}")
        out = work / f"img_{sc['idx']:03d}.jpg"
        chosen = None
        # Mídia escolhida pelo usuário no editor: usa ela e não busca outra.
        mine = next((a for a in ctx["assets"] if a["id"] == sc.get("asset_id") and a.get("storage_path")), None)
        manual = ((prod.get("settings") or {}).get("scene_media") or {}).get(str(sc["idx"]))
        if manual or mine:
            path = manual or mine["storage_path"]
            kind = "image" if str(path).lower().endswith((".jpg", ".jpeg", ".png", ".webp")) else "video"
            if kind == "image" and dna_video_only(sc, prod):
                raise NoMedia(f"cena {sc['idx'] + 1}: no_video_found — DNA video_only proíbe fotografia manual")
            target = out if kind == "image" else work / f"vid_{sc['idx']:03d}.mp4"
            url = runner.api.call("download_url", path=path)["url"]
            _download(url, target)
            if mine and mine.get("storage_path") == path:
                chosen = {"id": mine["id"]}
            else:
                aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": kind,
                                      "source": "upload", "storage_path": path, "local_path": str(target)})["id"]
                chosen = {"id": aid}
            runner.log(job, f"cena {sc['idx'] + 1}: usando mídia escolhida por você", step="visuals")
            return chosen
        choice = sc.get("_plan_choice")
        vid = _po.video_id((choice or {}).get("url"))
        if vid:
            vout = work / f"vid_{sc['idx']:03d}.mp4"
            # Lazy download: só agora baixa o trecho da opção B que você escolheu.
            if _stream_slice(vid, 5.0, _scene_secs(sc), vout) and _video_ok(vout):
                aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "video", "source": "youtube", "source_url": choice["url"],
                                      "license": "Trecho curto do YouTube — direitos desconhecidos; verifique antes de monetizar",
                                      "local_path": str(vout), "description": "opção B escolhida no editor", "meta": {"selection": {"reason": "manual_b"}}})["id"]
                runner.log(job, f"cena {sc['idx'] + 1}: usando a opção B que você escolheu", step="visuals")
                return {"id": aid, "key": f"b:{vid}", "kind": "video", "source": "youtube", "url": choice["url"], "query": "opção B"}
            runner.log(job, f"cena {sc['idx'] + 1}: opção B escolhida não baixou — seguindo a busca normal", "warn", "visuals")
        research = _po.research_query(prod, sc["idx"])
        q0 = _clean_q(research, topic) if research else scene_query(sc, topic)
        runner.log(job, f"cena {sc['idx'] + 1}: busca '{q0}'" + (f" (DNA: {sc['_dna'].get('media_rule')})" if (sc.get('_dna') or {}).get('media_rule') else ""), step="visuals")
        if research:
            runner.log(job, f"cena {sc['idx'] + 1}: nova busca pedida no editor: '{research}'", step="visuals")
        # Cena de "ruptura": cita alguém que não está no tema → busca fora do mestre.
        off_topic = not (master and master.get("user")) and any(nm not in (topic + " " + str((master or {}).get("hero") or "")).lower() for nm in proper_names(q0))
        if master and not off_topic:
            while sc.get("_verify_rejected", 0) < MAX_VERIFY_CANDIDATES:
                c = _master_clip(runner, job, master, sc, work / f"vid_{sc['idx']:03d}.mp4", prod, yt_used)
                if not c:
                    break
                try:
                    aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "video", "source": "youtube", "source_url": c["page"],
                                          "license": "Trecho curto do YouTube — uso transformativo/comentário; verifique antes de monetizar",
                                          "attribution": f"{master['channel']} — {master['title']}"[:200], "local_path": str(work / f"vid_{sc['idx']:03d}.mp4"), "description": q0,
                                          "meta": {"selection": c["selection"]}})["id"]
                except CandidateRejected:
                    runner.log(job, f"cena {sc['idx'] + 1}: trecho do vídeo-mestre reprovado na verificação visual — tentando outra tomada "
                                    f"({sc.get('_verify_rejected', 0)}/{MAX_VERIFY_CANDIDATES})", "warn", "visuals")
                    continue
                chosen = {"id": aid, "key": c["id"]}
                runner.log(job, f"cena {sc['idx'] + 1}: trecho do vídeo-mestre", step="visuals")
                break
        if not chosen and (is_pop(q0, topic) or image_only):
            # Cultura pop / filmes / famosos: bancos de estoque não têm isso — vai direto no YouTube e na web.
            chosen = _web_pick(runner, job, q0, work, sc, prod, recent, window, yt_used)
        for src in ([] if chosen else s["visuals"]["prefer"]):
            if dna_video_only(sc, prod):
                continue  # fontes restantes são fotografias; vídeos já foram pesquisados acima
            if src == "upload" and uploads:
                # Acervo: prefere uma mídia sua que combine com o assunto da cena; se nenhuma combinar, usa outra ainda não usada.
                q_lib = sc.get("visual_query") or sc.get("visual_description") or sc["narration"][:60]
                cands = [u for u in uploads if u["id"] not in recent[-window:]]
                fit = [u for u in cands if relevant(q_lib, " ".join([u.get("description") or "", str((u.get("meta") or {}).get("tags") or "")]))]
                a = next((u for u in fit + [u for u in cands if u not in fit] if _photo_claim(recent, u["id"], sc["idx"], window)), None)
                if a:
                    url = runner.api.call("download_url", path=a["storage_path"])["url"]
                    _download(url, out)
                    chosen = {"id": a["id"]}
            elif src == "pexels" and key:
                q = sc.get("visual_query") or sc["narration"][:60]
                try:
                    vids = pexels_videos(key, q, orientation)
                except Exception as e:
                    vids = []
                    runner.log(job, f"Pexels vídeos: {e}", "warn", "visuals")
                for v in vids:
                    pid = f"pexelsv:{v['id']}"
                    f = _best_file(v.get("video_files", []), w, h)
                    if pid in recent[-window * 3:] or not f:
                        continue
                    vout = work / f"vid_{sc['idx']:03d}.mp4"
                    _download(f["link"], vout)
                    if not vision_ok(runner, job, vout, sc, prod):
                        recent.append(pid)
                        continue
                    aid = runner.api.call("create_asset", asset={
                        "production_id": prod["id"], "kind": "video", "source": "pexels", "source_url": v["url"],
                        "license": "Pexels License (uso gratuito, atribuição opcional)", "attribution": f"Vídeo de {v['user']['name']} no Pexels",
                        "local_path": str(vout), "description": q})["id"]
                    chosen = {"id": aid, "key": pid}
                    break
                if chosen:
                    break
                for ph in ([] if (prod.get("settings") or {}).get("video_only") else pexels_search(key, q, orientation)):
                    pid = f"pexels:{ph['id']}"
                    if pid in recent[-window * 3:]:
                        continue
                    _download(ph["src"]["large2x"], out)
                    if not vision_ok(runner, job, out, sc, prod):
                        recent.append(pid)
                        continue
                    aid = runner.api.call("create_asset", asset={
                        "production_id": prod["id"], "kind": "image", "source": "pexels", "source_url": ph["url"],
                        "license": "Pexels License (uso gratuito, atribuição opcional)", "attribution": f"Foto de {ph['photographer']} no Pexels",
                        "local_path": str(out), "description": q})["id"]
                    chosen = {"id": aid, "key": pid}
                    break
            if src == "pexels" and not chosen and pxb:
                q = sc.get("visual_query") or sc["narration"][:60]
                chosen = _pixabay(runner, job, pxb, q, orientation, w, h, work, sc, prod, recent, window)
            if src == "pexels" and not chosen and not is_pop(q0, topic):
                chosen = _web_pick(runner, job, q0, work, sc, prod, recent, window, yt_used)
            if src == "pexels" and not chosen and not is_pop(q0, topic):
                # Openverse/Flickr traz bichos e fotos amadoras: nunca para filmes, séries, novelas ou famosos.
                q = sc.get("visual_query") or sc["narration"][:60]
                chosen = _open_pick(runner, job, q, work, sc, prod, recent, window, open_order(q, prod.get("topic") or ""))
            elif src == "ai_image" and s["ai"]["allow_ai_images"] and not (job.get("payload") or {}).get("pilot_mode"):
                aspect = (prod.get("settings") or {}).get("aspect_override") or prod["aspect"]
                nonlocal ai_used
                with state_lock:
                    used_ai = ai_used
                    ai_used += 1
                r = runner.api.call("ai_image", job_id=job["id"], prompt=sc.get("visual_description") or sc["narration"], aspect=aspect, used=used_ai)
                if r.get("b64"):
                    out.write_bytes(base64.b64decode(r["b64"]))
                    aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "image", "source": "ai_image", "license": "Gerada por IA", "local_path": str(out), "description": sc.get("visual_description")})["id"]
                    chosen = {"id": aid}
            if chosen:
                break
        if not chosen and master:
            # garantia de mídia: tomada livre do mestre, só como candidata (revisão visual obrigatória).
            # O corte fica dentro da própria tomada e o trecho entra no registro de intervalos da produção.
            need = _scene_secs(sc)
            span = {}

            def _reserve(p):
                src, page = master_source(master, p)
                start = round(p[-2] + MASTER_EDGE, 2)
                if not yt_used.reserve(page or str(src), start, start + need):
                    return False
                span.update(src=src, page=page, start=start)
                return True

            with _SELECTION_LOCK:
                pick = free_master_shot(master, need, _reserve)
            if pick is None:
                runner.log(job, f"cena {sc['idx'] + 1}: tomadas do vídeo-mestre esgotadas (nenhuma livre cobre {need:.1f}s sem invadir outra cena; sem reutilização automática)", "warn", "visuals")
                raise NoMedia(f"cena {sc['idx'] + 1}: master_exhausted — sem tomadas livres no vídeo-mestre; revise a cena")
            a, msrc, page = span["start"], span["src"], span["page"]
            vout = work / f"vid_{sc['idx']:03d}.mp4"
            _subprocess(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{a:.2f}", "-i", str(msrc),
                     "-t", f"{need:.2f}", "-c:v", "libx264", "-preset", "veryfast", "-an", str(vout)])
            real = _clip_secs(vout) if vout.exists() else 0.0
            if _video_ok(vout) and 0 < real <= need + MASTER_FRAME and a + real <= pick[-1]:
                runner.log(job, f"cena {sc['idx'] + 1}: tomada do mestre candidata {a:.2f}–{a + real:.2f}s (tomada {pick[-2]:.2f}–{pick[-1]:.2f}s) — revisão visual obrigatória", "warn", "visuals")
                try:
                    aid = runner.api.call("create_asset", asset={"production_id": prod["id"], "kind": "video", "source": "youtube",
                                          "source_url": (f"{page}&t={int(a)}" if page else f"https://www.youtube.com/watch?v={master['vid']}&t={int(a)}"),
                                          "license": "Trecho curto do YouTube — uso transformativo/comentário; verifique antes de monetizar",
                                          "attribution": f"{master['channel']} — {master['title']}"[:200], "local_path": str(vout), "description": q0,
                                          "meta": {"selection": {"reason": "master_guarantee_candidate", "interval": [a, round(a + real, 2)],
                                                                 "shot": [pick[-2], pick[-1]], "source_key": UsedIntervals.key(page or str(msrc))}}})["id"]
                    chosen = {"id": aid, "key": f"master:{master['vid']}:{a:.1f}"}
                except CandidateRejected:
                    vout.unlink(missing_ok=True)
                    runner.log(job, f"cena {sc['idx'] + 1}: tomada de garantia reprovada na verificação visual", "warn", "visuals")
            else:
                yt_used.release(page or str(msrc), a, a + need)
                vout.unlink(missing_ok=True)
                runner.log(job, f"cena {sc['idx'] + 1}: tomada do mestre descartada (arquivo inválido ou fora da janela: {real:.2f}s)", "warn", "visuals")
        if not chosen and not dna_video_only(sc, prod):
            # Garantia final: nova tentativa de foto com o MESMO histórico de repetição; sai só como candidata (needs_review).
            try:
                chosen = pick_web_image(runner, job, q0, work, sc, prod, recent, window, strict=False)
            except Exception as e:
                runner.log(job, f"foto de garantia: {e}", "warn", "visuals")
        # Nunca empresta a foto de outra cena: sem mídia própria, a cena falha de forma explícita e vai para revisão.
        if not chosen:
            if dna_video_only(sc, prod):
                raise NoMedia(f"cena {sc['idx'] + 1}: no_video_found — nenhum vídeo adequado (DNA video_only)")
            raise NoMedia(f"cena {sc['idx'] + 1}: nenhuma mídia adequada; tente novamente ou escolha uma mídia")
        recent.confirm(sc["idx"], chosen.get("key") or chosen["id"])
        return chosen

    finals = {}
    scene_secs: dict = {}
    t_stage = time.monotonic()

    def run_scene(sc):
        try:
            _run_scene(sc)
        except BaseException:
            recent.abandon(sc["idx"])  # cena falhou: as mídias reservadas por ela voltam a ficar livres
            raise

    def _run_scene(sc):
        _check_cancel()
        cp = checkpoints[sc["id"]]
        recovered = cp.recover(ctx["assets"])
        if recovered:
            _restore_photo_history(recent, cp, ctx["assets"])
            finals[sc["idx"]] = cp.finish(runner, job, recovered)
            return
        # Only unfinished staging is disposable; published scene files are never deleted here.
        for name in (f"vid_{sc['idx']:03d}.mp4", f"img_{sc['idx']:03d}.jpg"):
            (cp.stage / name).unlink(missing_ok=True)
        for key in ("file", "sha256", "asset", "asset_id"):
            cp.record.pop(key, None)
        cp.begin()
        cp.verifier = _temporal_verifier(runner, job, sc, prod, image_only, tverify)
        t_scene = time.monotonic()
        try:
            chosen = process_scene(sc["idx"] + 1, sc, cp.stage, SelectionRunner(runner, cp))
        except CandidateRejected as rejected:
            raise NoMedia(f"cena {sc['idx'] + 1}: candidates_rejected — nenhum candidato passou na verificação visual") from rejected
        finally:
            scene_secs[sc["idx"]] = time.monotonic() - t_scene
        path = cp.stage / cp.record["file"] if cp.record.get("file") else cp.stage / f"vid_{sc['idx']:03d}.mp4"
        if not cp.record.get("file") and (not path.exists() or not valid(path)):
            path = cp.stage / f"img_{sc['idx']:03d}.jpg"
        cp.capture(path, asset_id=chosen["id"])
        final = cp.finish(runner, job, path)
        finals[sc["idx"]] = final
        with plan_lock:
            if sc.get("status") == "visual_ok":
                plan_opts[sc["idx"]] = _po.option_a(chosen["id"], "video" if final.suffix == ".mp4" else "image",
                                                 chosen.get("query") or _anchor(sc), chosen.get("source") or "agente", chosen.get("url"))
        _live_thumb(runner, work / f"img_{sc['idx']:03d}.jpg", chosen["id"], prod["id"], sc["idx"])

    tverify = _temporal_client(runner, work, s, job)  # None quando desligada no PC, no servidor ou em piloto
    failures = []
    CANCEL.clear()
    runner.update(job, wait_reason=f"Mídia: {reused}/{total} concluídas; {reused} reaproveitadas; até {workers} workers reais")
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="visual")
    try:
        futures = {pool.submit(run_scene, sc): sc for sc in pending}
        for future in as_completed(futures):
            sc = futures[future]
            try:
                future.result()
            except Cancelled:
                continue
            except Exception as exc:
                failures.append((sc["idx"], str(exc), isinstance(exc, NoMedia)))
                checkpoints[sc["id"]].fail(exc)
                sc["status"], sc["asset_id"] = "needs_review", None
                try:
                    runner.api.call("update_scene", scene_id=sc["id"], fields={"status": "needs_review", "asset_id": None})
                except Exception as publication_error:
                    runner.log(job, f"cena {sc['idx'] + 1}: revisão não publicada — {publication_error}", "error", "visuals")
                runner.log(job, f"cena {sc['idx'] + 1}: falha isolada — {exc}", "error", "visuals")
            else:
                completed[0] += 1
            with progress_lock:
                runner.update(job, wait_reason=f"Mídia: {completed[0]}/{total} concluídas; {reused} reaproveitadas; {len(failures)} falhas; até {workers} workers")
    except BaseException:
        # Cancelado/pausado: para os workers e mata FFmpeg/yt-dlp em andamento, sem esperar terminar.
        CANCEL.set()
        pool.shutdown(wait=False, cancel_futures=True)
        kill_children()
        raise
    pool.shutdown(wait=True)
    mt = stage5_metrics(ctx["scenes"], scene_secs, tverify, time.monotonic() - t_stage)
    runner.log(job, f"Etapa 5 medições: {mt['total_s']}s no total; {mt['scenes']} cenas, média {mt['avg_scene_s']}s; busca/download {mt['search_s']}s; "
                    f"Gemini {mt['verify_s']}s, {mt['candidates']} candidatos, {mt['http_calls']} chamadas, {mt['cache_hits']} do cache, "
                    f"{mt['tokens_in']} tokens; aprovados na 1ª tentativa {mt['first_try_approved']}/{mt['verified_scenes']}; "
                    f"substituídos com sucesso {mt['replaced']}" + (f"; verificação suspensa ({mt['halted']})" if mt["halted"] else ""), step="visuals")
    publish_plan_options(runner, job, prod, ctx, plan_opts, image_only)
    # Falha de rede/painel: a produção volta e refaz só essas cenas. Busca esgotada: segue com mídia provisória marcada.
    hard = [(i, e) for i, e, nomedia in failures if not nomedia]
    if hard:
        raise RuntimeError("Etapa 5 incompleta: " + "; ".join(f"cena {i + 1}: {err}" for i, err in sorted(hard)))
    if failures:
        for sc in ctx["scenes"]:
            name = checkpoints[sc["id"]].record.get("file")
            path = checkpoints[sc["id"]].work / name if name else None
            if sc["idx"] not in finals and sc.get("status") == "visual_ok" and path and path.is_file():
                finals[sc["idx"]] = path
        fill_failed_scenes(runner, job, prod, ctx, checkpoints, finals, [(i, e) for i, e, _ in failures])
    require_visual_review()


def publish_plan_options(runner, job, prod, ctx, plan_opts, image_only):
    """Grava A (aprovada) e B (corte cinematográfico, só metadados) no plano. Nunca para a produção."""
    if not plan_opts:
        return
    import plan_options as _po
    by_idx = {sc["idx"]: sc for sc in ctx["scenes"]}
    b: dict = {}
    if not image_only:
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="plan_b") as ex:
            futs = {ex.submit(_po.search_b, _ytdlp, _anchor(by_idx[i]), (a or {}).get("url"), BANNED_TITLE): i for i, a in plan_opts.items() if i in by_idx}
            for f in as_completed(futs):
                try:
                    b[futs[f]] = f.result()
                except Exception:
                    b[futs[f]] = None
    scenes = [{"idx": i, "options": [o for o in (a, b.get(i)) if o]} for i, a in sorted(plan_opts.items())]
    try:
        runner.api.call("plan_options", production_id=prod["id"], scenes=scenes)
        runner.log(job, f"opções A/B no editor: {len(scenes)} cenas com A, {sum(1 for x in b.values() if x)} com B", step="visuals")
    except Exception as e:
        runner.log(job, f"opções A/B não publicadas ({e}) — o vídeo segue normalmente", "warn", "visuals")


def fill_failed_scenes(runner, job, prod, ctx, checkpoints, finals, failures):
    """Cena sem mídia aprovada NUNCA recebe mídia de outra cena: fica needs_review (sem asset) com o motivo,
    e a produção para antes do render para revisão humana — falha visível, nunca sucesso falso."""
    by_idx = {sc["idx"]: sc for sc in ctx["scenes"]}
    for idx, err in sorted(failures):
        sc = by_idx[idx]
        reason = "no_video_found" if "no_video_found" in str(err) else "no_media_found"
        sc["asset_id"], sc["status"] = None, "needs_review"
        try:
            runner.api.call("update_scene", scene_id=sc["id"], fields={"asset_id": None, "status": "needs_review"})
        except Exception as publication_error:
            runner.log(job, f"cena {idx + 1}: revisão não publicada — {publication_error}; diagnóstico original: {err}", "error", "visuals")
        runner.log(job, f"cena {idx + 1}: needs_review ({reason}) — {str(err)[:200]}", "warn", "visuals")
    raise media.MediaError("Etapa 5 aguardando revisão: " + "; ".join(f"cena {i + 1}" for i, _ in sorted(failures))
                           + " sem mídia adequada. Escolha a mídia no editor ou use Buscar de novo e retome.")