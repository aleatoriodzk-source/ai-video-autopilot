"""Benchmark offline/simulado do caminho real _web_pick, sem rede ou Gemini.

Reproduzir: python3 benchmarks/stage5_offline.py --repeats 30
Os dublês S3 substituem busca, arquivos de vídeo, FFmpeg e respostas Gemini.
Os tempos medem apenas CPU/arquivos locais do harness, não uma produção real.
"""
import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from test_stage5_s3_replace import setup


def benchmark(repeats=30):
    cases = {"aprovacao_inicial": ["APPROVED"],
             "substituicao": ["REJECTED", "APPROVED"],
             "limite_revisao": ["REJECTED"] * 3,
             "falha_revisao": [{"code": "timeout", "class": "timeout"}]}
    rows = []
    for case, decisions in cases.items():
        for iteration in range(repeats):
            with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
                pick, sc, api, client, served, photos, runner = setup(Path(folder), patch, decisions)
                rejected_at = []
                original_log = runner.log

                def log(*args, **kwargs):
                    if "buscando substituto" in args[1]:
                        rejected_at.append(time.perf_counter())
                    original_log(*args, **kwargs)

                runner.log = log
                start = time.perf_counter()
                result = pick()
                end = time.perf_counter()
                assert not photos and all(a["kind"] == "video" for a in api.created)
                assert len(client.calls) == len(decisions) == len(served)
                assert sc.get("_verify_rejected", 0) == decisions.count("REJECTED")
                assert (result is None) == (case == "limite_revisao")
                if case in ("aprovacao_inicial", "substituicao"):
                    assert api.created[0]["meta"]["selection"]["visual_verified"] is True
                if case == "falha_revisao":
                    assert api.created[0]["meta"]["selection"]["temporal"]["decision"] == "NEEDS_REVIEW"
                rows.append({"caso": case, "iteracao": iteration + 1,
                             "tempo_cena_ms": (end - start) * 1000,
                             "tempo_substituicao_ms": (end - rejected_at[0]) * 1000 if case == "substituicao" else None,
                             "candidatos": len(served), "reprovacoes": sc.get("_verify_rejected", 0),
                             "chamadas_simuladas": len(client.calls)})
    summary = []
    for case in cases:
        samples = [r for r in rows if r["caso"] == case]
        substitutions = [r["tempo_substituicao_ms"] for r in samples if r["tempo_substituicao_ms"] is not None]
        summary.append({"caso": case, "cenas": len(samples),
                        "tempo_medio_cena_ms": statistics.mean(r["tempo_cena_ms"] for r in samples),
                        "tempo_total_cenas_ms": sum(r["tempo_cena_ms"] for r in samples),
                        "candidatos": sum(r["candidatos"] for r in samples),
                        "reprovacoes": sum(r["reprovacoes"] for r in samples),
                        "chamadas_simuladas": sum(r["chamadas_simuladas"] for r in samples),
                        "tempo_medio_substituicao_ms": statistics.mean(substitutions) if substitutions else None})
    return {"modo": "offline/simulado", "chamadas_reais_gemini": 0,
            "metodo": "sequencial; perf_counter; preparação fora do cronômetro; sem rede, FFmpeg ou mídia real",
            "nao_comprova": "latência Gemini, produção real, ganho contra versão anterior ou meta de 5–15 minutos",
            "tempo_total_cenas_ms": sum(r["tempo_cena_ms"] for r in rows),
            "resumo": summary, "amostras": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=30)
    args = parser.parse_args()
    if not 1 <= args.repeats <= 1000:
        parser.error("--repeats deve estar entre 1 e 1000")
    print(json.dumps(benchmark(args.repeats), indent=2, ensure_ascii=False))