/**
 * Contrato production_plan v2 — fonte única de direção entre site, NLE e agente.
 * Guardado em productions.production_plan (NULL em produções antigas → derivado das cenas, "v1").
 * Nunca lança: entrada inválida vira plano derivado + lista de problemas.
 */
import { z } from "zod";
import { readStyleProfile, type StructuredStyleProfile, type Trait } from "./style-profile";
import { intentOfBeat } from "./screenwriter";

export const PLAN_VERSION = 2 as const;

export const RightsStatus = z.enum(["licensed_verified", "public_domain_verified", "use_under_review", "unknown", "restricted"]);
export const Verification = z.enum(["verified", "unverified", "pending"]);

export const Candidate = z.object({
  branch: z.enum(["A", "B"]),
  kind: z.enum(["video", "image"]),
  asset_id: z.string().nullable().default(null),
  url: z.string().nullable().default(null),
  preview_url: z.string().nullable().default(null),
  query: z.string().default(""),
  lang: z.enum(["pt", "en", "other"]).default("other"),
  source: z.string().default("unknown"),
  rights: RightsStatus.default("unknown"),
  verification: Verification.default("pending"),
  score: z.number().min(0).max(1).nullable().default(null),
});
export type Candidate = z.infer<typeof Candidate>;

export const SceneIntent = z.enum(["hook", "build", "payoff", "cta"]);

export const PlanScene = z.object({
  idx: z.number().int().min(0),
  intent: SceneIntent,
  narration: z.string(),
  duration_s: z.number().positive().nullable(),
  media: z.object({
    want: z.enum(["video", "image", "any"]),
    active: z.object({ asset_id: z.string().nullable(), branch: z.enum(["A", "B"]).nullable() }),
    options: z.array(Candidate).max(2),
    manual_lock: z.boolean(),
  }),
  motion: z.string(),
  transition_in: z.string(),
  crop: z.object({ mode: z.enum(["auto", "fill", "blur_fit"]), x: z.number().min(0).max(1), y: z.number().min(0).max(1), zoom: z.number().min(1).max(4) }),
  caption: z.object({ text: z.string().nullable(), style: z.string().nullable() }),
  sfx: z.string().nullable(),
  needs_review: z.boolean(),
  /** Campos ajustados pelo usuário no editor; só eles mandam no render (Bloco 4). Ausente = nada ajustado. */
  user_set: z.array(z.enum(["crop", "motion", "transition_in"])).optional(),
  /** Direção criativa da cena (Bloco B). Opcional: planos antigos seguem válidos; o render atual não depende dela. */
  direction: z.object({
    beat: z.string(),
    energy: z.number().int().min(1).max(5),
    visual: z.string(),
    action: z.string(),
    media_want: z.enum(["video", "image", "any"]),
    planned_s: z.number().positive().nullable(),
    framing: z.string(),
    motion: z.string(),
    sound: z.string(),
    caption_need: z.string().nullable(),
    transition: z.string(),
    fx: z.string().nullable(),
    principles: z.array(z.string()),
  }).optional(),
});
export type PlanScene = z.infer<typeof PlanScene>;

const Src = z.enum(["measured", "inferred", "default", "user"]);
const dv = <T extends z.ZodTypeAny>(t: T) => z.object({ value: t, from: Src });

export const ProductionPlan = z.object({
  version: z.literal(PLAN_VERSION),
  revision: z.number().int().min(1),
  generated_by: z.enum(["creative_director", "upgrade_v1", "nle", "agent"]),
  generated_at: z.string(),
  production_id: z.string(),
  aspect: z.string(),
  source: z.object({ style_id: z.string().nullable(), reference_id: z.string().nullable(), dna_v2: z.boolean() }),
  direction: z.object({
    avg_shot_s: dv(z.number().positive()),
    cuts_per_min: dv(z.number().positive().nullable()),
    hook_media: dv(z.enum(["video", "any"])),
    media_rule: dv(z.string()),
    motion_default: dv(z.string()),
    transitions: dv(z.array(z.string())),
    caption_style: dv(z.string().nullable()),
    music_mood: dv(z.string().nullable()),
    sfx_policy: dv(z.enum(["off", "subtle", "reference"])),
  }),
  scenes: z.array(PlanScene),
  notes: z.array(z.string()),
});
export type ProductionPlan = z.infer<typeof ProductionPlan>;

type Row = Record<string, unknown>;
export type ProductionRow = { id: string; aspect?: string | null; style_id?: string | null; reference_id?: string | null; settings?: unknown; production_plan?: unknown };
/** Saída do Roteirista por cena (idx = posição), usada só pelo Diretor Criativo. */
export type SceneDirective = { beat?: string | undefined; energy?: number | undefined; action?: string | undefined; sound?: string | undefined; visual?: string | undefined; pacing?: string | undefined; planned_s?: number | null | undefined; principles?: string[] | undefined };
export type SceneRow = { idx: number; narration?: string | null; caption?: string | null; duration_s?: number | string | null; audio_duration_s?: number | string | null;
  motion?: string | null; transition?: string | null; sfx?: string | null; asset_id?: string | null; status?: string | null };

const isObj = (v: unknown): v is Row => typeof v === "object" && v !== null && !Array.isArray(v);
const num = (v: unknown): number | null => { const n = typeof v === "string" ? Number(v) : v; return typeof n === "number" && Number.isFinite(n) && n > 0 ? n : null; };
const usable = <T,>(t: Trait<T>): T | null => (t.value != null && (t.basis === "measured" ? t.confidence !== "none" : t.basis === "inferred" && (t.confidence === "high" || t.confidence === "medium")) ? t.value : null);
// Métricas de ritmo exigem confiança suficiente e números finitos positivos.
const usableMetric = (t: Trait<number>): number | null => (t.confidence === "high" || t.confidence === "medium") ? num(usable(t)) : null;
const from = <T,>(t: Trait<T>): "measured" | "inferred" => (t.basis === "measured" ? "measured" : "inferred");

export function intentFor(i: number, total: number): z.infer<typeof SceneIntent> {
  if (i === 0) return "hook";
  if (total > 2 && i === total - 1) return "cta";
  if (total > 4 && i >= Math.floor(total * 0.7)) return "payoff";
  return "build";
}

/** DNA → direção. Precedência: usuário (settings.user_overrides) > v2 medido/inferido confiável > padrão. */
export function directionFrom(profile: StructuredStyleProfile | null, settings: Row): ProductionPlan["direction"] {
  const ov = new Set(Array.isArray(settings["user_overrides"]) ? (settings["user_overrides"] as string[]) : []);
  const p = profile;
  const avg = p ? usableMetric(p.metrics.avg_shot_s) : null;
  const cpm = p ? usableMetric(p.metrics.cuts_per_min) : null;
  const measured = p ? usable(p.visual.media_rule) : null;
  // escolha explícita gravada na produção vence o padrão "mixed"
  const explicit = settings["video_only"] === true || settings["media_rule"] === "video_only" ? "video_only" : settings["image_only"] === true || settings["media_rule"] === "image_only" ? "image_only" : null;
  const rule = explicit ?? measured;
  const motion = p ? usable(p.visual.motion_default) : null;
  const trans = p ? usable(p.visual.transitions) : null;
  const cap = p ? usable(p.captions.animation) : null;
  const mood = p ? usable(p.audio.music_mood) : null;
  const sfxKinds = p ? usable(p.audio.sfx_kinds) : null;
  const userCut = num(settings["cut_seconds"]);
  const sfxOff = settings["sfx"] === false || settings["sfx"] === "off";
  return {
    avg_shot_s: ov.has("cut_seconds") && userCut ? { value: userCut, from: "user" } : avg ? { value: avg, from: from(p!.metrics.avg_shot_s) } : { value: 2.5, from: "default" },
    cuts_per_min: cpm ? { value: cpm, from: from(p!.metrics.cuts_per_min) } : { value: null, from: "default" },
    // canal que não é só de fotos → gancho insiste em vídeo (regra do DNA da referência)
    hook_media: rule === "image_only" ? { value: "any", from: explicit ? "user" : from(p!.visual.media_rule) } : { value: "video", from: explicit ? "user" : rule ? from(p!.visual.media_rule) : "default" },
    media_rule: explicit ? { value: explicit, from: "user" } : rule ? { value: rule, from: from(p!.visual.media_rule) } : { value: "mixed", from: "default" },
    motion_default: motion ? { value: motion, from: from(p!.visual.motion_default) } : { value: "zoom_in", from: "default" },
    transitions: trans && trans.length ? { value: trans, from: from(p!.visual.transitions) } : { value: ["cut"], from: "default" },
    caption_style: cap ? { value: cap, from: from(p!.captions.animation) } : { value: null, from: "default" },
    music_mood: mood ? { value: mood, from: from(p!.audio.music_mood) } : { value: null, from: "default" },
    sfx_policy: sfxOff ? { value: "off", from: "user" } : sfxKinds && sfxKinds.length ? { value: "reference", from: from(p!.audio.sfx_kinds) } : { value: "subtle", from: "default" },
  };
}

function directionOf(d: SceneDirective, intent: PlanScene["intent"], want: PlanScene["media"]["want"], motion: string, transition: string, dir: ProductionPlan["direction"], caption: string | null): NonNullable<PlanScene["direction"]> {
  const energy = Math.min(5, Math.max(1, Math.round(d.energy ?? (intent === "hook" ? 5 : intent === "payoff" ? 4 : 3))));
  return {
    beat: d.beat ?? intent, energy, visual: d.visual ?? "", action: d.action ?? "", media_want: want,
    planned_s: d.planned_s ?? null,
    framing: energy >= 4 ? "close no sujeito" : "plano médio no sujeito",
    motion, transition,
    sound: d.sound || (dir.sfx_policy.value === "off" ? "sem efeitos" : intent === "payoff" || d.beat === "reveal" ? "impacto sutil na revelação" : "música sob a fala"),
    caption_need: caption, fx: null, principles: d.principles ?? [],
  };
}

function sceneFrom(sc: SceneRow, i: number, total: number, dir: ProductionPlan["direction"], prev?: PlanScene, d?: SceneDirective): PlanScene {
  // escolha manual nunca é sobrescrita por rotina automática
  if (prev?.media.manual_lock) return { ...prev, idx: sc.idx, narration: sc.narration ?? prev.narration, sfx: dir.sfx_policy.value === "off" ? null : prev.sfx };
  const intent = d ? intentOfBeat(d.beat, intentFor(i, total)) : prev?.direction ? prev.intent : intentFor(i, total);
  const want = intent === "hook" ? (dir.hook_media.value === "video" ? "video" : "any") : dir.media_rule.value === "image_only" ? "image" : dir.media_rule.value === "video_only" ? "video" : "any";
  const trans = dir.transitions.value;
  const us = new Set(prev?.user_set ?? []);
  const motion = us.has("motion") && prev ? prev.motion : sc.motion || dir.motion_default.value;
  const transition_in = us.has("transition_in") && prev ? prev.transition_in : i === 0 ? "cut" : sc.transition || trans[i % trans.length] || "cut";
  const direction = d ? directionOf(d, intent, want, motion, transition_in, dir, sc.caption ?? null) : prev?.direction;
  return {
    ...(direction ? { direction } : {}),
    ...(prev?.user_set?.length ? { user_set: prev.user_set } : {}),
    idx: sc.idx, intent, narration: sc.narration ?? "",
    duration_s: num(sc.duration_s) ?? num(sc.audio_duration_s),
    media: { want, active: { asset_id: sc.asset_id ?? null, branch: prev?.media.active.branch ?? null }, options: prev?.media.options ?? [], manual_lock: false },
    motion, transition_in,
    crop: prev?.crop ?? { mode: "auto", x: 0.5, y: 0.5, zoom: 1 },
    caption: { text: sc.caption ?? null, style: dir.caption_style.value },
    sfx: dir.sfx_policy.value === "off" ? null : sc.sfx ?? null,
    needs_review: sc.status === "needs_review" || !sc.asset_id,
  };
}

/** Creative Director determinístico: roteiro/cenas + DNA → plano v2. Preserva cenas travadas do plano anterior. */
export function buildPlan(prod: ProductionRow, scenes: SceneRow[], styleProfileRaw: unknown, prev?: ProductionPlan | null, by: ProductionPlan["generated_by"] = "creative_director", directives?: SceneDirective[]): ProductionPlan {
  const settings = isObj(prod.settings) ? prod.settings : {};
  const hasProfile = isObj(styleProfileRaw) && Object.keys(styleProfileRaw).length > 0;
  const profile = hasProfile ? readStyleProfile(styleProfileRaw) : null;
  const dna = !!profile && !profile.source.migrated_from_legacy;
  const dir = directionFrom(dna ? profile : null, settings);
  const sorted = [...scenes].sort((a, b) => a.idx - b.idx);
  const byIdx = new Map((prev?.scenes ?? []).map((s) => [s.idx, s]));
  const notes: string[] = [];
  if (!dna) notes.push("sem DNA v2 da referência: direção com valores padrão");
  const locked = sorted.filter((s) => byIdx.get(s.idx)?.media.manual_lock).length;
  if (locked) notes.push(`${locked} cena(s) com escolha manual preservada(s)`);
  return {
    version: PLAN_VERSION, revision: (prev?.revision ?? 0) + 1, generated_by: by, generated_at: new Date().toISOString(),
    production_id: prod.id, aspect: prod.aspect || "9:16",
    source: { style_id: prod.style_id ?? null, reference_id: prod.reference_id ?? null, dna_v2: dna },
    direction: dir,
    scenes: sorted.map((s, i) => sceneFrom(s, i, sorted.length, dir, byIdx.get(s.idx), directives?.[s.idx])),
    notes,
  };
}

export type PlanRead = { plan: ProductionPlan; origin: "stored_v2" | "upgraded_v1"; issues: string[] };

/** Lê o plano salvo; inválido/ausente (produção antiga) → derivado das cenas sem gravar nada. */
export function readPlan(prod: ProductionRow, scenes: SceneRow[], styleProfileRaw: unknown): PlanRead {
  const raw = prod.production_plan;
  if (isObj(raw) && raw["version"] === PLAN_VERSION) {
    const r = ProductionPlan.safeParse(raw);
    if (r.success) return { plan: r.data, origin: "stored_v2", issues: [] };
    const issues = r.error.issues.slice(0, 5).map((i) => `${i.path.join(".")}: ${i.message}`);
    return { plan: buildPlan(prod, scenes, styleProfileRaw, null, "upgrade_v1"), origin: "upgraded_v1", issues };
  }
  return { plan: buildPlan(prod, scenes, styleProfileRaw, null, "upgrade_v1"), origin: "upgraded_v1", issues: [] };
}

/** Escolha manual de mídia (NLE): trava a cena contra rotinas automáticas. */
export function lockSceneMedia(plan: ProductionPlan, idx: number, assetId: string | null, branch: "A" | "B" | null): ProductionPlan {
  return { ...plan, revision: plan.revision + 1, generated_by: "nle", generated_at: new Date().toISOString(),
    scenes: plan.scenes.map((s) => (s.idx === idx ? { ...s, needs_review: false, media: { ...s.media, active: { asset_id: assetId, branch }, manual_lock: true } } : s)) };
}

export type SceneChoice = { idx: number; asset_id: string | null; branch: "A" | "B" | null; locked: boolean };

/** Aplica escolhas do NLE (A/B, trava ou destrava) sobre o plano atual; cenas não citadas ficam intactas. */
export function applySceneChoices(plan: ProductionPlan, choices: SceneChoice[]): ProductionPlan {
  if (!choices.length) return plan;
  const by = new Map(choices.map((c) => [c.idx, c]));
  return { ...plan, revision: plan.revision + 1, generated_by: "nle", generated_at: new Date().toISOString(),
    scenes: plan.scenes.map((s) => {
      const c = by.get(s.idx);
      if (!c) return s;
      return { ...s, needs_review: c.locked ? false : s.needs_review, media: { ...s.media, active: { asset_id: c.asset_id, branch: c.branch }, manual_lock: c.locked } };
    }) };
}

export type AgentSceneOptions = { idx: number; options: Candidate[] };

/** Opções A/B vindas do agente (Etapa 5). B igual a A é descartada (nunca inventa 2ª opção);
 *  cena com trava manual recebe as opções mas mantém a escolha do usuário. */
export function mergeAgentOptions(plan: ProductionPlan, entries: AgentSceneOptions[]): ProductionPlan {
  if (!entries.length) return plan;
  const by = new Map(entries.map((e) => [e.idx, e.options]));
  return { ...plan, revision: plan.revision + 1, generated_by: "agent", generated_at: new Date().toISOString(),
    scenes: plan.scenes.map((s) => {
      const raw = by.get(s.idx);
      if (!raw) return s;
      const a = raw.find((o) => o.branch === "A");
      const b = raw.find((o) => o.branch === "B");
      const same = !!a && !!b && ((!!a.url && a.url === b.url) || (!!a.asset_id && a.asset_id === b.asset_id));
      const options = [a, same ? undefined : b].filter((o): o is Candidate => !!o);
      const active = s.media.manual_lock || !a ? s.media.active : { asset_id: a.asset_id, branch: "A" as const };
      return { ...s, media: { ...s.media, options, active } };
    }) };
}

export const FRAMING_MOTIONS = ["zoom_in", "zoom_out", "pan_left", "pan_right", "parallax"] as const;
export const FRAMING_TRANSITIONS = ["cut", "fade", "flash", "zoom", "whip", "glitch"] as const;
export type SceneFraming = { idx: number; crop?: { x: number; y: number; zoom: number } | null | undefined; motion?: string | null | undefined; transition_in?: string | null | undefined };

/** Ajuste de enquadramento/movimento/transição do editor. null = volta ao automático (sai de user_set). */
export function applySceneFraming(plan: ProductionPlan, edits: SceneFraming[]): ProductionPlan {
  if (!edits.length) return plan;
  const by = new Map(edits.map((e) => [e.idx, e]));
  const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
  return { ...plan, revision: plan.revision + 1, generated_by: "nle", generated_at: new Date().toISOString(),
    scenes: plan.scenes.map((s) => {
      const e = by.get(s.idx);
      if (!e) return s;
      const us = new Set(s.user_set ?? []);
      const next: PlanScene = { ...s };
      if (e.crop !== undefined) {
        if (e.crop) { next.crop = { mode: "fill", x: clamp(e.crop.x, 0, 1), y: clamp(e.crop.y, 0, 1), zoom: clamp(e.crop.zoom, 1, 2.5) }; us.add("crop"); }
        else { next.crop = { mode: "auto", x: 0.5, y: 0.5, zoom: 1 }; us.delete("crop"); }
      }
      if (e.motion !== undefined) {
        if (e.motion && (FRAMING_MOTIONS as readonly string[]).includes(e.motion)) { next.motion = e.motion; us.add("motion"); } else us.delete("motion");
      }
      if (e.transition_in !== undefined) {
        if (e.transition_in && (FRAMING_TRANSITIONS as readonly string[]).includes(e.transition_in)) { next.transition_in = e.transition_in; us.add("transition_in"); } else us.delete("transition_in");
      }
      next.user_set = [...us].sort() as PlanScene["user_set"];
      return next;
    }) };
}
