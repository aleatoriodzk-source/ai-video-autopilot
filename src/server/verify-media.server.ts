// S2-B — verificação temporal dedicada da Etapa 5. Isolada de aiJson/geminiJson/geminiOne:
// exatamente UMA chamada HTTP por solicitação, sem retry e sem fallback de modelo. Com várias chaves, o pool escolhe
// uma com capacidade ANTES da chamada; uma chave limitada nunca é trocada por outra na mesma solicitação.
// O modelo só PROPÕE; a decisão final é do núcleo determinístico no agente (agent/temporal_verifier.py).
// Orçamento e duplicidade são decididos aqui, no livro persistente (usage_records), nunca só em memória.
import { z } from "zod";

export const VERIFY_OPERATION = "verify_scene_media";
export const VERIFY_PROMPT_VERSION = "s2b-v1";
export const VERIFY_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"] as const;
export const VERIFY_LIMITS = {
  frames: 12, frameBytes: 200_000, totalBytes: 3_000_000, timeoutMs: 30_000,
  perCandidate: 2, perProductionCalls: 30, perProductionTokens: 400_000,
  tokensPerFrame: 300, tokensText: 600,
  keyFailures: 3, keyCooldownMs: 60_000, keyAuthCooldownMs: 600_000,
} as const;
/** Autorização explícita: lista de produções liberadas, definida só no servidor. Vazia = tudo bloqueado. */
export const VERIFY_ALLOW_ENV = "VERIFY_MEDIA_ALLOWED_PRODUCTIONS";

/** Chaves distintas, na ordem informada. Nunca aparecem em log, erro ou resposta. */
export function parseGeminiKeys(raw: string | undefined): string[] {
  return [...new Set((raw ?? "").split(/[\s,;]+/).map((k) => k.trim()).filter((k) => k.length >= 10))];
}
type KeyState = { dailyUntil: number; cooldownUntil: number; failures: number; inFlight: number; windowStart: number; rpm: number; tpm: number; calls: number; tokens: number };
export type KeyPick = { key: string; id: string } | { blocked: "daily" | "cooldown"; retry_after_s: number };
/** Pool em memória do servidor (por instância): distribui entre as chaves do usuário e respeita cota, limite por minuto e
 *  falhas de cada uma. O orçamento da produção continua no livro persistente — o pool nunca o substitui. */
export class GeminiKeyPool {
  private states = new Map<string, KeyState>();
  private state(key: string, now: number): KeyState {
    let s = this.states.get(key);
    if (!s) {
      s = { dailyUntil: 0, cooldownUntil: 0, failures: 0, inFlight: 0, windowStart: now, rpm: 0, tpm: 0, calls: 0, tokens: 0 };
      this.states.set(key, s);
    }
    if (now - s.windowStart >= 60_000) Object.assign(s, { windowStart: now, rpm: 0, tpm: 0 });
    if (s.failures >= VERIFY_LIMITS.keyFailures && s.cooldownUntil <= now) s.failures = 0;
    return s;
  }
  /** Chave livre com menos chamadas em andamento e menos uso no minuto. Sem chave livre, diz por quê (sem chamar). */
  pick(keys: string[], now: Date): KeyPick {
    const ms = now.getTime();
    const all = keys.map((key) => ({ key, s: this.state(key, ms) }));
    const free = all.filter(({ s }) => s.dailyUntil <= ms && s.cooldownUntil <= ms && s.failures < VERIFY_LIMITS.keyFailures);
    if (free.length === 0) {
      const waits = all.filter(({ s }) => s.dailyUntil <= ms).map(({ s }) => s.cooldownUntil - ms);
      return waits.length === 0 ? { blocked: "daily", retry_after_s: 0 } : { blocked: "cooldown", retry_after_s: Math.max(1, Math.ceil(Math.min(...waits) / 1000)) };
    }
    free.sort((a, b) => a.s.inFlight - b.s.inFlight || a.s.rpm - b.s.rpm || a.s.tpm - b.s.tpm);
    const chosen = free[0]!;
    chosen.s.inFlight += 1;
    return { key: chosen.key, id: chosen.key };
  }
  /** Solicitação barrada antes de chegar ao provedor: devolve a vaga sem contar uso. */
  release(id: string, now: Date) {
    const s = this.state(id, now.getTime());
    s.inFlight = Math.max(0, s.inFlight - 1);
  }
  record(id: string, outcome: "ok" | VerifyErrorCode, tokens: number, now: Date, retryAfterS?: number) {
    const ms = now.getTime();
    const s = this.state(id, ms);
    s.inFlight = Math.max(0, s.inFlight - 1);
    s.rpm += 1;
    s.calls += 1;
    s.tpm += Math.max(0, tokens);
    s.tokens += Math.max(0, tokens);
    if (outcome === "ok") s.failures = 0;
    else if (outcome === "quota_daily") s.dailyUntil = new Date(quotaDayStart(now)).getTime() + 86_400_000;
    else if (outcome === "rate_rpm" || outcome === "rate_tpm") s.cooldownUntil = ms + Math.max(5, retryAfterS ?? 60) * 1000;
    else if (outcome === "auth") s.cooldownUntil = ms + VERIFY_LIMITS.keyAuthCooldownMs;
    else if (outcome === "unavailable" || outcome === "timeout") {
      s.failures += 1;
      if (s.failures >= VERIFY_LIMITS.keyFailures) s.cooldownUntil = ms + VERIFY_LIMITS.keyCooldownMs;
    }
  }
  /** Só contagens: nenhuma chave sai daqui. */
  stats(keys: string[], now: Date) {
    const ms = now.getTime();
    const rows = keys.map((k) => this.state(k, ms));
    return { keys: rows.length, available: rows.filter((s) => s.dailyUntil <= ms && s.cooldownUntil <= ms && s.failures < VERIFY_LIMITS.keyFailures).length,
      inFlight: rows.reduce((n, s) => n + s.inFlight, 0), calls: rows.reduce((n, s) => n + s.calls, 0), tokens: rows.reduce((n, s) => n + s.tokens, 0) };
  }
}
export const defaultKeyPool = new GeminiKeyPool();

const uuid = z.string().uuid();
const num = z.number().finite();
const DATA_PREFIX = "data:image/jpeg;base64,";
const frameBytes = (data: string) => Math.floor(((data.length - DATA_PREFIX.length) * 3) / 4);

const Frame = z.object({
  t: num.min(0),
  zone: z.enum(["INSIDE", "OUTSIDE"]),
  data: z.string().max(280_000).regex(/^data:image\/jpeg;base64,[A-Za-z0-9+/]+={0,2}$/),
}).strict();

export const VerifyInput = z.object({
  action: z.literal(VERIFY_OPERATION),
  job_id: uuid,
  production_id: uuid,
  scene_idx: z.number().int().min(0).max(999),
  candidate_id: z.string().regex(/^[a-f0-9]{16,64}$/),
  phase: z.enum(["main", "border_probe"]),
  window_s: z.tuple([num.min(0), num.positive()]),
  duration_s: num.positive().max(21_600),
  prompt_version: z.literal(VERIFY_PROMPT_VERSION),
  model: z.enum(VERIFY_MODELS),
  request: z.object({ subject: z.string().max(300), action: z.string().min(1).max(600), context: z.string().max(600) }).strict(),
  dna: z.object({ media_rule: z.string().max(40).optional(), style: z.string().max(300).optional() }).strict(),
  frames: z.array(Frame).min(2).max(VERIFY_LIMITS.frames),
}).strict().superRefine((v, ctx) => {
  const fail = (message: string) => ctx.addIssue({ code: z.ZodIssueCode.custom, message });
  const [a, b] = v.window_s;
  if (b <= a || a >= v.duration_s) return fail("janela inválida");
  const end = Math.min(b, v.duration_s);
  const seen = new Set<number>();
  let total = 0, inside = 0;
  for (const f of v.frames) {
    const bytes = frameBytes(f.data);
    total += bytes;
    if (bytes > VERIFY_LIMITS.frameBytes) fail("quadro acima de 200 KB");
    if (f.t > v.duration_s + 0.05) fail("timestamp além da duração");
    if (seen.has(f.t)) fail("timestamp duplicado");
    seen.add(f.t);
    const zone = f.t >= a && f.t <= end ? "INSIDE" : "OUTSIDE";
    if (zone !== f.zone) fail("zona não corresponde à janela");
    if (zone === "INSIDE") inside++;
  }
  if (total > VERIFY_LIMITS.totalBytes) fail("payload acima de 3 MB");
  if (inside < 2) fail("menos de 2 quadros dentro da janela");
});
export type VerifyInputT = z.infer<typeof VerifyInput>;

const ts = z.array(num.min(0)).max(VERIFY_LIMITS.frames);
const match = z.boolean().nullable();
export const Proposal = z.object({
  decision: z.enum(["APPROVED", "REJECTED", "NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW"]),
  confidence: z.enum(["low", "medium", "high"]),
  subject_match: match, action_match: match, context_match: match, temporal_match: match, dna_match: match,
  action_visible_timestamps_s: ts,
  action_elsewhere_timestamps_s: ts,
  action_partial_timestamps_s: ts,
  visual_evidence: z.array(z.object({ timestamp_s: num.min(0), observation: z.string().max(400) }).strict()).max(VERIFY_LIMITS.frames),
  uncertainty: z.string().max(800),
}).strict();
export type ProposalT = z.infer<typeof Proposal>;

export type VerifyErrorCode =
  | "invalid_payload" | "forbidden" | "not_authorized" | "no_key"
  | "candidate_limit" | "duplicate_call" | "probe_without_main" | "budget_calls" | "budget_tokens" | "ledger_unavailable"
  | "circuit_open" | "rate_rpm" | "rate_tpm" | "quota_daily" | "auth" | "bad_request" | "unavailable" | "timeout" | "invalid_json";
export type VerifyErrorClass = "request" | "blocked" | "budget" | "rate_limit" | "quota" | "auth" | "upstream" | "timeout" | "response";
export type VerifyError = { code: VerifyErrorCode; class: VerifyErrorClass; message: string; retry_after_s?: number };
export type VerifyResult =
  | { ok: true; model: string; prompt_version: string; phase: "main" | "border_probe"; proposal: ProposalT; usage: { input_tokens: number; output_tokens: number }; latency_ms: number }
  | { ok: false; error: VerifyError };

const CLASS: Record<VerifyErrorCode, VerifyErrorClass> = {
  invalid_payload: "request", forbidden: "blocked", not_authorized: "blocked", no_key: "auth",
  candidate_limit: "budget", duplicate_call: "budget", probe_without_main: "budget", budget_calls: "budget", budget_tokens: "budget",
  ledger_unavailable: "blocked", circuit_open: "quota", rate_rpm: "rate_limit", rate_tpm: "rate_limit", quota_daily: "quota",
  auth: "auth", bad_request: "request", unavailable: "upstream", timeout: "timeout", invalid_json: "response",
};
const MESSAGE: Record<VerifyErrorCode, string> = {
  invalid_payload: "Solicitação fora do contrato", forbidden: "Job, produção e usuário não correspondem",
  not_authorized: "Verificação por IA não autorizada para esta produção", no_key: "Chave Gemini ausente no servidor",
  candidate_limit: "Limite de 2 chamadas por candidato atingido", duplicate_call: "Chamada duplicada para a mesma fase",
  probe_without_main: "Sonda de borda sem análise principal concluída", budget_calls: "Limite de 30 chamadas da produção atingido",
  budget_tokens: "Limite de 400.000 tokens de entrada da produção atingido", ledger_unavailable: "Registro de consumo indisponível",
  circuit_open: "Cota diária esgotada: verificação suspensa até a renovação", rate_rpm: "Limite de solicitações por minuto",
  rate_tpm: "Limite de tokens por minuto", quota_daily: "Cota diária esgotada", auth: "Chave Gemini recusada",
  bad_request: "Solicitação recusada pelo provedor", unavailable: "Provedor indisponível", timeout: "Tempo limite de 30 s excedido",
  invalid_json: "Resposta do provedor fora do contrato",
};
const STATUS: Partial<Record<VerifyErrorCode, number>> = {
  invalid_payload: 400, forbidden: 403, not_authorized: 403, rate_rpm: 429, rate_tpm: 429, quota_daily: 429, circuit_open: 429,
  candidate_limit: 409, duplicate_call: 409, probe_without_main: 409, budget_calls: 409, budget_tokens: 409, timeout: 504,
};
export const verifyError = (code: VerifyErrorCode, retry_after_s?: number): VerifyResult => ({
  ok: false,
  error: { code, class: CLASS[code], message: MESSAGE[code], ...(retry_after_s !== undefined ? { retry_after_s } : {}) },
});
export const verifyHttpStatus = (r: VerifyResult) => (r.ok ? 200 : (STATUS[r.error.code] ?? 502));

/** Produção liberada somente por lista explícita no servidor. Nada que o agente envie ou grave no job libera. */
export function verifyAuthorized(productionId: string, allowList: string | undefined): boolean {
  const ids = (allowList ?? "").split(/[\s,;]+/).map((s) => s.trim().toLowerCase()).filter((s) => uuid.safeParse(s).success);
  return ids.includes(productionId.toLowerCase());
}

/** Classifica a falha do provedor sem tratar todo 429 como cota diária. Nunca inclui o corpo bruto na mensagem. */
export function classifyUpstream(status: number, body: unknown, retryAfterHeader?: string | null): VerifyResult {
  const err = (body as { error?: { message?: unknown; status?: unknown; details?: unknown } } | null)?.error;
  const details = Array.isArray(err?.details) ? (err.details as Record<string, unknown>[]) : [];
  const text = `${typeof err?.message === "string" ? err.message : ""} ${JSON.stringify(details).slice(0, 4000)}`;
  let retry: number | undefined;
  for (const d of details) {
    const m = /^(\d+(?:\.\d+)?)s$/.exec(String(d["retryDelay"] ?? ""));
    if (m) retry = Math.ceil(Number(m[1]));
  }
  const header = Number(retryAfterHeader);
  if (retry === undefined && retryAfterHeader && Number.isFinite(header) && header >= 0) retry = Math.ceil(header);
  if (status === 429) {
    if (/per\s?day|perday|daily/i.test(text)) return verifyError("quota_daily");
    if (/token/i.test(text)) return verifyError("rate_tpm", retry ?? 60);
    return verifyError("rate_rpm", retry ?? 60);
  }
  if (status === 401 || status === 403 || (status === 400 && /api[ _-]?key/i.test(text))) return verifyError("auth");
  if (status === 408 || status === 504) return verifyError("timeout");
  if (status >= 500) return verifyError("unavailable", retry);
  return verifyError("bad_request");
}

export type LedgerRow = { id: string; created_at: string; units: number; unit_name: string };
/** Livro de consumo persistente (usage_records, schema atual). unit_name = "tokens_in|fase|candidato|resultado". */
export interface VerifyLedger {
  rows(productionId: string): Promise<LedgerRow[]>;
  dailyBlocked(userId: string, sinceIso: string): Promise<boolean>;
  reserve(r: { userId: string; jobId: string; productionId: string; provider: string; unit_name: string }): Promise<string | null>;
  settle(id: string, patch: { units: number; unit_name: string }): Promise<void>;
  remove(id: string): Promise<void>;
}
const tag = (phase: string, cand: string, outcome: string) => `tokens_in|${phase}|${cand}|${outcome}`;
const parseTag = (s: string) => {
  const [, phase = "", cand = "", outcome = ""] = s.split("|");
  return { phase, cand, outcome };
};
/** Última renovação da cota diária do provedor (meia-noite do Pacífico, aproximada para 08:00 UTC). */
export function quotaDayStart(now: Date): string {
  const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 8));
  if (d.getTime() > now.getTime()) d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString();
}
async function candidateKey(i: VerifyInputT) {
  const b = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${i.production_id}|${i.scene_idx}|${i.candidate_id}`));
  return [...new Uint8Array(b)].slice(0, 8).map((x) => x.toString(16).padStart(2, "0")).join("");
}

const SCHEMA = {
  type: "object",
  required: ["decision", "confidence", "subject_match", "action_match", "context_match", "temporal_match", "dna_match",
    "action_visible_timestamps_s", "action_elsewhere_timestamps_s", "action_partial_timestamps_s", "visual_evidence", "uncertainty"],
  properties: {
    decision: { type: "string", enum: ["APPROVED", "REJECTED", "NEEDS_MORE_ANALYSIS", "NEEDS_REVIEW"] },
    confidence: { type: "string", enum: ["low", "medium", "high"] },
    subject_match: { type: ["boolean", "null"] }, action_match: { type: ["boolean", "null"] }, context_match: { type: ["boolean", "null"] },
    temporal_match: { type: ["boolean", "null"] }, dna_match: { type: ["boolean", "null"] },
    action_visible_timestamps_s: { type: "array", items: { type: "number" } },
    action_elsewhere_timestamps_s: { type: "array", items: { type: "number" } },
    action_partial_timestamps_s: { type: "array", items: { type: "number" } },
    visual_evidence: { type: "array", items: { type: "object", required: ["timestamp_s", "observation"], properties: { timestamp_s: { type: "number" }, observation: { type: "string" } } } },
    uncertainty: { type: "string" },
  },
} as const;

export function buildGeminiBody(i: VerifyInputT) {
  const [a, b] = i.window_s;
  const intro = [
    `Você audita se um trecho de vídeo mostra o que a cena pede. Versão ${i.prompt_version}. Fase: ${i.phase}.`,
    `Janela avaliada: de ${a}s a ${b}s de um vídeo com ${i.duration_s}s. Cada quadro traz o timestamp absoluto e a zona (INSIDE = dentro da janela, OUTSIDE = fora).`,
    `Pedido — identidade: ${i.request.subject || "(não informada)"} | ação: ${i.request.action} | contexto: ${i.request.context || "(não informado)"}.`,
    `DNA: ${i.dna.media_rule ?? "-"} ${i.dna.style ?? ""}`.trim(),
    "Avalie identidade, ação e contexto SEPARADAMENTE: a presença da identidade não comprova a ação.",
    "Quadros OUTSIDE servem só de contexto e nunca comprovam a janela: ação vista apenas fora vai em action_elsewhere_timestamps_s.",
    "Cite somente timestamps dos quadros recebidos. Ação incompleta (começando ou terminando) vai em action_partial_timestamps_s.",
    "Sem evidência clara, responda NEEDS_REVIEW ou NEEDS_MORE_ANALYSIS; nunca aprove por título, suposição ou quadro fora da janela.",
  ].join("\n");
  const parts: Record<string, unknown>[] = [{ text: intro }];
  for (const f of i.frames) {
    parts.push({ text: `Quadro t=${f.t}s zona=${f.zone}` });
    parts.push({ inline_data: { mime_type: "image/jpeg", data: f.data.slice(DATA_PREFIX.length) } });
  }
  return { contents: [{ role: "user", parts }], generationConfig: { temperature: 0, responseMimeType: "application/json", responseJsonSchema: SCHEMA } };
}

export type VerifyDeps = {
  ledger: VerifyLedger;
  fetch: typeof fetch;
  /** Uma ou mais chaves do usuário (separadas por vírgula). Sem pool, vale só a primeira. */
  apiKey: () => Promise<string | undefined>;
  keyPool?: GeminiKeyPool;
  allowList: string | undefined;
  /** Etapa 5 real: o dono liga a verificação nas próprias configurações (lidas no servidor) e o job não é piloto. */
  ownerEnabled?: () => Promise<boolean>;
  productionOwner: (productionId: string) => Promise<string | null>;
  now?: () => Date;
};
export type VerifyCaller = { userId: string; job: { id: string; user_id: string; production_id: string | null } };

/** Fluxo completo: contrato → vínculo → autorização → orçamento persistente → 1 chamada → contrato da resposta → registro. */
export async function verifySceneMedia(deps: VerifyDeps, caller: VerifyCaller, raw: unknown): Promise<VerifyResult> {
  const parsed = VerifyInput.safeParse(raw);
  if (!parsed.success) return verifyError("invalid_payload");
  const i = parsed.data;
  const { job, userId } = caller;
  if (job.id !== i.job_id || job.user_id !== userId || !job.production_id || job.production_id !== i.production_id) return verifyError("forbidden");
  if ((await deps.productionOwner(i.production_id)) !== userId) return verifyError("forbidden");
  // Autorização só do servidor: lista explícita OU configuração guardada do dono. Nada enviado pelo agente libera.
  if (!verifyAuthorized(i.production_id, deps.allowList) && (await deps.ownerEnabled?.().catch(() => false)) !== true) return verifyError("not_authorized");
  const keys = parseGeminiKeys(await deps.apiKey());
  if (keys.length === 0) return verifyError("no_key");

  const now = deps.now ?? (() => new Date());
  const pool = deps.keyPool;
  const picked: KeyPick = pool ? pool.pick(keys, now()) : { key: keys[0]!, id: keys[0]! };
  // Todas as chaves em cota diária = suspenso até a renovação; só em espera por minuto = limite temporário, sem chamada.
  if ("blocked" in picked) return picked.blocked === "daily" ? verifyError("circuit_open") : verifyError("rate_rpm", picked.retry_after_s);
  const key = picked.key;
  const giveBack = () => pool?.release(picked.id, now());
  const cand = await candidateKey(i);
  const estimate = VERIFY_LIMITS.tokensText + i.frames.length * VERIFY_LIMITS.tokensPerFrame;
  const check = (rows: LedgerRow[], own?: string): VerifyErrorCode | null => {
    const sorted = [...rows].sort((x, y) => x.created_at.localeCompare(y.created_at) || x.id.localeCompare(y.id));
    const before = own ? sorted.slice(0, Math.max(0, sorted.findIndex((r) => r.id === own))) : sorted;
    if (own && !sorted.some((r) => r.id === own)) return "ledger_unavailable";
    if (before.length >= VERIFY_LIMITS.perProductionCalls) return "budget_calls";
    if (before.reduce((s, r) => s + Math.max(0, Number(r.units) || 0), 0) + estimate > VERIFY_LIMITS.perProductionTokens) return "budget_tokens";
    const mine = before.map((r) => parseTag(r.unit_name)).filter((t) => t.cand === cand);
    if (mine.length >= VERIFY_LIMITS.perCandidate) return "candidate_limit";
    if (mine.some((t) => t.phase === i.phase)) return "duplicate_call";
    if (i.phase === "border_probe" && !mine.some((t) => t.phase === "main" && t.outcome === "ok")) return "probe_without_main";
    return null;
  };

  let id: string | null = null;
  try {
    // Uma chave só: o bloqueio diário persistente vale para o usuário. Várias chaves: cada uma tem a própria cota no pool.
    if (keys.length === 1 && (await deps.ledger.dailyBlocked(userId, quotaDayStart(now())))) { giveBack(); return verifyError("circuit_open"); }
    const pre = check(await deps.ledger.rows(i.production_id));
    if (pre) { giveBack(); return verifyError(pre); }
    // Reserva ANTES da chamada e confere a própria posição: duas solicitações simultâneas não passam juntas.
    id = await deps.ledger.reserve({ userId, jobId: job.id, productionId: i.production_id, provider: `Gemini (${i.model})`, unit_name: tag(i.phase, cand, "pending") });
    if (!id) { giveBack(); return verifyError("ledger_unavailable"); }
    const post = check(await deps.ledger.rows(i.production_id), id);
    if (post) {
      await deps.ledger.remove(id);
      giveBack();
      return verifyError(post);
    }
  } catch {
    if (id) await deps.ledger.remove(id).catch(() => {});
    giveBack();
    return verifyError("ledger_unavailable"); // sem livro confiável não há chamada
  }

  const started = Date.now();
  let result: VerifyResult;
  let tokens = estimate; // falha sem contagem do provedor consome a estimativa (conservador)
  try {
    const res = await deps.fetch(`https://generativelanguage.googleapis.com/v1beta/models/${i.model}:generateContent`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-goog-api-key": key },
      body: JSON.stringify(buildGeminiBody(i)),
      signal: AbortSignal.timeout(VERIFY_LIMITS.timeoutMs),
    });
    const body: unknown = await res.json().catch(() => null);
    if (!res.ok) {
      result = classifyUpstream(res.status, body, res.headers.get("retry-after"));
    } else {
      const b = body as { candidates?: { content?: { parts?: { text?: string }[] } }[]; usageMetadata?: { promptTokenCount?: number; candidatesTokenCount?: number } } | null;
      const input = Number(b?.usageMetadata?.promptTokenCount);
      if (Number.isFinite(input) && input > 0) tokens = Math.round(input);
      let proposal: unknown = null;
      try {
        proposal = JSON.parse(b?.candidates?.[0]?.content?.parts?.map((p) => p.text ?? "").join("") ?? "");
      } catch {
        proposal = null;
      }
      const ok = Proposal.safeParse(proposal);
      result = ok.success
        ? { ok: true, model: i.model, prompt_version: i.prompt_version, phase: i.phase, proposal: ok.data,
            usage: { input_tokens: tokens, output_tokens: Math.max(0, Math.round(Number(b?.usageMetadata?.candidatesTokenCount) || 0)) },
            latency_ms: Date.now() - started }
        : verifyError("invalid_json");
    }
  } catch (e) {
    const name = (e as { name?: string } | null)?.name;
    result = verifyError(name === "TimeoutError" || name === "AbortError" ? "timeout" : "unavailable");
  }
  pool?.record(picked.id, result.ok ? "ok" : result.error.code, tokens, now(), result.ok ? undefined : result.error.retry_after_s);
  // O registro guarda fase, candidato e resultado — nunca chave, imagem ou texto do provedor.
  await deps.ledger.settle(id, { units: tokens, unit_name: tag(i.phase, cand, result.ok ? "ok" : result.error.code) }).catch(() => {});
  return result;
}

type Db = { from: (table: string) => any };
/** Livro sobre usage_records. Sem alteração de schema: operation fixa e detalhes em unit_name. */
export function usageLedger(db: Db): VerifyLedger {
  return {
    async rows(productionId) {
      const { data, error } = await db.from("usage_records").select("id,created_at,units,unit_name").eq("production_id", productionId).eq("operation", VERIFY_OPERATION).order("created_at").limit(1000);
      if (error) throw new Error("ledger");
      return (data ?? []) as LedgerRow[];
    },
    async dailyBlocked(userId, sinceIso) {
      const { data, error } = await db.from("usage_records").select("id").eq("user_id", userId).eq("operation", VERIFY_OPERATION).like("unit_name", "%|quota_daily").gte("created_at", sinceIso).limit(1);
      if (error) throw new Error("ledger");
      return (data ?? []).length > 0;
    },
    async reserve(r) {
      const { data, error } = await db.from("usage_records").insert({ user_id: r.userId, job_id: r.jobId, production_id: r.productionId, provider: r.provider, operation: VERIFY_OPERATION, units: 0, unit_name: r.unit_name, cost_usd: 0 }).select("id").single();
      return error || !data ? null : String(data.id);
    },
    async settle(id, patch) {
      await db.from("usage_records").update(patch).eq("id", id);
    },
    async remove(id) {
      await db.from("usage_records").delete().eq("id", id);
    },
  };
}
