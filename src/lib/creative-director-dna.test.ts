import { describe, expect, it } from "vitest";
import {
  applySceneFraming, buildPlan, lockSceneMedia, mergeAgentOptions,
  ProductionPlan, readPlan, type PlanScene, type ProductionRow, type SceneRow,
} from "./production-plan";
import { emptyProfile, readStyleProfile, trait, type StructuredStyleProfile } from "./style-profile";

// Testes puros: sem rede, banco, renderização, mocks de servidor ou efeitos no site.
// Casos de qualidade podem falhar: não alterar a produção para fazê-los passar.
const prod: ProductionRow = { id: "dna-quality", aspect: "9:16", style_id: "style-a", reference_id: "reference-a", settings: {} };
const scenes: SceneRow[] = Array.from({ length: 6 }, (_, idx) => ({
  idx, narration: `Narração original ${idx}`, caption: `Legenda ${idx}`,
  duration_s: 10, asset_id: `asset-${idx}`, sfx: "impact",
}));
function dna(): StructuredStyleProfile {
  const p = emptyProfile();
  p.source = { reference_id: "reference-a", analysis_id: "analysis-a", migrated_from_legacy: false };
  p.metrics.avg_shot_s = trait(1.4, "measured", "high");
  p.metrics.cuts_per_min = trait(40, "measured", "high");
  p.visual.media_rule = trait("video_only", "measured", "high");
  p.visual.motion_default = trait("pan_right", "measured", "high");
  p.visual.transitions = trait(["cut", "flash"], "measured", "high");
  p.visual.color_grade = trait("natural", "measured", "high");
  p.captions.font = trait("Montserrat", "measured", "high");
  p.captions.position = trait("bottom", "inferred", "medium");
  p.captions.animation = trait("word_pop", "measured", "high");
  p.captions.text_hex = trait("#FFFFFF", "measured", "high");
  p.captions.highlight_hex = trait("#FFFF00", "measured", "high");
  p.audio.sfx_kinds = trait(["impact"], "measured", "high");
  p.audio.music_mood = trait("suspense", "measured", "high");
  p.narrative.tone = trait("investigativo", "inferred", "medium");
  p.narrative.hook_patterns = trait(["pergunta"], "measured", "high");
  p.narrative.structure = trait(["hook", "build", "reveal", "cta"], "measured", "high");
  return p;
}
function sceneAt(plan: ReturnType<typeof buildPlan>, idx: number): PlanScene {
  const s = plan.scenes.find((entry) => entry.idx === idx);
  if (!s) throw new Error(`Cena ${idx} ausente`);
  return s;
}

describe("DNA criativo: representação no perfil e no plano", () => {
  it("preserva tipografia e posição no perfil, sem alegar renderização", () => {
    const p = readStyleProfile({ structured: dna() });
    expect(p.captions.font.value).toBe("Montserrat");
    expect(p.captions.position).toEqual(trait("bottom", "inferred", "medium"));
  });
  it("preserva paleta e filtro no perfil", () => {
    const p = readStyleProfile(dna());
    expect(p.captions.text_hex.value).toBe("#FFFFFF");
    expect(p.captions.highlight_hex.value).toBe("#FFFF00");
    expect(p.visual.color_grade.value).toBe("natural");
  });
  it("preserva tom, gancho e estrutura narrativa no perfil", () => {
    const p = readStyleProfile(dna());
    expect(p.narrative.tone.value).toBe("investigativo");
    expect(p.narrative.hook_patterns.value).toEqual(["pergunta"]);
    expect(p.narrative.structure.value).toEqual(["hook", "build", "reveal", "cta"]);
  });
  it("propaga animação de legenda globalmente e por cena", () => {
    const p = buildPlan(prod, scenes, dna());
    expect(p.direction.caption_style).toEqual({ value: "word_pop", from: "measured" });
    expect(p.scenes.map((s) => s.caption.style)).toEqual(Array(6).fill("word_pop"));
    expect(sceneAt(p, 0).caption.text).toBe("Legenda 0");
  });
  it("propaga ritmo e frequência de cortes medidos", () => {
    const p = buildPlan(prod, scenes, dna());
    expect(p.direction.avg_shot_s).toEqual({ value: 1.4, from: "measured" });
    expect(p.direction.cuts_per_min).toEqual({ value: 40, from: "measured" });
  });
  it("propaga movimento e alterna transições, mantendo o primeiro corte", () => {
    const p = buildPlan(prod, scenes, dna());
    expect(p.scenes.map((s) => s.motion)).toEqual(Array(6).fill("pan_right"));
    expect(p.scenes.map((s) => s.transition_in)).toEqual(["cut", "flash", "cut", "flash", "cut", "flash"]);
  });
  it("representa política de SFX e clima musical sem sintetizar áudio", () => {
    const d = buildPlan(prod, scenes, dna()).direction;
    expect(d.sfx_policy).toEqual({ value: "reference", from: "measured" });
    expect(d.music_mood).toEqual({ value: "suspense", from: "measured" });
  });
  it("preserva literalmente a narração recebida, sem reescrita", () => {
    expect(buildPlan(prod, scenes, dna()).scenes.map((s) => s.narration)).toEqual(scenes.map((s) => s.narration));
  });
  it("representa ação, princípios e energia fornecidos pelo roteirista", () => {
    const p = buildPlan(prod, scenes, dna(), null, "creative_director", [{
      beat: "hook", energy: 5, visual: "protagonista", action: "abre o portal",
      sound: "impacto leve", planned_s: 10, principles: ["âncora no protagonista"],
    }]);
    expect(sceneAt(p, 0).direction).toMatchObject({ beat: "hook", energy: 5, visual: "protagonista", action: "abre o portal", sound: "impacto leve", planned_s: 10, principles: ["âncora no protagonista"], media_want: "video" });
  });
});

describe("DNA criativo: ausências, ambiguidades e conflitos", () => {
  it.each([null, {}, { captions: { font: "legado" } }])("sem V2 usa padrões válidos (%j)", (raw) => {
    const p = buildPlan(prod, scenes, raw);
    expect(p.source.dna_v2).toBe(false);
    expect(p.direction.avg_shot_s).toEqual({ value: 2.5, from: "default" });
    expect(ProductionPlan.safeParse(p).success).toBe(true);
  });
  it("V2 vazio mantém métricas não analisadas e não inventa legendas", () => {
    const p = buildPlan(prod, scenes, emptyProfile());
    expect(p.direction.cuts_per_min).toEqual({ value: null, from: "default" });
    expect(p.direction.caption_style.value).toBeNull();
  });
  it.each(["low", "none"] as const)("inferência %s não substitui o ritmo padrão", (confidence) => {
    const raw = dna(); raw.metrics.avg_shot_s = trait(0.9, "inferred", confidence);
    expect(buildPlan(prod, scenes, raw).direction.avg_shot_s).toEqual({ value: 2.5, from: "default" });
  });
  it.each(["medium", "high"] as const)("inferência %s é explicitamente rastreável", (confidence) => {
    const raw = dna(); raw.metrics.avg_shot_s = trait(1.8, "inferred", confidence);
    expect(buildPlan(prod, scenes, raw).direction.avg_shot_s).toEqual({ value: 1.8, from: "inferred" });
  });
  it("dado medido com baixa confiança não deve impor o ritmo", () => {
    const raw = dna(); raw.metrics.avg_shot_s = trait(0.9, "measured", "low");
    expect(buildPlan(prod, scenes, raw).direction.avg_shot_s).toEqual({ value: 2.5, from: "default" });
  });
  it("métrica negativa não deve gerar plano inválido", () => {
    const raw = dna(); raw.metrics.avg_shot_s = trait(-1, "measured", "high");
    expect(ProductionPlan.safeParse(buildPlan(prod, scenes, raw)).success).toBe(true);
  });
  it("tipografia malformada vira não analisada", () => {
    const raw = { ...dna(), captions: { font: { value: 123, basis: "measured", confidence: "high" } } };
    expect(readStyleProfile(raw).captions.font.value).toBeNull();
  });
  it("transições vazias usam corte", () => {
    const raw = dna(); raw.visual.transitions = trait([], "measured", "high");
    expect(buildPlan(prod, scenes, raw).direction.transitions.value).toEqual(["cut"]);
  });
  it("corte explicitamente editado vence o DNA", () => {
    expect(buildPlan({ ...prod, settings: { cut_seconds: 3, user_overrides: ["cut_seconds"] } }, scenes, dna()).direction.avg_shot_s).toEqual({ value: 3, from: "user" });
  });
  it("configuração de corte sem user_overrides não vence o DNA", () => {
    expect(buildPlan({ ...prod, settings: { cut_seconds: 3 } }, scenes, dna()).direction.avg_shot_s.value).toBe(1.4);
  });
  it.each([false, "off"])("SFX %j elimina efeitos de cenas automáticas", (sfx) => {
    const p = buildPlan({ ...prod, settings: { sfx } }, scenes, dna());
    expect(p.direction.sfx_policy).toEqual({ value: "off", from: "user" });
    expect(p.scenes.map((s) => s.sfx)).toEqual(Array(6).fill(null));
  });
  it("video_only explícito vence perfil image_only, inclusive sem valor V2", () => {
    for (const value of ["image_only", null]) {
      const raw = dna(); raw.visual.media_rule = trait(value, "measured", "high");
      const p = buildPlan({ ...prod, settings: { video_only: true } }, scenes, raw);
      expect(p.direction.media_rule).toEqual({ value: "video_only", from: "user" });
      expect(p.scenes.map((s) => s.media.want)).toEqual(Array(6).fill("video"));
    }
  });
  it("DNA image_only exige fotos no miolo e permite gancho any", () => {
    const raw = dna(); raw.visual.media_rule = trait("image_only", "measured", "high");
    expect(buildPlan(prod, scenes, raw).scenes.map((s) => s.media.want)).toEqual(["any", "image", "image", "image", "image", "image"]);
  });
  it("DNA mixed mantém o gancho em vídeo e miolo livre", () => {
    const raw = dna(); raw.visual.media_rule = trait("mixed", "measured", "high");
    expect(buildPlan(prod, scenes, raw).scenes.map((s) => s.media.want)).toEqual(["video", "any", "any", "any", "any", "any"]);
  });
  it("conflito video_only e image_only mantém precedência atual de vídeo", () => {
    expect(buildPlan({ ...prod, settings: { video_only: true, image_only: true } }, scenes, dna()).direction.media_rule.value).toBe("video_only");
  });
});

describe("DNA criativo: consistência e escolhas manuais", () => {
  it("plano completo é válido e preserva vínculo de referência e estilo", () => {
    const p = buildPlan(prod, scenes, dna());
    expect(ProductionPlan.safeParse(p).success).toBe(true);
    expect(p.source).toEqual({ style_id: "style-a", reference_id: "reference-a", dna_v2: true });
    expect(p.aspect).toBe("9:16");
  });
  it("geração não muta produção, perfil ou cenas de entrada", () => {
    const raw = dna(); const before = JSON.stringify({ prod, scenes, raw });
    buildPlan(prod, scenes, raw);
    expect(JSON.stringify({ prod, scenes, raw })).toBe(before);
  });
  it("ordena cenas sem alterar o array recebido", () => {
    const reverse = [...scenes].reverse();
    expect(buildPlan(prod, reverse, dna()).scenes.map((s) => s.idx)).toEqual([0, 1, 2, 3, 4, 5]);
    expect(reverse.map((s) => s.idx)).toEqual([5, 4, 3, 2, 1, 0]);
  });
  it.each([
    { count: 3, intents: ["hook", "build", "cta"] },
    { count: 6, intents: ["hook", "build", "build", "build", "payoff", "cta"] },
    { count: 12, intents: ["hook", "build", "build", "build", "build", "build", "build", "build", "payoff", "payoff", "payoff", "cta"] },
  ])("estrutura intenções com $count cenas", ({ count, intents }) => {
    const rows = Array.from({ length: count }, (_, idx) => ({ idx }));
    expect(buildPlan(prod, rows, dna()).scenes.map((s) => s.intent)).toEqual(intents);
  });
  it("cena sem mídia permanece para revisão", () => {
    const p = buildPlan(prod, [{ idx: 0, asset_id: null }], dna());
    expect(sceneAt(p, 0).needs_review).toBe(true);
    expect(sceneAt(p, 0).media.active.asset_id).toBeNull();
  });
  it("plano inválido é derivado sem mutar o plano salvo", () => {
    const input = { ...prod, production_plan: { version: 2, scenes: "inválido" } };
    const before = JSON.stringify(input);
    const r = readPlan(input, scenes, dna());
    expect(r.origin).toBe("upgraded_v1");
    expect(r.issues.length).toBeGreaterThan(0);
    expect(ProductionPlan.safeParse(r.plan).success).toBe(true);
    expect(JSON.stringify(input)).toBe(before);
  });
  it("plano válido salvo não é regenerado com DNA diferente", () => {
    const saved = buildPlan(prod, scenes, dna());
    const r = readPlan({ ...prod, production_plan: saved }, scenes, emptyProfile());
    expect(r.origin).toBe("stored_v2");
    expect(r.plan).toEqual(saved);
  });
  it("preserva mídia manual na regeneração com novas mídias automáticas", () => {
    const prev = lockSceneMedia(buildPlan(prod, scenes, dna()), 2, "manual-b", "B");
    const next = buildPlan(prod, scenes.map((s) => ({ ...s, asset_id: "auto-new" })), emptyProfile(), prev);
    expect(sceneAt(next, 2).media.active).toEqual({ asset_id: "manual-b", branch: "B" });
    expect(sceneAt(next, 2).media.manual_lock).toBe(true);
    expect(sceneAt(next, 1).media.active.asset_id).toBe("auto-new");
  });
  it("preserva enquadramento, movimento e transição manuais com novo DNA", () => {
    const prev = applySceneFraming(buildPlan(prod, scenes, dna()), [{ idx: 1, crop: { x: 0.2, y: 0.7, zoom: 2 }, motion: "pan_left", transition_in: "fade" }]);
    const next = buildPlan(prod, scenes, emptyProfile(), prev);
    expect(sceneAt(next, 1).crop).toEqual({ mode: "fill", x: 0.2, y: 0.7, zoom: 2 });
    expect(sceneAt(next, 1).motion).toBe("pan_left");
    expect(sceneAt(next, 1).transition_in).toBe("fade");
    expect(sceneAt(next, 1).user_set).toEqual(["crop", "motion", "transition_in"]);
  });
  it("desligar SFX globalmente deve valer mesmo em cena com mídia travada", () => {
    const prev = lockSceneMedia(buildPlan(prod, scenes, dna()), 2, "manual-b", "B");
    const next = buildPlan({ ...prod, settings: { sfx: false } }, scenes, dna(), prev);
    expect(sceneAt(next, 2).media.active.asset_id).toBe("manual-b");
    expect(sceneAt(next, 2).sfx).toBeNull();
  });
  it("opções do agente não modificam DNA nem mídia manual", () => {
    const prev = lockSceneMedia(buildPlan(prod, scenes, dna()), 2, "manual-b", "B");
    const next = mergeAgentOptions(prev, [{ idx: 2, options: [{ branch: "A", kind: "video", asset_id: "auto", url: null, preview_url: null, query: "scene", lang: "en", source: "youtube", rights: "unknown", verification: "pending", score: null }] }]);
    expect(next.direction).toEqual(prev.direction);
    expect(next.source).toEqual(prev.source);
    expect(sceneAt(next, 2).media.active).toEqual({ asset_id: "manual-b", branch: "B" });
  });
  it("serialização mantém direção e metadados de origem", () => {
    const p = buildPlan(prod, scenes, dna());
    const back = readPlan({ ...prod, production_plan: JSON.parse(JSON.stringify(p)) }, scenes, dna());
    expect(back.plan.direction).toEqual(p.direction);
    expect(back.plan.source).toEqual(p.source);
    expect(back.plan.scenes).toEqual(p.scenes);
  });
});