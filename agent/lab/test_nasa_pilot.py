"""Contrato offline do piloto NASA; não chama redes nem modelos."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import bench_executor as bench


def test_nasa_catalog_is_explicit_and_does_not_replace_legacy():
    assert len(bench.SCENARIOS) == 11
    assert bench.SCENARIOS[0]["id"] == "p1_tobey_train"
    assert bench.SCENARIOS[5]["pool"] == ["spiderman_dance"]
    assert len(bench.NASA_SCENARIOS) == 2
    positive, negative = bench.NASA_SCENARIOS
    assert positive["scene"] == negative["scene"]
    assert positive["scene"]["subjects"] == ["Scott Kelly"]
    assert positive["scene"]["subject_aliases"] == {}
    assert positive["scene"]["media_rule"] == "video_only"
    assert positive["expect"]["candidate"] == "nasa_water_paddles"
    assert negative["pool"] == ["nasa_lettuce"]
    assert negative["expect"]["status"] == "needs_review"
    assert all(not s["reference"]["human_verified"] for s in bench.NASA_SCENARIOS)
    assert all(m["source"] == bench.NASA_BASE + m["file"] for m in bench.NASA_MEDIA.values())


def test_nasa_offline_runs_only_two_without_requesting_llm(tmp_path):
    def forbidden(*args):
        raise AssertionError("offline nunca solicita modelo")
    report = bench.run_all("offline", forbidden, mdir=tmp_path / "empty", out_dir=tmp_path,
                           scenarios=bench.NASA_SCENARIOS)
    assert report["summary"]["scenarios"] == 2
    assert report["summary"]["executed"] == report["summary"]["multimodal_real"] == 0
    assert [r["id"] for r in report["scenarios"]] == [s["id"] for s in bench.NASA_SCENARIOS]
    assert all(r["blocked_by"].startswith("media_missing") for r in report["scenarios"])


def test_nasa_real_refused_before_model_creation(monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("modelo não deve ser criado antes do gabarito humano")
    monkeypatch.setattr(bench.lab, "Gemini", forbidden)
    assert bench.main(["real", "--pilot", "nasa", "--i-authorize-gemini"]) == 2
    assert "confirmação humana" in capsys.readouterr().out