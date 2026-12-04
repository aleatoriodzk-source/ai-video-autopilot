import { describe, expect, it } from "vitest";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
import { retrievePrinciples, candidateFromFeedback, nicheOf, principlesPrompt, type Principle } from "@/lib/knowledge";
import { estimateSpeech, checkStructure } from "@/lib/screenwriter";
import { buildPlan, ProductionPlan, type SceneDirective } from "@/lib/production-plan";
import { emptyProfile, trait } from "@/lib/style-profile";

const P = (o: Partial<Principle>): Principle => ({ id: o.id ?? "x", user_id: null, scope: "universal", platform: null, niche: null, format: "any", pillar: "hook", rule: "r", source: "s", confidence: "medium", version: 1, status: "approved", reference_id: null, ...o });
const base = [
  P({ id: "u1" }), P({ id: "short", scope: "platform", platform: "shorts", format: "short" }), P({ id: "long", scope: "platform", platform: "youtube_long", format: "long" }),
  P({ id: "pop", niche: "cultura_pop" }), P({ id: "hist", niche: "historias" }),
  P({ id: "chA", scope: "channel", user_id: "A", reference_id: "refA" }), P({ id: "chB", scope: "channel", user_id: "B", reference_id: "refB" }),
  P({ id: "chA2", scope: "channel", user_id: "A", reference_id: "refA2" }), P({ id: "cand", scope: "channel", user_id: "A", reference_id: "refA", status: "candidate" }),
];

describe("conhecimento: recuperação e isolamento", () => {
  it("canal A nunca recebe princípios de outro canal, de outro usuário nem candidatos", () => {
    const ids = retrievePrinciples(base, { userId: "A", referenceId: "refA", format: "short", niche: "cultura_pop", platform: "shorts" }).map((p) => p.id);
    expect(ids[0]).toBe("chA");
    expect(ids).toEqual(expect.arrayContaining(["u1", "short", "pop"]));
    for (const no of ["chB", "chA2", "cand", "long", "hist"]) expect(ids).not.toContain(no);
  });
  it("formato longo recebe regras de vídeo longo, não de Shorts", () => {
    const ids = retrievePrinciples(base, { userId: "B", referenceId: "refB", format: "long", niche: "historias", platform: "youtube_long" }).map((p) => p.id);
    expect(ids).toEqual(expect.arrayContaining(["chB", "long", "hist"]));
    expect(ids).not.toContain("short"); expect(ids).not.toContain("chA");
  });
  it("prompt diz que o DNA vence e expõe os ids", () => {
    expect(principlesPrompt([P({ id: "u1" })])).toMatch(/DNA medido da referência, o DNA vence[\s\S]*\[u1\]/);
  });
  it("feedback aprovado vira candidato do canal, nunca aprovado direto", () => {
    expect(candidateFromFeedback({ id: "f", user_id: "A", reference_id: "refA", target: "hook", verdict: "approved", note: "gancho com pergunta" })).toMatchObject({ status: "candidate", scope: "channel", reference_id: "refA" });
    expect(candidateFromFeedback({ id: "f", user_id: "A", reference_id: "refA", target: "hook", verdict: "rejected", note: "x" })).toBeNull();
  });
  it("detecta nicho", () => { expect(nicheOf("Quantos Vingadores o Thor venceria")).toBe("cultura_pop"); expect(nicheOf("recordes mundiais")).toBe("curiosidades"); });
});

describe("roteirista: fala real e estrutura", () => {
  it("duração pela cadência medida", () => {
    const r = estimateSpeech([{ narration: Array(30).fill("palavra").join(" "), pause_after_ms: 200 }, { narration: Array(15).fill("ok").join(" ") }], 3);
    expect(r.per_scene_s).toEqual([10.2, 5]); expect(r.total_s).toBe(15.2);
  });
  it("estrutura: gancho, loop e revelação", () => {
    expect(checkStructure(["hook", "curiosity_loop", "build", "tension", "build", "reveal", "payoff"], "short")).toEqual([]);
    expect(checkStructure(["build", "build", "build", "build", "build"], "short")).toEqual(expect.arrayContaining(["a cena 1 não é gancho", "sem revelação nem payoff", "sem loop de curiosidade/tensão"]));
  });
});

describe("diretor criativo: plano com direção por cena", () => {
  const prof = emptyProfile();
  prof.metrics.avg_shot_s = trait(1.4, "measured", "high");
  prof.visual.media_rule = trait("video_only", "measured", "high");
  const scenes = [0, 1, 2, 3, 4, 5].map((idx) => ({ idx, narration: `cena ${idx}`, caption: `leg ${idx}`, status: "pending" }));
  const beats = ["hook", "curiosity_loop", "build", "tension", "reveal", "payoff"];
  const dirs: SceneDirective[] = beats.map((beat, i) => ({ beat, energy: i === 0 ? 5 : 3, action: `Thor ergue o martelo ${i}`, sound: "música sob a fala", visual: `Thor ${i}`, planned_s: 4.2, principles: ["u1"] }));
  const plan = buildPlan({ id: "p1", aspect: "9:16", reference_id: "refA", style_id: "s1", settings: {} }, scenes, prof, null, "creative_director", dirs);
  it("é válido, usa o DNA e mapeia beats", () => {
    expect(ProductionPlan.safeParse(plan).success).toBe(true);
    expect(plan.direction.avg_shot_s).toEqual({ value: 1.4, from: "measured" });
    expect(plan.scenes.map((s) => s.intent)).toEqual(["hook", "build", "build", "build", "payoff", "payoff"]);
    expect(plan.scenes[0]!.direction).toMatchObject({ beat: "hook", energy: 5, media_want: "video", action: "Thor ergue o martelo 0", planned_s: 4.2, principles: ["u1"] });
  });
  it("regenerar sem roteiro novo preserva a direção", () => {
    const again = buildPlan({ id: "p1", aspect: "9:16", reference_id: "refA", style_id: "s1", settings: {} }, scenes, prof, plan);
    expect(again.scenes[4]!.direction?.beat).toBe("reveal"); expect(again.scenes[4]!.intent).toBe("payoff");
  });
  it("o agente Windows aceita o plano novo", () => {
    writeFileSync("/tmp/blockb_plan.json", JSON.stringify(plan));
    const out = execFileSync("python3", ["-c", "import json,sys; sys.path.insert(0,'agent'); import production_plan as pp; p=json.load(open('/tmp/blockb_plan.json')); print(json.dumps(pp.validate(p)))"]).toString().trim();
    expect(out).toBe("[]");
  });
});
