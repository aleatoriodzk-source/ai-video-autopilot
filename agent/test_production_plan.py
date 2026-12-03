import production_plan as pp

def plan(**over):
    p = {"version": 2, "revision": 1, "direction": {"hook_media": {"value": "video", "from": "measured"}},
         "scenes": [{"idx": 0, "intent": "hook", "media": {"want": "video", "manual_lock": False, "options": []}},
                    {"idx": 1, "intent": "build", "media": {"want": "any", "manual_lock": True, "options": [{"branch": "A", "rights": "unknown"}]}}]}
    p.update(over); return p

def test_valid_plan_loads_and_reports_locks():
    p, lines = pp.load({"production_plan": plan(), "production_plan_meta": {"origin": "stored_v2"}})
    assert p is not None and "1 travada" in lines[0]
    assert pp.hook_wants_video(p) is True and pp.is_locked(p, 1) and not pp.is_locked(p, 0)

def test_missing_or_invalid_plan_falls_back_without_error():
    assert pp.load({})[0] is None
    assert pp.load({"production_plan": plan(version=1)})[0] is None
    assert pp.hook_wants_video(None) is None

def test_rejects_three_ab_options_and_bad_rights():
    bad = plan(); bad["scenes"][1]["media"]["options"] = [{"branch": "A"}] * 3
    assert any("2 opções" in e for e in pp.validate(bad))
    bad2 = plan(); bad2["scenes"][1]["media"]["options"] = [{"branch": "A", "rights": "fair_use"}]
    assert pp.validate(bad2)
