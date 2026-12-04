/**
 * Base de conhecimento audiovisual (Bloco B): recuperação determinística de princípios.
 * Isolamento: princípios de canal só valem para a mesma referência do mesmo dono.
 * O DNA medido da referência sempre vence um princípio genérico em conflito.
 */
export type Principle = {
  id: string; user_id: string | null; scope: "universal" | "platform" | "channel" | string;
  platform: string | null; niche: string | null; format: "short" | "long" | "any" | string;
  pillar: string; rule: string; source: string; confidence: "low" | "medium" | "high" | string;
  version: number; status: "approved" | "candidate" | "rejected" | string; reference_id: string | null;
};
export type KnowledgeContext = { userId: string; referenceId: string | null; format: "short" | "long"; niche: string | null; platform: string | null };

const CONF: Record<string, number> = { high: 3, medium: 2, low: 1 };
const PILLAR_ORDER = ["hook", "structure", "curiosity", "tension", "payoff", "narration", "visual", "energy", "editing", "sound", "captions"];

/** Detecta o nicho pelo tema/DNA (heurística simples, só para escolher princípios). */
export function nicheOf(text: string): string | null {
  const t = text.toLowerCase();
  if (/marvel|dc |her[óo]i|anime|filme|s[ée]rie|personagem|vingador|thor|naruto|batman|homem[- ]aranha/.test(t)) return "cultura_pop";
  if (/hist[óo]ria|novela|caso|crime|mist[ée]rio|suspense|trag[ée]dia/.test(t)) return "historias";
  if (/curiosidade|fatos?|recorde|sabia|corpo humano|ci[êe]ncia|mundo/.test(t)) return "curiosidades";
  return null;
}

export function retrievePrinciples(all: Principle[], ctx: KnowledgeContext, limit = 12): Principle[] {
  const eligible = all.filter((p) => {
    if (p.status !== "approved") return false;
    if (p.user_id && p.user_id !== ctx.userId) return false; // nunca de outro usuário
    if (p.scope === "channel" && (!ctx.referenceId || p.reference_id !== ctx.referenceId)) return false; // nunca de outro canal
    if (p.format !== "any" && p.format !== ctx.format) return false;
    if (p.niche && p.niche !== ctx.niche) return false;
    if (p.scope === "platform" && p.platform && ctx.platform && !(p.platform === ctx.platform || (p.platform === "shorts" && ctx.format === "short") || (p.platform === "youtube_long" && ctx.format === "long"))) return false;
    return true;
  });
  const score = (p: Principle) => (p.scope === "channel" ? 100 : 0) + (p.niche ? 20 : 0) + (p.format !== "any" ? 10 : 0) + (CONF[p.confidence] ?? 0);
  return eligible
    .sort((a, b) => score(b) - score(a) || PILLAR_ORDER.indexOf(a.pillar) - PILLAR_ORDER.indexOf(b.pillar) || a.id.localeCompare(b.id))
    .slice(0, limit);
}

export function principlesPrompt(ps: Principle[]): string {
  if (!ps.length) return "";
  return "\nCONHECIMENTO AUDIOVISUAL APLICÁVEL (use como direção; se conflitar com o DNA medido da referência, o DNA vence). Liste em principles_applied os ids que você realmente aplicou:\n" +
    ps.map((p) => `- [${p.id}] (${p.scope}${p.niche ? "/" + p.niche : ""}, ${p.pillar}, confiança ${p.confidence}) ${p.rule}`).join("\n");
}

/** Feedback aprovado vira princípio CANDIDATO do canal; só entra na recuperação após validação humana. */
export function candidateFromFeedback(f: { user_id: string; reference_id: string | null; target: string; verdict: string; note: string | null; id: string }) {
  if (f.verdict !== "approved" || !f.note?.trim() || !f.reference_id) return null;
  return { user_id: f.user_id, scope: "channel", format: "any", pillar: f.target, rule: f.note.trim().slice(0, 500), source: "feedback humano", evidence: `feedback ${f.id}`,
    confidence: "medium", status: "candidate", reference_id: f.reference_id, origin_feedback_id: f.id };
}
