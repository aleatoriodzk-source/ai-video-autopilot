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

import { mergeAgentOptions } from "./production-plan";
const A = { branch: "A" as const, kind: "image" as const, asset_id: "a1", url: null, preview_url: null, query: "q", lang: "pt" as const, source: "web", rights: "unknown" as const, verification: "unverified" as const, score: null };
const B = { ...A, branch: "B" as const, kind: "video" as const, asset_id: null, url: "https://www.youtube.com/watch?v=abcdefghijk", source: "youtube" };

describe("opções A/B do agente", () => {
  it("grava A e B e ativa A quando a cena não está travada", () => {
    const n = mergeAgentOptions(buildPlan(prod, scenes, null), [{ idx: 1, options: [A, B] }]);
    expect(n.scenes[1]!.media.options.map((o) => o.branch)).toEqual(["A", "B"]);
    expect(n.scenes[1]!.media.active).toEqual({ asset_id: "a1", branch: "A" });
    expect(ProductionPlan.safeParse(n).success).toBe(true);
  });
  it("B igual a A é descartada (não inventa segunda opção)", () => {
    const n = mergeAgentOptions(buildPlan(prod, scenes, null), [{ idx: 0, options: [{ ...A, url: B.url }, B] }]);
    expect(n.scenes[0]!.media.options.map((o) => o.branch)).toEqual(["A"]);
  });
  it("escolha manual nunca é trocada pelo agente", () => {
    const p = applySceneChoices(buildPlan(prod, scenes, null), [{ idx: 2, asset_id: null, branch: "B", locked: true }]);
    const n = mergeAgentOptions(p, [{ idx: 2, options: [A, B] }]);
    expect(n.scenes[2]!.media.active).toEqual({ asset_id: null, branch: "B" });
    expect(n.scenes[2]!.media.manual_lock).toBe(true);
  });
});
