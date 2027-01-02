"""Per-scene durable selection journal; no database/schema changes."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


class CandidateRejected(Exception):
    """Vídeo reprovado pela verificação visual: não é publicado; quem escolheu busca um substituto (com limite)."""


class SceneCheckpoint:
    def __init__(self, ctx, scene, valid):
        self.scene, self.valid = scene, valid
        self.verifier = None  # S2-B: só existe quando a flag temporal_verify está ligada e a cena não é manual
        self.work = ctx["work"]
        key = hashlib.sha256(str(scene["id"]).encode()).hexdigest()[:24]
        self.path = self.work / ".visual_checkpoints" / f"{key}.json"
        self.stage = self.work / ".visual_pending" / key
        try:
            self.record = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(self.record, dict):
                self.record = {}
        except (OSError, ValueError):
            self.record = {}
        previous = self.record
        requested = scene.get("asset_id")
        if requested == previous.get("asset_id"):
            requested = previous.get("requested_asset")
        ps = ctx["prod"].get("settings") or {}
        # Generated asset IDs and worker counters are outputs, not selection inputs.
        inputs = {"production": ctx["prod"]["id"], "scene": {k: scene.get(k) for k in
                  ("id", "idx", "narration", "visual_query")},
                  "requested_asset": requested, "settings": {k: ps.get(k) for k in
                  ("source_mode", "scene_media", "image_only", "format")},
                  "vertical": ctx["h"] > ctx["w"], "topic": ctx["prod"].get("topic")}
        if ps.get("source_mode") == "reference":
            ref = ctx.get("source_reference") or {}
            inputs["reference"] = {"id": ref.get("id"), "urls": ref.get("urls"), "base_captions": ps.get("base_captions")}
        inputs["settings"]["scene_media"] = (ps.get("scene_media") or {}).get(str(scene["idx"]))
        # Só entra na assinatura quando existe: produções antigas não perdem cenas prontas.
        research = (ps.get("scene_research") or {}).get(str(scene["idx"]))
        if research:
            inputs["research"] = research
        choice = scene.get("_plan_choice")
        if choice:
            inputs["plan_choice"] = choice
        signature = hashlib.sha256(json.dumps(inputs, sort_keys=True, default=str).encode()).hexdigest()
        self.matches = previous.get("signature") == signature
        # Journal de outra assinatura, ou pedido explícito sem journal que o comprove, nunca é adotado em silêncio.
        explicit = bool(inputs["settings"]["scene_media"] or research or choice)
        self.discarded = (None if self.matches else "assinatura diferente da cena atual" if previous.get("signature")
                          else "pedido explícito sem registro" if explicit else None)
        if not self.matches:
            self.record = {"signature": signature, "requested_asset": requested,
                           "scene_id": scene["id"], "idx": scene["idx"], "attempts": 0, "state": "pending"}
        self.stage.mkdir(parents=True, exist_ok=True)

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(self.record, fh, ensure_ascii=False, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(self.path)

    def begin(self):
        self.record.update(state="running", attempts=self.record.get("attempts", 0) + 1, error=None)
        self.save()

    def capture(self, path, asset_id=None, asset=None):
        if not self.valid(path):
            raise RuntimeError(f"cena {self.scene['idx'] + 1}: mídia ilegível ou abaixo da resolução mínima")
        self.record.update(state="selected", file=path.name, sha256=digest(path), asset_id=asset_id)
        if asset is not None:
            self.record["asset"] = asset
        self.matches = True
        self.save()

    def recover(self, assets):
        intent = self.record.get("asset")
        if self.matches and intent and not self.record.get("asset_id"):
            candidates = [a for a in assets if all(a.get(k) == intent.get(k) for k in
                          ("production_id", "local_path", "kind", "source", "source_url", "description"))]
            if len(candidates) == 1:
                self.record["asset_id"] = candidates[0]["id"]
                self.save()
        name = self.record.get("file")
        if self.matches and name:
            # Complete an interrupted, journaled trim before checking the published file.
            trimmed = self.work / (Path(name).stem + "_trim.mp4")
            if self.record.get("trim") and trimmed.is_file() and digest(trimmed) == self.record.get("sha256") and self.valid(trimmed):
                trimmed.replace(self.work / name)
            for path in (self.work / name, self.stage / name):
                if path.is_file() and digest(path) == self.record.get("sha256") and self.valid(path):
                    return path
        # Adopt only a published legacy scene, never an unregistered leftover download.
        # Disco + banco: cena publicada (visual_ok + asset do próprio arquivo) só é adotada quando não existe journal
        # nem pedido explícito (mídia manual, pesquisa do editor, opção travada) — produções antigas seguem prontas.
        if self.discarded:
            return None
        if self.scene.get("status") == "visual_ok" and self.scene.get("asset_id"):
            asset = next((a for a in assets if a["id"] == self.scene["asset_id"]), None)
            if asset:
                if not self.matches:
                    self.record.update(state="pending", attempts=0)
                    self.matches = True
                for name in (f"vid_{self.scene['idx']:03d}.mp4", f"img_{self.scene['idx']:03d}.jpg"):
                    path = self.work / name
                    if asset.get("local_path") == str(path) and path.is_file() and self.valid(path):
                        self.capture(path, self.scene["asset_id"], asset=asset)
                        return path
        return None

    def finish(self, runner, job, path):
        self.record["publication_attempts"] = self.record.get("publication_attempts", 0) + 1
        aid = self.record.get("asset_id")
        if not aid:
            asset = self.record.get("asset")
            if not asset:
                raise RuntimeError("checkpoint sem identificação da mídia")
            aid = runner.api.call("create_asset", asset=asset)["id"]
            self.record["asset_id"] = aid
            self.save()
        canonical = self.work / path.name
        if path != canonical:
            # Record hash before promotion; recovery accepts either side of the atomic move.
            path.replace(canonical)
        selection = ((self.record.get("asset") or {}).get("meta") or {}).get("selection") or {}
        # Vídeo exige verificação visual; foto só vai para revisão quando foi marcada como candidata (garantia).
        verified = selection.get("visual_verified")
        status = "needs_review" if (verified is not True if canonical.suffix == ".mp4" else verified is False) else "visual_ok"
        other = self.work / (f"img_{self.scene['idx']:03d}.jpg" if canonical.suffix == ".mp4"
                             else f"vid_{self.scene['idx']:03d}.mp4")
        other.unlink(missing_ok=True)
        if self.scene.get("asset_id") != aid or self.scene.get("status") != status:
            runner.api.call("update_scene", scene_id=self.scene["id"], fields={"asset_id": aid, "status": status})
        self.scene.update(asset_id=aid, status=status)
        self.record.update(state="completed", error=None)
        self.save()
        return canonical

    def fail(self, exc):
        self.record.update(state="failed", error=str(exc)[:2000])
        self.save()


class SelectionApi:
    """Journal a chosen local file before registration, preserving it across API failures."""
    def __init__(self, api, checkpoint):
        self.api, self.checkpoint = api, checkpoint

    def call(self, action, **kw):
        if action != "create_asset":
            return self.api.call(action, **kw)
        asset = dict(kw["asset"])
        if asset.get("kind") == "video":
            meta = dict(asset.get("meta") or {})
            meta["selection"] = {**(meta.get("selection") or {}), "visual_verified": False, "review_status": "pending"}
            asset["meta"] = meta
        path = Path(asset["local_path"])
        verifier = getattr(self.checkpoint, "verifier", None)
        if verifier is not None and asset.get("kind") == "video":
            # O verificador só devolve visual_verified True com APPROVED do núcleo temporal; qualquer falha mantém revisão.
            try:
                asset["meta"]["selection"] = verifier(path, dict(asset["meta"]["selection"]))
            except Exception as e:  # noqa: BLE001
                asset["meta"]["selection"] = {**asset["meta"]["selection"], "visual_verified": False, "review_status": "pending",
                                              "temporal": {"decision": "NEEDS_REVIEW", "error": {"code": "verifier_failure", "class": type(e).__name__}}}
            if (asset["meta"]["selection"].get("temporal") or {}).get("decision") == "REJECTED":
                # Só REJECTED troca de candidato; erro, limite ou dúvida continuam como revisão do próprio candidato.
                scene = self.checkpoint.scene
                scene["_verify_rejected"] = scene.get("_verify_rejected", 0) + 1
                raise CandidateRejected(f"cena {scene.get('idx', 0) + 1}: candidato reprovado na verificação visual")
        # Published metadata always points to the eventual canonical scene file.
        asset["local_path"] = str(self.checkpoint.work / path.name)
        self.checkpoint.capture(path, asset=asset)
        result = self.api.call(action, asset=asset)
        self.checkpoint.record["asset_id"] = result["id"]
        self.checkpoint.save()
        return result


class SelectionRunner:
    def __init__(self, runner, checkpoint):
        self.runner = runner
        self.api = SelectionApi(runner.api, checkpoint)

    def __getattr__(self, name):
        return getattr(self.runner, name)