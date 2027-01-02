"""S2-A: núcleo temporal offline da Etapa 5. Sem rede, sem IA e sem vídeo: as respostas do avaliador são
construídas aqui (sintéticas) e os cenários reproduzem as janelas do piloto NASA (duração 64,898 s)."""
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import temporal_verifier as tv

DUR = 64.898
FIELDS = {f: True for f in tv.MATCH_FIELDS}


def resp(decision, visible=(), elsewhere=(), partial=(), evidence=None, **kw):
    cited = list(visible) + list(partial) if evidence is None else list(evidence)
    return {"decision": decision, "confidence": "high", "action_visible_timestamps_s": list(visible),
            "action_elsewhere_timestamps_s": list(elsewhere), "action_partial_timestamps_s": list(partial),
            "visual_evidence": [{"timestamp_s": t, "observed": "x"} for t in cited], "uncertainty": "gaps between frames",
            **FIELDS, **kw}


def plan(window, inside_n=8, outside_n=4, probe=(), dur=DUR):
    s = tv.plan_samples(window, dur, inside_n, outside_n, probe_edges=probe)
    return s, [x["t"] for x in s if x["zone"] == tv.INSIDE], [x["t"] for x in s if x["zone"] == tv.OUTSIDE]


def check(window, r, samples, dur=DUR):
    return tv.verify(r, samples, window, dur)


# ---- planejamento ----
def test_plan_labels_every_sample_by_its_own_position_and_is_deterministic():
    s, ins, out = plan([40, 57])
    assert s == tv.plan_samples([40, 57], DUR, 8, 4) and [x["t"] for x in s] == sorted({x["t"] for x in s})
    assert len(ins) == 8 and all(40 <= t <= 57 for t in ins) and len(out) == 4 and not any(40 <= t <= 57 for t in out)
    assert {x["role"] for x in s if x["zone"] == tv.OUTSIDE} == {"context"}
    whole, ins, out = plan(None, 0, 12, dur=203.392)
    assert len(ins) == 12 and not out


def test_border_probes_straddle_the_edge_with_strict_labels():
    p = tv.border_probes([35, 39], DUR, ("end",))
    assert [x["t"] for x in p] == [37.5, 38.0, 38.5, 39.0, 39.5, 40.0, 40.5]
    assert [x["zone"] for x in p] == [tv.INSIDE] * 4 + [tv.OUTSIDE] * 3 and {x["role"] for x in p} == {"probe"}
    both = tv.border_probes([35, 39], DUR)
    assert {x["t"]: x["zone"] for x in both}[34.5] == tv.OUTSIDE and {x["t"]: x["zone"] for x in both}[35.0] == tv.INSIDE
    assert tv.border_probes([0, 10], DUR, ("start",)) == [] and tv.border_probes([50, 70], DUR, ("end",)) == []
    assert tv.border_probes(None, DUR) == []


# ---- ação dentro × fora da janela ----
def test_action_proven_by_two_frames_inside_the_window_is_approved():
    s, ins, _ = plan([40, 57])
    v = check([40, 57], resp("APPROVED", ins[2:5]), s)
    assert v["decision"] == "APPROVED" and v["notes"] == [] and v["confidence"] == "high"
    assert v["dimensions"] == {"subject": True, "action": True, "context": True} and v["evidence"]["inside_action"] == ins[2:5]
    assert check([40, 57], resp("APPROVED", ins[:1]), s)["decision"] == "NEEDS_REVIEW"        # um quadro não comprova


def test_outside_frames_never_prove_the_window():
    s, ins, out = plan([10, 30], outside_n=6)
    for d in tv.DECISIONS:
        for r in (resp(d, visible=out), resp(d, elsewhere=out), resp(d, visible=out[:1] + ins[:1]),
                  resp(d, visible=out, evidence=ins), resp(d, elsewhere=out, evidence=ins)):
            v = check([10, 30], r, s)
            assert v["decision"] != "APPROVED" and v["dimensions"]["action"] is not True, (d, r)
    v = check([10, 30], resp("APPROVED", visible=out), s)
    assert v["evidence"]["inside_action"] == [] and v["evidence"]["outside_action"] == out
    assert "action_only_outside_window" in v["notes"] and any("action_cited_outside_window" in n for n in v["notes"])


def test_action_far_after_the_window_keeps_a_grounded_rejection():
    for window, n_out in (([10, 25], 4), ([10, 30], 6)):       # janelas de b7 e b2
        s, ins, out = plan(window, outside_n=n_out)
        v = check(window, resp("REJECTED", elsewhere=out[-1:], evidence=ins, action_match=False), s)
        assert v["decision"] == "REJECTED" and v["dimensions"] == {"subject": True, "action": False, "context": True}


# ---- transição junto ao limite final (b8) ----
def test_transition_next_to_the_end_edge_asks_for_a_border_probe():
    s, ins, out = plan([35, 39])
    after = min(t for t in out if t > 39)
    assert ins[-1] == 38.75 and after > 45                     # a amostragem original não observa 38,75–45 s
    v = check([35, 39], resp("REJECTED", elsewhere=[after], evidence=ins, action_match=False), s)
    assert v["decision"] == "NEEDS_MORE_ANALYSIS" and any("ambiguous_transition" in n for n in v["notes"])
    assert [p["t"] for p in v["probe"]] == [37.5, 38.0, 38.5, 39.0, 39.5, 40.0, 40.5]
    assert [p["zone"] for p in v["probe"]] == [tv.INSIDE] * 4 + [tv.OUTSIDE] * 3
    v = check([35, 39], resp("REJECTED", partial=ins[-2:], evidence=ins, action_match=False), s)  # uma raquete + esfera
    assert v["decision"] == "NEEDS_MORE_ANALYSIS" and all(p["edge"] == "end" for p in v["probe"])
    v = check([35, 39], resp("REJECTED", partial=ins[:2], evidence=ins, action_match=False), s)
    assert v["decision"] == "NEEDS_MORE_ANALYSIS" and all(p["edge"] == "start" for p in v["probe"])


def test_after_the_probe_the_edge_is_settled_or_goes_to_a_human():
    s, ins, out = plan([35, 39], probe=("end",))
    assert 39.0 in ins and 39.5 in out
    neg = [t for t in ins if t != 39.0]
    # ação começa só depois do fim (39,5 s em diante): rejeição confirmada, nunca aprovação
    v = check([35, 39], resp("REJECTED", elsewhere=[39.5, 40.0, 40.5], evidence=ins, action_match=False), s)
    assert v["decision"] == "REJECTED" and v["probe"] == []
    assert check([35, 39], resp("APPROVED", visible=[39.5, 40.0, 40.5]), s)["decision"] == "NEEDS_REVIEW"
    # ação parcial ou em um único quadro exatamente no limite: a sonda não resolve, decide um humano
    for r in (resp("REJECTED", visible=[39.0], elsewhere=[39.5], evidence=neg, action_match=False),
              resp("REJECTED", partial=[38.5, 39.0], elsewhere=[39.5], evidence=neg, action_match=False)):
        v = check([35, 39], r, s)
        assert v["decision"] == "NEEDS_REVIEW" and any("ambiguous_after_border_probe" in n for n in v["notes"])
    assert check([35, 39], resp("APPROVED", visible=[39.0]), s)["decision"] == "NEEDS_REVIEW"


# ---- dimensões independentes ----
def test_right_identity_with_wrong_action_is_not_approved():
    s, ins, _ = plan([10, 25])
    v = check([10, 25], resp("REJECTED", evidence=ins, action_match=False), s)
    assert v["decision"] == "REJECTED" and v["dimensions"] == {"subject": True, "action": False, "context": True}
    assert check([10, 25], resp("APPROVED", visible=ins[:3], action_match=False), s)["decision"] == "NEEDS_REVIEW"
    v = check([10, 25], resp("APPROVED", evidence=ins), s)     # sujeito e contexto certos, nenhuma ação citada
    assert v["decision"] == "NEEDS_REVIEW" and v["dimensions"] == {"subject": True, "action": None, "context": True}


def test_right_action_with_wrong_context_is_not_approved():
    s, ins, _ = plan([40, 57])
    v = check([40, 57], resp("APPROVED", visible=ins[:3], context_match=False), s)
    assert v["decision"] == "NEEDS_REVIEW" and v["dimensions"] == {"subject": True, "action": True, "context": False}
    v = check([40, 57], resp("REJECTED", visible=ins[:3], context_match=False), s)
    assert v["decision"] == "REJECTED" and v["dimensions"]["action"] is True
    v = check([40, 57], resp("REJECTED", visible=ins[:3], action_match=False), s)   # rejeita a ação que ela mesma cita
    assert v["decision"] == "NEEDS_REVIEW" and "rejected_but_action_cited_inside_window" in v["notes"]


def test_motion_is_not_a_dimension():
    s, ins, _ = plan([40, 57])
    assert check([40, 57], resp("APPROVED", ins[:2], motion="low", motion_score=0.01), s)["decision"] == "APPROVED"
    assert check([40, 57], resp("APPROVED", motion="high", motion_score=0.99, evidence=ins), s)["decision"] == "NEEDS_REVIEW"


# ---- amostragem, timestamps e ausência de evidência ----
def test_insufficient_sampling_never_decides():
    one = [{"t": 41.0, "zone": tv.INSIDE}, {"t": 5.0, "zone": tv.OUTSIDE}, {"t": 60.0, "zone": tv.OUTSIDE}]
    for r in (resp("APPROVED", [41.0]), resp("REJECTED", evidence=[41.0], action_match=False)):
        v = check([40, 57], r, one)
        assert v["decision"] == "NEEDS_MORE_ANALYSIS" and any("insufficient_sampling" in n for n in v["notes"]) and v["confidence"] == "low"
    none = [x for x in one if x["zone"] == tv.OUTSIDE]
    for r in (resp("APPROVED", [5.0, 60.0]), resp("REJECTED", action_match=False), resp("NEEDS_MORE_ANALYSIS")):
        assert check([40, 57], r, none)["notes"] == ["no_frames_inside_window"] and check([40, 57], r, none)["decision"] == "NEEDS_REVIEW"
    assert check([40, 57], resp("APPROVED"), [])["decision"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("bad", [
    {"t": float("nan"), "zone": "INSIDE"}, {"t": -1.0, "zone": "OUTSIDE"}, {"t": "abc", "zone": "INSIDE"}, {"t": True, "zone": "INSIDE"},
    {"t": 90.0, "zone": "OUTSIDE"}, {"t": 42.0, "zone": "INSIDE"}, {"t": 43.0, "zone": "OUTSIDE"}, {"t": 5.0, "zone": "INSIDE"},
    {"t": 44.0, "zone": "MAYBE"}, "44.0"])
def test_invalid_sent_timestamps_go_to_review(bad):
    s = [{"t": 41.0, "zone": tv.INSIDE}, {"t": 42.0, "zone": tv.INSIDE}, bad]
    for r in (resp("APPROVED", [41.0, 42.0]), resp("REJECTED", evidence=[41.0, 42.0], action_match=False)):
        v = check([40, 57], r, s)
        assert v["decision"] == "NEEDS_REVIEW" and v["notes"][0].startswith("invalid_samples")


def test_invalid_returned_timestamps_and_windows_go_to_review():
    s, ins, out = plan([40, 57])
    for r in (resp("APPROVED", ins[:2] + [99.0]), resp("APPROVED", ins[:2], evidence=[12.34]), resp("APPROVED", ins[:2] + ["x"]),
              resp("REJECTED", evidence=ins[:2] + [48.9], action_match=False), resp("NEEDS_MORE_ANALYSIS", evidence=[77.0]),
              resp("REJECTED", evidence=ins, elsewhere=ins[:1], action_match=False), resp("APPROVED", ins[:3], partial=ins[:1]),
              {**resp("APPROVED", ins[:2]), "action_visible_timestamps_s": "41, 42"}):
        assert check([40, 57], r, s)["decision"] == "NEEDS_REVIEW", r
    for w in ([57, 40], [40, 40], [-1, 5], [70, 80], [40], "40-57", [None, 5]):
        v = tv.verify(resp("APPROVED", ins[:2]), s, w, DUR)
        assert v["decision"] == "NEEDS_REVIEW" and v["notes"][0].startswith("invalid_window"), w
    assert tv.verify(resp("APPROVED", ins[:2]), s, [40, 57], 0)["decision"] == "NEEDS_REVIEW"


def test_absence_of_evidence_never_approves_or_rejects():
    s, ins, _ = plan([40, 57])
    for r in (None, [], {}, "APPROVED", {"decision": "approved"}, {"decision": ["APPROVED"]}):
        v = check([40, 57], r, s)
        assert v["decision"] == "NEEDS_REVIEW" and "contract_violation" in v["notes"][0]
    assert check([40, 57], {"decision": "APPROVED"}, s)["decision"] == "NEEDS_REVIEW"
    assert check([40, 57], {"decision": "REJECTED"}, s)["decision"] == "NEEDS_REVIEW"
    v = check([40, 57], resp("REJECTED", action_match=False), s)                       # nenhum quadro citado
    assert v["decision"] == "NEEDS_REVIEW" and any("rejected_without_evidence" in n for n in v["notes"])
    v = check([40, 57], resp("REJECTED", evidence=ins), s)                             # nenhuma dimensão incompatível
    assert v["decision"] == "NEEDS_REVIEW" and "rejected_without_incompatible_dimension" in v["notes"]
    v = check([40, 57], resp("REJECTED", evidence=ins, action_match=None), s)
    assert v["decision"] == "NEEDS_REVIEW"


# ---- confiança × cobertura ----
def test_confidence_is_capped_by_temporal_coverage():
    s, ins, _ = plan([0, 60], inside_n=2, outside_n=1)
    v = check([0, 60], resp("APPROVED", ins), s)
    assert v["confidence"] == "low" and v["coverage"] < 0.1 and any("confidence_capped_by_coverage" in n for n in v["notes"])
    v = check([0, 60], resp("REJECTED", evidence=ins, action_match=False), s)
    assert v["decision"] == "REJECTED" and v["confidence"] == "low"                    # rejeição sem alta confiança
    whole, ins, _ = plan(None, 0, 12, dur=203.392)                                     # janela de b1: 12 quadros em 203 s
    v = tv.verify(resp("REJECTED", evidence=ins[:4], action_match=False), whole, None, 203.392)
    assert v["decision"] == "REJECTED" and v["confidence"] == "low"
    s, ins, _ = plan([40, 57])
    assert check([40, 57], resp("APPROVED", ins[:2], confidence="medium"), s)["confidence"] == "medium"
    v = check([40, 57], resp("APPROVED", ins[:2], confidence="certain"), s)
    assert v["confidence"] == "low" and "invalid_confidence" in v["notes"]


def test_verifier_is_deterministic_and_standalone():
    s, ins, out = plan([35, 39])
    r = resp("REJECTED", elsewhere=out[-2:], evidence=ins, action_match=False)
    assert check([35, 39], r, s) == check([35, 39], r, list(reversed(s)))
    src = Path(tv.__file__).read_text(encoding="utf-8")
    imports = [l.strip() for l in src.splitlines() if l.startswith(("import ", "from "))]
    assert imports == ["from __future__ import annotations", "import math"]
    for f in ("visuals.py", "visual_checkpoint.py", "agent.py"):       # produção só chega ao núcleo por verify_client
        assert "import temporal_verifier" not in (Path(tv.__file__).parent / f).read_text(encoding="utf-8", errors="ignore")
