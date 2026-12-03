import { describe, it, expect } from "vitest";
import { buildPlan, applySceneChoices, ProductionPlan } from "./production-plan";

const prod = { id: "p1", aspect: "9:16", style_id: null, reference_id: null, settings: {} };
const scenes = [0, 1, 2].map((idx) => ({ idx, narration: `cena ${idx}`, asset_id: `a${idx}`, duration_s: 3 }));

describe("escolhas A/B do editor", () => {
  it("escolher B trava a cena e não mexe nas outras", () => {
    const p = buildPlan(prod, scenes, null);
    const n = applySceneChoices(p, [{ idx: 1, asset_id: "b1", branch: "B", locked: true }]);
    expect(n.scenes[1]!.media.active).toEqual({ asset_id: "b1", branch: "B" });
    expect(n.scenes[1]!.media.manual_lock).toBe(true);
    expect(n.scenes[0]).toEqual(p.scenes[0]);
    expect(n.revision).toBe(p.revision + 1);
    expect(ProductionPlan.safeParse(n).success).toBe(true);
  });
  it("destravar libera a cena para o robô", () => {
    const p = applySceneChoices(buildPlan(prod, scenes, null), [{ idx: 0, asset_id: "a0", branch: "A", locked: true }]);
    expect(applySceneChoices(p, [{ idx: 0, asset_id: "a0", branch: "A", locked: false }]).scenes[0]!.media.manual_lock).toBe(false);
  });
  it("trava manual sobrevive à regeneração do Creative Director", () => {
    const p = applySceneChoices(buildPlan(prod, scenes, null), [{ idx: 2, asset_id: "x9", branch: "B", locked: true }]);
    const again = buildPlan(prod, scenes, null, p);
    expect(again.scenes[2]!.media.active.asset_id).toBe("x9");
    expect(again.scenes[2]!.media.manual_lock).toBe(true);
  });
});
