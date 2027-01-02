import { beforeEach, expect, it, vi } from "vitest";
import { Route } from "@/routes/api/public/agent";

// S2-B: endpoint HTTP real com banco em memória. Nenhuma chamada de rede: fetch é um dublê que não pode ser usado.
const JOB = "00000000-0000-4000-8000-000000000001", PROD = "00000000-0000-4000-8000-000000000002", OTHER = "00000000-0000-4000-8000-000000000003";
const state = vi.hoisted(() => ({ pilot: true, job: true, owner: "owner", production: "00000000-0000-4000-8000-000000000002", keys: vi.fn(), settings: vi.fn(), tables: [] as string[] }));
vi.mock("@tanstack/react-router", () => ({ createFileRoute: () => (options: unknown) => options }));
vi.mock("@/server/tasks.server", () => ({ loadKeys: state.keys, loadSettings: state.settings }));
vi.mock("@/integrations/supabase/client.server", () => ({ supabaseAdmin: {
  from(table: string) {
    state.tables.push(table);
    const result = { data: table === "agents" ? { id: "agent", user_id: "owner", revoked: false }
      : table === "productions" ? { user_id: state.owner }
      : table === "jobs" && state.job ? { id: "00000000-0000-4000-8000-000000000001", user_id: "owner", production_id: state.production, payload: { pilot_mode: state.pilot } }
      : null };
    const chain = { select: () => chain, update: () => chain, eq: () => chain, maybeSingle: async () => result, single: async () => result,
      then: (resolve: (r: typeof result) => unknown) => Promise.resolve(result).then(resolve) };
    return chain;
  },
} }));
const post = (Route as unknown as { server: { handlers: { POST: (arg: { request: Request }) => Promise<Response> } } }).server.handlers.POST;
const net = vi.fn();
const frame = (t: number) => ({ t, zone: "INSIDE", data: "data:image/jpeg;base64," + "A".repeat(64) });
const body = (over: Record<string, unknown> = {}) => ({
  action: "verify_scene_media", job_id: JOB, production_id: PROD, scene_idx: 0, candidate_id: "a".repeat(64), phase: "main",
  window_s: [0, 4], duration_s: 4, prompt_version: "s2b-v1", model: "gemini-3.5-flash-lite",
  request: { subject: "NASA", action: "duas raquetes", context: "" }, dna: {}, frames: [frame(1), frame(2)], ...over,
});
const call = (payload: unknown, token = "test-only-credential".repeat(3)) => post({ request: new Request("http://localhost/api/public/agent", {
  method: "POST", headers: { authorization: `Bearer ${token}`, "content-type": "application/json" }, body: JSON.stringify(payload) }) });

beforeEach(() => {
  Object.assign(state, { pilot: true, job: true, owner: "owner", production: PROD, tables: [] });
  state.keys.mockReset().mockResolvedValue({ gemini: "test-only-key-0000000000" });
  state.settings.mockReset().mockResolvedValue({ ai: { verify_media: false } });
  net.mockReset();
  vi.stubGlobal("fetch", net);
  delete process.env["VERIFY_MEDIA_ALLOWED_PRODUCTIONS"];
});

it.each([true, false])("bloqueia com a verificação desligada pelo dono, pilot_mode=%s no job guardado", async (pilot) => {
  state.pilot = pilot;
  const res = await call(body());
  expect(res.status).toBeGreaterThanOrEqual(400);
  expect(await res.json()).toEqual({ ok: false, error: expect.objectContaining({ code: "not_authorized", class: "blocked" }) });
  expect(net).not.toHaveBeenCalled();
  expect(state.tables).not.toContain("usage_records");
});

it("nada enviado pelo agente libera a chamada", async () => {
  for (const extra of [{ pilot_mode: false }, { authorized: true }, { allow: PROD }]) {
    const res = await call(body(extra));
    expect(res.status).toBeGreaterThanOrEqual(400);
    expect((await res.json()).ok).toBe(false);
  }
  expect(net).not.toHaveBeenCalled();
});

it("lista do servidor com outra produção ou curinga continua bloqueando", async () => {
  for (const list of [OTHER, "*", "all", ""]) {
    process.env["VERIFY_MEDIA_ALLOWED_PRODUCTIONS"] = list;
    expect((await (await call(body())).json()).error.code).toBe("not_authorized");
  }
  expect(net).not.toHaveBeenCalled();
});

it("recusa token ausente, job de outro usuário, job de outra produção e produção de outro dono", async () => {
  process.env["VERIFY_MEDIA_ALLOWED_PRODUCTIONS"] = PROD;
  expect((await call(body(), "curto")).status).toBe(401);
  state.job = false;
  expect((await call(body())).status).toBeGreaterThanOrEqual(400);
  state.job = true; state.production = OTHER;
  expect((await (await call(body())).json()).error.code).toBe("forbidden");
  state.production = PROD; state.owner = "intruso";
  expect((await (await call(body())).json()).error.code).toBe("forbidden");
  expect(net).not.toHaveBeenCalled();
  expect(state.tables).not.toContain("usage_records");
});

it("fluxo real: configuração do dono ligada passa a autorização fora de piloto e continua bloqueada em piloto", async () => {
  state.settings.mockResolvedValue({ ai: { verify_media: true } });
  state.pilot = true;
  expect((await (await call(body())).json()).error.code).toBe("not_authorized");
  expect(state.tables).not.toContain("usage_records");
  state.pilot = false;
  const r = await (await call(body())).json();
  expect(r.error?.code).toBe("ledger_unavailable"); // autorizado: chegou ao livro de consumo (em memória, sem reserva)
  expect(state.tables).toContain("usage_records");
  expect(net).not.toHaveBeenCalled(); // o banco em memória não grava reserva, então nenhuma chamada sai
});
