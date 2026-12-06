import { describe, it, expect } from "vitest";
import { buildPlan, readPlan, lockSceneMedia, ProductionPlan, directionFrom } from "./production-plan";

const prod = { id: "p1", aspect: "9:16", style_id: null, reference_id: null, settings: {} };
const scenes = [0, 1, 2, 3, 4, 5].map((idx) => ({ idx, narration: `cena ${idx}`, asset_id: idx === 3 ? null : `a${idx}`, duration_s: 3 }));
const trait = (value: unknown, basis = "measured", confidence = "high") => ({ value, basis, confidence, evidence: [] });
const dnaVideo = { structured: { version: 2, source: {}, metrics: { avg_shot_s: trait(1.4), cuts_per_min: trait(40) }, visual: { media_rule: trait("video_first"), transitions: trait(["cut", "flash"]) }, captions: {}, audio: {}, narrative: {} } };
const dnaImages = { structured: { ...dnaVideo.structured, visual: { media_rule: trait("image_only") } } };

describe("production_plan v2", () => {
  it("produção antiga sem plano vira plano válido derivado das cenas", () => {
    const r = readPlan(prod, scenes, null);
    expect(r.origin).toBe("upgraded_v1");
    expect(ProductionPlan.safeParse(r.plan).success).toBe(true);
    expect(r.plan.scenes.map((s) => s.intent)).toEqual(["hook", "build", "build", "build", "payoff", "cta"]);
    expect(r.plan.scenes[3]!.needs_review).toBe(true);
  });

  it("serializa e desserializa sem perder dados (inclui opções A/B)", () => {
    const plan = buildPlan(prod, scenes, dnaVideo);
    plan.scenes[1]!.media.options = [
      { branch: "A", kind: "video", asset_id: null, url: "https://x/a", preview_url: null, query: "neymar gol", lang: "pt", source: "youtube", rights: "use_under_review", verification: "verified", score: 0.8 },
      { branch: "B", kind: "video", asset_id: null, url: "https://x/b", preview_url: null, query: "neymar edit", lang: "en", source: "tiktok", rights: "unknown", verification: "pending", score: null },
    ];
    const back = readPlan({ ...prod, production_plan: JSON.parse(JSON.stringify(plan)) }, scenes, dnaVideo);
    expect(back.origin).toBe("stored_v2");
    expect(back.plan).toEqual(plan);
  });

  it("DNA medido define ritmo; canal com vídeo exige vídeo no gancho", () => {
    const plan = buildPlan(prod, scenes, dnaVideo);
    expect(plan.direction.avg_shot_s).toEqual({ value: 1.4, from: "measured" });
    expect(plan.scenes[0]!.media.want).toBe("video");
  });

  it("DNA video_only chega intacto e exige vídeo em todas as cenas", () => {
    const only = { structured: { ...dnaVideo.structured, visual: { media_rule: trait("video_only") } } };
    const plan = buildPlan(prod, scenes, only);
    expect(plan.direction.media_rule.value).toBe("video_only");
    expect(plan.scenes.every((s) => s.media.want === "video")).toBe(true);
  });

  it("DNA mixed mantém cenas do meio livres", () => {
    const mixed = { structured: { ...dnaVideo.structured, visual: { media_rule: trait("mixed") } } };
    expect(buildPlan(prod, scenes, mixed).scenes[2]!.media.want).toBe("any");
  });

  it("canal só de fotos libera o gancho", () => {
    expect(buildPlan(prod, scenes, dnaImages).scenes[0]!.media.want).toBe("any");
  });

  it("corte escolhido pelo usuário vence o DNA", () => {
    const plan = buildPlan({ ...prod, settings: { user_overrides: ["cut_seconds"], cut_seconds: 3 } }, scenes, dnaVideo);
    expect(plan.direction.avg_shot_s).toEqual({ value: 3, from: "user" });
  });

  it("escolha manual nunca é sobrescrita ao regenerar", () => {
    const locked = lockSceneMedia(buildPlan(prod, scenes, null), 2, "manual-asset", "B");
    const regen = buildPlan(prod, scenes.map((s) => ({ ...s, asset_id: "auto" })), dnaVideo, locked);
    expect(regen.scenes[2]!.media.active).toEqual({ asset_id: "manual-asset", branch: "B" });
    expect(regen.scenes[2]!.media.manual_lock).toBe(true);
    expect(regen.scenes[1]!.media.active.asset_id).toBe("auto");
    expect(regen.revision).toBe(locked.revision + 1);
  });

  it("plano salvo corrompido não quebra: volta a derivar e relata o problema", () => {
    const r = readPlan({ ...prod, production_plan: { version: 2, scenes: "x" } }, scenes, null);
    expect(r.origin).toBe("upgraded_v1");
    expect(r.issues.length).toBeGreaterThan(0);
  });
});

describe("directionFrom respeita a escolha gravada na produção", () => {
  it("settings.video_only vence o padrão mixed sem perfil", () => {
    expect(directionFrom(null, { video_only: true }).media_rule).toEqual({ value: "video_only", from: "user" });
    expect(directionFrom(null, { media_rule: "video_only" }).media_rule.value).toBe("video_only");
  });
  it("sem escolha explícita continua mixed/image_only como antes", () => {
    expect(directionFrom(null, { media_rule: "auto" }).media_rule).toEqual({ value: "mixed", from: "default" });
    expect(directionFrom(null, { image_only: true }).media_rule.value).toBe("image_only");
  });
});
