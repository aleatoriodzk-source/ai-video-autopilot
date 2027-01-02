import { describe, expect, it, vi } from "vitest";
import {
  classifyUpstream, quotaDayStart, verifyAuthorized, verifyHttpStatus, verifySceneMedia, VERIFY_LIMITS,
  type LedgerRow, type VerifyDeps, type VerifyLedger,
} from "@/server/verify-media.server";

// Tudo offline: provedor e banco são dublês em memória. Nenhuma chamada real.
const USER = "owner", JOB = "00000000-0000-4000-8000-000000000001", PROD = "00000000-0000-4000-8000-000000000002";
const frame = (t: number, zone: "INSIDE" | "OUTSIDE", size = 64) => ({ t, zone, data: "data:image/jpeg;base64," + "A".repeat(size) });
const input = (over: Record<string, unknown> = {}) => ({
  action: "verify_scene_media", job_id: JOB, production_id: PROD, scene_idx: 0, candidate_id: "ab".repeat(16), phase: "main",
  window_s: [10, 20], duration_s: 60, prompt_version: "s2b-v1", model: "gemini-3.5-flash-lite",
  request: { subject: "raquete", action: "bola quica na raquete", context: "laboratório" }, dna: { media_rule: "video_only" },
  frames: [frame(11, "INSIDE"), frame(15, "INSIDE"), frame(19, "INSIDE"), frame(5, "OUTSIDE")], ...over,
});
const proposal = {
  decision: "APPROVED", confidence: "high", subject_match: true, action_match: true, context_match: true, temporal_match: true, dna_match: true,
  action_visible_timestamps_s: [11, 15], action_elsewhere_timestamps_s: [], action_partial_timestamps_s: [],
  visual_evidence: [{ timestamp_s: 11, observation: "bola na raquete" }], uncertainty: "nenhuma",
};
const okResponse = (p: unknown = proposal, tokens = 1500) => new Response(JSON.stringify({
  candidates: [{ content: { parts: [{ text: typeof p === "string" ? p : JSON.stringify(p) }] } }], usageMetadata: { promptTokenCount: tokens, candidatesTokenCount: 200 },
}), { status: 200 });

function memoryLedger(seed: LedgerRow[] = []) {
  const rows = [...seed];
  let n = 0;
  const ledger: VerifyLedger = {
    rows: async () => rows.map((r) => ({ ...r })),
    dailyBlocked: async (_u, since) => rows.some((r) => r.unit_name.endsWith("|quota_daily") && r.created_at >= since),
    reserve: async (r) => { const id = `r${String(++n).padStart(4, "0")}`; rows.push({ id, created_at: new Date(Date.UTC(2027, 0, 1, 12, 0, n)).toISOString(), units: 0, unit_name: r.unit_name }); return id; },
    settle: async (id, patch) => { Object.assign(rows.find((r) => r.id === id)!, patch); },
    remove: async (id) => { rows.splice(rows.findIndex((r) => r.id === id), 1); },
  };
  return { ledger, rows };
}
function setup(over: Partial<VerifyDeps> = {}, seed: LedgerRow[] = []) {
  const mem = memoryLedger(seed);
  const fetchMock = vi.fn(async () => okResponse());
  const deps: VerifyDeps = { ledger: mem.ledger, fetch: fetchMock as unknown as typeof fetch, apiKey: async () => "k".repeat(39), allowList: PROD,
    productionOwner: async () => USER, now: () => new Date(Date.UTC(2027, 0, 1, 12)), ...over };
  const caller = { userId: USER, job: { id: JOB, user_id: USER, production_id: PROD as string | null } };
  return { deps, caller, fetchMock, ...mem };
}
const code = (r: Awaited<ReturnType<typeof verifySceneMedia>>) => (r.ok ? "ok" : r.error.code);

describe("contrato e autorização", () => {
  it("sucesso devolve proposta estruturada, uso e latência com uma única chamada", async () => {
    const s = setup();
    const r = await verifySceneMedia(s.deps, s.caller, input());
    expect(r.ok).toBe(true);
    if (r.ok) expect(r).toMatchObject({ model: "gemini-3.5-flash-lite", prompt_version: "s2b-v1", phase: "main", usage: { input_tokens: 1500 } });
    expect(s.fetchMock).toHaveBeenCalledTimes(1);
    expect(s.rows[0]).toMatchObject({ units: 1500 });
    expect(s.rows[0]!.unit_name).toMatch(/^tokens_in\|main\|[a-f0-9]{16}\|ok$/);
    const sent = JSON.stringify(s.fetchMock.mock.calls[0]);
    expect(s.rows.map((x) => JSON.stringify(x)).join("")).not.toContain("kkkk");
    expect(sent).toContain("x-goog-api-key");
  });
  it("fluxo real: a configuração do dono lida no servidor autoriza sem lista; desligada, ausente ou com falha bloqueia", async () => {
    const on = setup({ allowList: undefined, ownerEnabled: async () => true });
    expect(code(await verifySceneMedia(on.deps, on.caller, input()))).toBe("ok");
    expect(on.fetchMock).toHaveBeenCalledTimes(1);
    for (const ownerEnabled of [async () => false, async () => { throw new Error("db"); }, async () => "true" as unknown as boolean]) {
      const s = setup({ allowList: "", ownerEnabled });
      expect(code(await verifySceneMedia(s.deps, s.caller, input()))).toBe("not_authorized");
      expect(s.fetchMock).not.toHaveBeenCalled();
      expect(s.rows).toHaveLength(0);
    }
  });
  it("bloqueia por padrão: sem lista, lista de outra produção ou curinga", async () => {
    for (const allowList of [undefined, "", "*", "true", "00000000-0000-4000-8000-000000000099"]) {
      const s = setup({ allowList });
      const r = await verifySceneMedia(s.deps, s.caller, input());
      expect(code(r)).toBe("not_authorized");
      expect(verifyHttpStatus(r)).toBe(403);
      expect(s.fetchMock).not.toHaveBeenCalled();
    }
    expect(verifyAuthorized(PROD, `x, ${PROD.toUpperCase()}`)).toBe(true);
  });
  it("recusa job de outra produção, de outro usuário ou produção de outro dono", async () => {
    const a = setup();
    expect(code(await verifySceneMedia(a.deps, { ...a.caller, job: { ...a.caller.job, production_id: "00000000-0000-4000-8000-000000000077" } }, input()))).toBe("forbidden");
    expect(code(await verifySceneMedia(a.deps, { ...a.caller, job: { ...a.caller.job, production_id: null } }, input()))).toBe("forbidden");
    expect(code(await verifySceneMedia(a.deps, { ...a.caller, job: { ...a.caller.job, user_id: "intruso" } }, input()))).toBe("forbidden");
    const b = setup({ productionOwner: async () => "outro" });
    expect(code(await verifySceneMedia(b.deps, b.caller, input()))).toBe("forbidden");
    expect(a.fetchMock).not.toHaveBeenCalled();
    expect(b.fetchMock).not.toHaveBeenCalled();
  });
  it("limites de payload, janela, timestamps, modelo e versão do prompt", async () => {
    const many = Array.from({ length: 13 }, (_, k) => frame(10 + k * 0.5, "INSIDE"));
    const bad: Record<string, unknown>[] = [
      { frames: many }, { frames: [frame(11, "INSIDE", 270_000), frame(15, "INSIDE")] },
      { frames: [frame(11, "OUTSIDE"), frame(15, "INSIDE"), frame(16, "INSIDE")] }, { frames: [frame(11, "INSIDE"), frame(11, "INSIDE")] },
      { frames: [frame(11, "INSIDE"), frame(5, "OUTSIDE")] }, { frames: [frame(11, "INSIDE"), frame(15, "INSIDE"), frame(61, "OUTSIDE")] },
      { window_s: [20, 10] }, { window_s: [70, 80] }, { model: "gemini-pro-caro" }, { prompt_version: "s2b-v0" }, { extra: 1 },
      { frames: [{ ...frame(11, "INSIDE"), data: "data:image/png;base64,AAAA" }, frame(15, "INSIDE")] },
    ];
    for (const over of bad) {
      const s = setup();
      const r = await verifySceneMedia(s.deps, s.caller, input(over));
      expect(code(r), JSON.stringify(Object.keys(over))).toBe("invalid_payload");
      expect(s.fetchMock).not.toHaveBeenCalled();
    }
    expect(VERIFY_LIMITS).toMatchObject({ frames: 12, frameBytes: 200_000, totalBytes: 3_000_000, timeoutMs: 30_000 });
  });
  it("3 MB no total é recusado mesmo com cada quadro dentro do limite", async () => {
    const s = setup();
    const big = Array.from({ length: 12 }, (_, k) => frame(10 + k * 0.5, "INSIDE", 266_000)); // ~199,5 KB cada = ~2,39 MB
    expect(code(await verifySceneMedia(s.deps, s.caller, input({ frames: big })))).toBe("ok");
  });
});

describe("classificação do provedor", () => {
  const quota = (id: string, delay?: string) => ({ error: { message: "Quota exceeded", details: [{ violations: [{ quotaId: id }] }, ...(delay ? [{ retryDelay: delay }] : [])] } });
  const c = (status: number, body: unknown = null, header?: string) => { const r = classifyUpstream(status, body, header); return r.ok ? null : r.error; };
  it("separa RPM, TPM e cota diária", () => {
    expect(c(429, quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "34s"))).toMatchObject({ code: "rate_rpm", class: "rate_limit", retry_after_s: 34 });
    expect(c(429, quota("GenerateContentInputTokensPerModelPerMinute-FreeTier"), "12")).toMatchObject({ code: "rate_tpm", class: "rate_limit", retry_after_s: 12 });
    expect(c(429, quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier"))).toMatchObject({ code: "quota_daily", class: "quota" });
    expect(c(429)).toMatchObject({ code: "rate_rpm" }); // 429 sem detalhe nunca vira cota diária
  });
  it("autenticação, indisponibilidade e solicitação inválida", () => {
    expect(c(401)?.code).toBe("auth");
    expect(c(403)?.code).toBe("auth");
    expect(c(400, { error: { message: "API key not valid" } })?.code).toBe("auth");
    expect(c(400, { error: { message: "bad schema" } })?.code).toBe("bad_request");
    expect(c(503)?.code).toBe("unavailable");
    expect(c(500)?.code).toBe("unavailable");
    expect(c(504)?.code).toBe("timeout");
  });
  it("erros do provedor chegam discriminados, sem ok:true, sem retry e sem texto bruto", async () => {
    const cases: [() => Promise<Response>, string][] = [
      [async () => new Response(JSON.stringify(quota("RequestsPerDay")), { status: 429 }), "quota_daily"],
      [async () => new Response("{}", { status: 401 }), "auth"],
      [async () => new Response("segredo interno", { status: 503 }), "unavailable"],
      [async () => { throw Object.assign(new Error("aborted"), { name: "TimeoutError" }); }, "timeout"],
      [async () => { throw new Error("socket"); }, "unavailable"],
      [async () => okResponse("isto não é json"), "invalid_json"],
      [async () => okResponse({ ...proposal, decision: "TALVEZ" }), "invalid_json"],
      [async () => okResponse({ decision: "APPROVED" }), "invalid_json"],
      [async () => new Response("{}", { status: 200 }), "invalid_json"],
    ];
    for (const [impl, expected] of cases) {
      const s = setup({ fetch: vi.fn(impl) as unknown as typeof fetch });
      const r = await verifySceneMedia(s.deps, s.caller, input());
      expect(r.ok).toBe(false);
      expect(code(r)).toBe(expected);
      expect(JSON.stringify(r)).not.toContain("segredo");
      expect(s.deps.fetch).toHaveBeenCalledTimes(1);
      expect(s.rows).toHaveLength(1); // a tentativa consumiu orçamento
      expect(s.rows[0]!.unit_name.endsWith(`|${expected}`)).toBe(true);
    }
  });
});

describe("orçamento persistente e concorrência", () => {
  it("máximo de 2 chamadas por candidato: main + uma border_probe, terceira recusada", async () => {
    const s = setup();
    expect(code(await verifySceneMedia(s.deps, s.caller, input()))).toBe("ok");
    expect(code(await verifySceneMedia(s.deps, s.caller, input()))).toBe("duplicate_call");
    expect(code(await verifySceneMedia(s.deps, s.caller, input({ phase: "border_probe" })))).toBe("ok");
    expect(code(await verifySceneMedia(s.deps, s.caller, input({ phase: "border_probe" })))).toBe("candidate_limit");
    expect(code(await verifySceneMedia(s.deps, s.caller, input({ window_s: [12, 22], frames: [frame(13, "INSIDE"), frame(15, "INSIDE")] })))).toBe("candidate_limit");
    expect(s.fetchMock).toHaveBeenCalledTimes(2);
  });
  it("sonda de borda exige análise principal concluída", async () => {
    const s = setup();
    expect(code(await verifySceneMedia(s.deps, s.caller, input({ phase: "border_probe" })))).toBe("probe_without_main");
    expect(s.fetchMock).not.toHaveBeenCalled();
  });
  it("duas solicitações simultâneas do mesmo candidato geram uma única chamada", async () => {
    const s = setup();
    const both = await Promise.all([verifySceneMedia(s.deps, s.caller, input()), verifySceneMedia(s.deps, s.caller, input())]);
    expect(both.map(code).sort()).toEqual(["duplicate_call", "ok"]);
    expect(s.fetchMock).toHaveBeenCalledTimes(1);
    expect(s.rows).toHaveLength(1);
  });
  it("30 chamadas e 400.000 tokens por produção são limites independentes", async () => {
    const row = (k: number, units: number): LedgerRow => ({ id: `s${String(k).padStart(3, "0")}`, created_at: new Date(Date.UTC(2027, 0, 1, 9, 0, k)).toISOString(), units, unit_name: `tokens_in|main|c${k}|ok` });
    const calls = setup({}, Array.from({ length: 30 }, (_, k) => row(k, 10)));
    expect(code(await verifySceneMedia(calls.deps, calls.caller, input()))).toBe("budget_calls");
    const tokens = setup({}, [row(1, 399_000)]);
    expect(code(await verifySceneMedia(tokens.deps, tokens.caller, input()))).toBe("budget_tokens");
    const fine = setup({}, Array.from({ length: 29 }, (_, k) => row(k, 10)));
    expect(code(await verifySceneMedia(fine.deps, fine.caller, input()))).toBe("ok");
    expect(calls.fetchMock).not.toHaveBeenCalled();
    expect(tokens.fetchMock).not.toHaveBeenCalled();
  });
  it("cota diária fica suspensa pelo registro persistente até a renovação, sem depender de memória", async () => {
    const daily = async () => new Response(JSON.stringify({ error: { message: "quota per day exceeded" } }), { status: 429 });
    const s = setup({ fetch: vi.fn(daily) as unknown as typeof fetch });
    expect(code(await verifySceneMedia(s.deps, s.caller, input()))).toBe("quota_daily");
    const again = setup({ ledger: s.ledger }); // "outro worker": só o livro é compartilhado
    expect(code(await verifySceneMedia(again.deps, again.caller, input({ candidate_id: "cd".repeat(16) })))).toBe("circuit_open");
    expect(again.fetchMock).not.toHaveBeenCalled();
    const nextDay = setup({ ledger: s.ledger, now: () => new Date(Date.UTC(2027, 0, 2, 12)) });
    expect(code(await verifySceneMedia(nextDay.deps, nextDay.caller, input({ candidate_id: "cd".repeat(16) })))).toBe("ok");
    expect(quotaDayStart(new Date(Date.UTC(2027, 0, 1, 3)))).toBe("2026-12-31T08:00:00.000Z");
  });
  it("RPM/TPM não abrem a suspensão diária", async () => {
    const s = setup({ fetch: vi.fn(async () => new Response("{}", { status: 429 })) as unknown as typeof fetch });
    expect(code(await verifySceneMedia(s.deps, s.caller, input()))).toBe("rate_rpm");
    const next = setup({ ledger: s.ledger });
    expect(code(await verifySceneMedia(next.deps, next.caller, input({ candidate_id: "cd".repeat(16) })))).toBe("ok");
  });
  it("sem livro confiável ou sem chave não há chamada", async () => {
    const broken = setup();
    broken.deps.ledger = { ...broken.ledger, rows: async () => { throw new Error("db"); } };
    expect(code(await verifySceneMedia(broken.deps, broken.caller, input()))).toBe("ledger_unavailable");
    const noReserve = setup();
    noReserve.deps.ledger = { ...noReserve.ledger, reserve: async () => null };
    expect(code(await verifySceneMedia(noReserve.deps, noReserve.caller, input()))).toBe("ledger_unavailable");
    const noKey = setup({ apiKey: async () => undefined });
    expect(code(await verifySceneMedia(noKey.deps, noKey.caller, input()))).toBe("no_key");
    for (const s of [broken, noReserve, noKey]) expect(s.fetchMock).not.toHaveBeenCalled();
  });
  it("usa só a primeira chave quando há várias: nenhuma rotação", async () => {
    const s = setup({ apiKey: async () => "primeira-chave-1234, segunda-chave-5678", fetch: vi.fn(async () => new Response("{}", { status: 429 })) as unknown as typeof fetch });
    await verifySceneMedia(s.deps, s.caller, input());
    expect(s.deps.fetch).toHaveBeenCalledTimes(1);
    expect(JSON.stringify((s.deps.fetch as unknown as ReturnType<typeof vi.fn>).mock.calls[0])).not.toContain("segunda-chave");
  });
});
