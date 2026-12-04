/** Roteirista (Bloco B): medição da fala e checagem de estrutura narrativa, sem IA. */
export const BEATS = ["hook", "curiosity_loop", "build", "tension", "reveal", "payoff", "cta"] as const;
export type Beat = (typeof BEATS)[number];

const words = (t: string) => (t.match(/[\p{L}\p{N}]+/gu) ?? []).length;

/** Duração estimada pela cadência medida (palavras/s) + pausas. */
export function estimateSpeech(scenes: { narration: string; pause_after_ms?: number }[], wps: number) {
  const per = scenes.map((s) => Math.round((words(s.narration) / wps + Math.max(0, s.pause_after_ms ?? 0) / 1000) * 100) / 100);
  return { per_scene_s: per, total_s: Math.round(per.reduce((a, b) => a + b, 0) * 100) / 100 };
}

export type StructureIssue = string;
/** Estrutura coerente: abre com gancho, tem revelação/payoff, nada fora de ordem. Formato/DNA decidem o resto. */
export function checkStructure(beats: (string | undefined)[], format: "short" | "long"): StructureIssue[] {
  const b = beats.map((x) => (BEATS as readonly string[]).includes(x ?? "") ? (x as Beat) : "build");
  const out: StructureIssue[] = [];
  if (!b.length) return ["roteiro vazio"];
  if (b[0] !== "hook") out.push("a cena 1 não é gancho");
  if (!b.some((x) => x === "reveal" || x === "payoff")) out.push("sem revelação nem payoff");
  const firstReveal = b.findIndex((x) => x === "reveal" || x === "payoff");
  if (firstReveal >= 0 && firstReveal < Math.floor(b.length * 0.3) && b.length > 4) out.push("revelação cedo demais (antes de 30%)");
  if (format === "short" && b.length > 3 && !b.includes("curiosity_loop") && !b.includes("tension")) out.push("sem loop de curiosidade/tensão");
  const cta = b.indexOf("cta");
  if (cta >= 0 && cta < b.length - 2) out.push("CTA fora do final");
  return out;
}

export function intentOfBeat(beat: string | undefined, fallback: "hook" | "build" | "payoff" | "cta"): "hook" | "build" | "payoff" | "cta" {
  if (beat === "hook") return "hook";
  if (beat === "cta") return "cta";
  if (beat === "reveal" || beat === "payoff") return "payoff";
  if (beat === "build" || beat === "curiosity_loop" || beat === "tension") return "build";
  return fallback;
}
