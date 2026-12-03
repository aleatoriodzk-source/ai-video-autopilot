/**
 * Integração do perfil v2 (Fase 1/2) com o fluxo real: escolha do perfil forense medido,
 * gravação junto ao legado e associação segura produção → perfil de estilo.
 * Funções puras: quem chama decide se e onde gravar.
 */
import { parseStructured, readStyleProfile, withStructured, STYLE_PROFILE_VERSION, type StructuredStyleProfile } from "./style-profile";

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const isV2 = (v: unknown): v is Obj => isObj(v) && v["version"] === STYLE_PROFILE_VERSION;

/** Primeiro vídeo coletado com perfil forense v2 válido (o mais recente vem primeiro na coleta). */
export function pickStructured(collected: unknown, ids: { referenceId: string | null; analysisId: string }): StructuredStyleProfile | null {
  const vids = isObj(collected) && Array.isArray(collected["videos"]) ? (collected["videos"] as unknown[]) : [];
  const raw = vids.map((v) => (isObj(v) ? v["structured"] : null)).find(isV2);
  if (!raw) return null;
  const p = parseStructured(raw);
  p.source = { reference_id: ids.referenceId, analysis_id: ids.analysisId, migrated_from_legacy: false };
  return p;
}

/** JSON final de style_profiles.profile: campos legados intactos + `structured` quando há medição. */
export function profileToSave(legacy: unknown, structured: StructuredStyleProfile | null): unknown {
  return structured ? withStructured(legacy, structured) : legacy;
}

export type StyleCandidate = { id: string; user_id: string; profile: unknown; created_at?: string; analysis_id?: string; analyses: { reference_id: string | null; user_id: string; created_at?: string; status?: string } | null };
export type StyleLink = { styleId: string | null; reason: "already_linked" | "matched" | "no_reference" | "no_candidate" | "ambiguous" | "invalid_link" };

function eligible(prod: { user_id: string; reference_id: string | null }, c: StyleCandidate): boolean {
  if (c.user_id !== prod.user_id || c.analyses?.user_id !== prod.user_id || c.analyses?.reference_id !== prod.reference_id) return false;
  if (c.analyses.status && c.analyses.status !== "done") return false;
  if (!isObj(c.profile) || !isV2(c.profile["structured"]) || !isObj(c.profile["structured"]["metrics"])) return false;
  const p = readStyleProfile(c.profile);
  return !p.source.migrated_from_legacy && (!p.source.reference_id || p.source.reference_id === prod.reference_id) && (!p.source.analysis_id || !c.analysis_id || p.source.analysis_id === c.analysis_id);
}

const timestamp = (value?: string): number => value && Number.isFinite(Date.parse(value)) ? Date.parse(value) : 0;

/**
 * Perfil para uma produção sem style_id: só do MESMO usuário, ligado (via análise) à MESMA referência
 * e com perfil v2 válido. Versões concluídas ordenadas pela análise e criação do perfil.
 * Vínculo explícito permanece fixo; sem datas confiáveis não se adivinha uma versão.
 */
export function resolveStyleLink(prod: { user_id: string; style_id: string | null; reference_id: string | null }, candidates: StyleCandidate[]): StyleLink {
  if (!prod.reference_id) return { styleId: null, reason: "no_reference" };
  if (prod.style_id) {
    const linked = candidates.find(c => c.id === prod.style_id);
    return linked && eligible(prod, linked) ? { styleId: linked.id, reason: "already_linked" } : { styleId: null, reason: "invalid_link" };
  }
  const ok = candidates.filter(c => eligible(prod, c));
  if (ok.length === 0) return { styleId: null, reason: "no_candidate" };
  ok.sort((a, b) => timestamp(b.analyses?.created_at) - timestamp(a.analyses?.created_at) || timestamp(b.created_at) - timestamp(a.created_at) || a.id.localeCompare(b.id));
  const first = ok[0];
  if (!first) return { styleId: null, reason: "no_candidate" };
  if (ok.length > 1 && !timestamp(first.analyses?.created_at) && !timestamp(first.created_at)) return { styleId: null, reason: "ambiguous" };
  return { styleId: first.id, reason: "matched" };
}
