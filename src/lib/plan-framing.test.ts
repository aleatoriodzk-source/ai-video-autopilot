import { describe, expect, it } from "vitest";
import { applySceneFraming, buildPlan } from "./production-plan";

const prod = { id: "p", aspect: "9:16", settings: {} } as never;
const scenes = [{ idx: 0, narration: "a" }, { idx: 1, narration: "b" }];

describe("ajuste de enquadramento do editor", () => {
  it("grava só o que o usuário mexeu e limita o zoom", () => {
    const p = applySceneFraming(buildPlan(prod, scenes, null), [{ idx: 1, crop: { x: 0.2, y: 0.4, zoom: 9 } }]);
    const s = p.scenes[1]!;
    expect(s.user_set).toEqual(["crop"]);
    expect(s.crop).toEqual({ mode: "fill", x: 0.2, y: 0.4, zoom: 2.5 });
    expect(p.scenes[0]!.user_set).toBeUndefined();
  });
  it("voltar ao automático tira da lista e o Creative Director preserva ajustes ao regenerar", () => {
    let p = applySceneFraming(buildPlan(prod, scenes, null), [{ idx: 1, motion: "pan_left", transition_in: "flash" }]);
    const again = buildPlan(prod, scenes, null, p);
    expect(again.scenes[1]!.motion).toBe("pan_left");
    expect(again.scenes[1]!.transition_in).toBe("flash");
    p = applySceneFraming(p, [{ idx: 1, motion: null }]);
    expect(p.scenes[1]!.user_set).toEqual(["transition_in"]);
  });
  it("ignora movimento desconhecido", () => {
    const p = applySceneFraming(buildPlan(prod, scenes, null), [{ idx: 1, motion: "explodir" }]);
    expect(p.scenes[1]!.user_set).toEqual([]);
  });
});
