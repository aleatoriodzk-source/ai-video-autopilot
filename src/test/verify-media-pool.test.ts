import { describe, expect, it, vi } from "vitest";
import { GeminiKeyPool, parseGeminiKeys, verifySceneMedia, VERIFY_LIMITS, type LedgerRow, type VerifyDeps, type VerifyLedger } from "@/server/verify-media.server";

// Offline: provedor e banco são dublês. Nenhuma chamada real.
const A = "key-A-" + "a".repeat(30), B = "key-B-" + "b".repeat(30);
const NOW = new Date(Date.UTC(2027, 0, 2, 12));
const later = (ms: number) => new Date(NOW.getTime() + ms);
const USER = "owner", JOB = "00000000-0000-4000-8000-000000000001", PROD = "00000000-0000-4000-8000-000000000002";
const frame = (t: number, zone: "INSIDE" | "OUTSIDE") => ({ t, zone, data: "data:image/jpeg;base64," + "A".repeat(64) });
const input = (cand: string) => ({
  action: "verify_scene_media", job_id: JOB, production_id: PROD, scene_idx: 0, candidate_id: cand, phase: "main",
  window_s: [10, 20], duration_s: 60, prompt_version: "s2b-v1", model: "gemini-3.5-flash-lite",
  request: { subject: "raquete", action: "bola quica", context: "laboratório" }, dna: {},
  frames: [frame(11, "INSIDE"), frame(15, "INSIDE"), frame(5, "OUTSIDE")],
});
const proposal = {
  decision: "APPROVED", confidence: "high", subject_match: true, action_match: true, context_match: true, temporal_match: true, dna_match: true,
  action_visible_timestamps_s: [11, 15], action_elsewhere_timestamps_s: [], action_partial_timestamps_s: [], visual_evidence: [], uncertainty: "",
};
const ok = () => new Response(JSON.stringify({ candidates: [{ content: { parts: [{ text: JSON.stringify(proposal) }] } }], usageMetadata: { promptTokenCount: 1000, candidatesTokenCount: 50 } }), { status: 200 });
const daily = () => new Response(JSON.stringify({ error: { message: "Quota exceeded: requests per day" } }), { status: 429 });

function deps(keys: string, answer: (key: string) => Response, pool: GeminiKeyPool | undefined = new GeminiKeyPool()) {
  const rows: LedgerRow[] = [];
  let n = 0;
  const ledger: VerifyLedger = {
    rows: async () => rows.map((r) => ({ ...r })),
    dailyBlocked: async () => rows.some((r) => r.unit_name.endsWith("|quota_daily")),
    reserve: async (r) => { const id = `r${String(++n).padStart(4, "0")}`; rows.push({ id, created_at: new Date(Date.UTC(2027, 0, 2, 12, 0, n)).toISOString(), units: 0, unit_name: r.unit_name }); return id; },
    settle: async (id, patch) => { Object.assign(rows.find((r) => r.id === id)!, patch); },
    remove: async (id) => { rows.splice(rows.findIndex((r) => r.id === id), 1); },
  };
  const used: string[] = [];
  const fetchMock = vi.fn(async (_url: unknown, init?: RequestInit) => {
    const key = (init?.headers as Record<string, string>)["x-goog-api-key"] ?? "";
    used.push(key);
    return answer(key);
  });
  const d: VerifyDeps = { ledger, fetch: fetchMock as unknown as typeof fetch, apiKey: async () => keys, allowList: PROD, productionOwner: async () => USER, now: () => NOW, ...(pool ? { keyPool: pool } : {}) };
  const call = (cand: string) => verifySceneMedia(d, { userId: USER, job: { id: JOB, user_id: USER, production_id: PROD } }, input(cand));
  return { call, used, rows, pool };
}
const cand = (n: number) => n.toString(16).padStart(32, "0");

describe("pool de chaves Gemini", () => {
  it("separa chaves distintas e ignora repetidas ou curtas", () => {
    expect(parseGeminiKeys(`${A}, ${B};${A}\n short`)).toEqual([A, B]);
    expect(parseGeminiKeys(undefined)).toEqual([]);
  });

  it("com uma chave só funciona igual", async () => {
    const t = deps(A, ok);
    expect((await t.call(cand(1))).ok).toBe(true);
    expect(t.used).toEqual([A]);
  });

  it("distribui chamadas simultâneas entre as chaves", async () => {
    const t = deps(`${A},${B}`, ok);
    const results = await Promise.all([t.call(cand(1)), t.call(cand(2))]);
    expect(results.every((r) => r.ok)).toBe(true);
    expect([...t.used].sort()).toEqual([A, B]);
  });

  it("chave em cota diária sai do pool sem nova tentativa na mesma solicitação; a outra continua", async () => {
    const t = deps(`${A},${B}`, (k) => (k === A ? daily() : ok()));
    const first = await t.call(cand(1));
    expect(first.ok).toBe(false);
    expect(!first.ok && first.error.code).toBe("quota_daily"); // 1 chamada, sem troca de chave para contornar o limite
    expect(t.used).toEqual([A]);
    expect((await t.call(cand(2))).ok).toBe(true);
    expect((await t.call(cand(3))).ok).toBe(true);
    expect(t.used).toEqual([A, B, B]);
  });

  it("todas as chaves em cota diária: suspende sem chamar o provedor", async () => {
    const t = deps(`${A},${B}`, daily);
    await t.call(cand(1));
    await t.call(cand(2));
    const r = await t.call(cand(3));
    expect(!r.ok && r.error.code).toBe("circuit_open");
    expect(t.used).toHaveLength(2);
    expect(t.rows).toHaveLength(2); // a solicitação barrada não consome orçamento
  });

  it("limite por minuto põe a chave em espera e libera depois", () => {
    const pool = new GeminiKeyPool();
    const p = pool.pick([A], NOW);
    expect("key" in p && p.key).toBe(A);
    pool.record(A, "rate_rpm", 0, NOW, 30);
    expect(pool.pick([A], later(10_000))).toEqual({ blocked: "cooldown", retry_after_s: 20 });
    expect("key" in pool.pick([A], later(31_000))).toBe(true);
  });

  it("três falhas seguidas abrem o disjuntor da chave por um tempo", () => {
    const pool = new GeminiKeyPool();
    for (let i = 0; i < VERIFY_LIMITS.keyFailures; i++) { pool.pick([A, B], NOW); pool.record(A, "unavailable", 0, NOW); pool.release(B, NOW); }
    const p = pool.pick([A, B], NOW);
    expect("key" in p && p.key).toBe(B);
    pool.release(B, NOW);
    expect(pool.stats([A, B], NOW).available).toBe(1);
    expect(pool.stats([A, B], later(VERIFY_LIMITS.keyCooldownMs + 1)).available).toBe(2);
  });

  it("nenhuma chave aparece na resposta, no erro ou no registro de consumo", async () => {
    const t = deps(`${A},${B}`, (k) => (k === A ? daily() : ok()));
    const out = JSON.stringify([await t.call(cand(1)), await t.call(cand(2)), t.rows, t.pool?.stats([A, B], NOW)]);
    expect(out).not.toContain(A);
    expect(out).not.toContain(B);
  });

  it("orçamento da produção continua valendo com várias chaves", async () => {
    const t = deps(`${A},${B}`, ok);
    for (let i = 0; i < VERIFY_LIMITS.perProductionCalls; i++) expect((await t.call(cand(i + 1))).ok).toBe(true);
    const r = await t.call(cand(999));
    expect(!r.ok && r.error.code).toBe("budget_calls");
    expect(t.used).toHaveLength(VERIFY_LIMITS.perProductionCalls);
  });
});
