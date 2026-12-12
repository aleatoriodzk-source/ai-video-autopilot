import { beforeEach, describe, expect, it, vi } from "vitest";
import { runScript } from "@/server/tasks.server";
import { checkStructure, estimateSpeech } from "@/lib/screenwriter";
import { retrievePrinciples, type Principle } from "@/lib/knowledge";

// Integração isolada: executa runScript real, mas nenhuma IA ou tabela real.
// A captura do prompt prova transmissão, nunca obediência criativa do modelo.
const mocks = vi.hoisted(() => ({ ai: vi.fn(), keys: vi.fn() }));
vi.mock("@/server/ai.server", () => ({ aiJson: mocks.ai }));
vi.mock("@/integrations/supabase/client.server", () => ({
  supabaseAdmin: { from: () => ({ select: () => ({ eq: mocks.keys }) }) },
}));

const STOP = new Error("interrupção intencional da captura isolada");
const dna = {
  niche: "história", audience: "adultos", promise: "explicar um acontecimento",
  hook: { type: "pergunta", first_line_pattern: "Por que [TEMA]?", templates: ["Por que [TEMA]?"], seconds: 4 },
  structure: [{ part: "hook", percent: 10, purpose: "pergunta" }, { part: "build", percent: 60, purpose: "causa" }, { part: "payoff", percent: 30, purpose: "consequência" }],
  narration: { person: "terceira pessoa", tone: "calmo e documental", vocabulary: "preciso e acessível", sentence_length: "frases longas", words_per_second: 1.8, rhetorical_devices: ["contraste"] },
  retention: ["curiosidade gradual"], open_loops: ["resposta no desfecho"], cta: "sem CTA",
  replication: { media_rule: "video_only", scene_seconds: 2, script_skeleton: ["pergunta", "causa", "consequência"], hook_anatomy: "pergunta calma, sem impacto" },
};
type CaptureOptions = {
  report?: unknown; profile?: unknown; settings?: Record<string, unknown>;
  referenceId?: string | null; repair?: boolean; aspect?: string;
};

async function capture(options: CaptureOptions = {}) {
  const queries: { table: string; filters: [string, unknown][] }[] = [];
  const report = "report" in options ? options.report : { format_dna: dna, measured: { avg_duration_s: 120, words_per_second: 1.8 } };
  const referenceId = "referenceId" in options ? options.referenceId : "ref-A";
  const production = { id: "production-A", topic: "A independência do Brasil", aspect: options.aspect ?? "16:9", reference_id: referenceId,
    settings: options.settings ?? {}, style_profiles: { profile: options.profile ?? { tone: "calmo", cta_style: "sem CTA" } } };
  const db = { from(table: string) {
    const query = { table, filters: [] as [string, unknown][] }; queries.push(query);
    const result = { data: table === "productions" ? production : table === "analyses" ? { report } : table === "reference_sources" ? { platform: "youtube", urls: [] } : table === "user_settings" ? null : [] };
    const chain = {
      select: () => chain, eq: (key: string, value: unknown) => { query.filters.push([key, value]); return chain; },
      gte: () => chain, order: () => chain, limit: () => chain,
      single: async () => result, maybeSingle: async () => result,
      insert: async () => ({ data: null }),
      delete: () => { throw STOP; },
      then: (resolve: (value: typeof result) => unknown) => Promise.resolve(result).then(resolve),
    };
    return chain;
  } };
  if (options.repair) mocks.ai.mockResolvedValueOnce({ data: { title: "novo", hook: "Pergunta nova", scenes: [{ narration: "Conteúdo novo e muito curto", pause_after_ms: 0 }], cta: "", references: [] }, usage: { total_tokens: 1 }, provider: "mock" });
  await expect(runScript(db as unknown as Parameters<typeof runScript>[0], "owner-A", "production-A", null)).rejects.toBe(STOP);
  const first = mocks.ai.mock.calls[0]?.[0] as { user: string; system: string } | undefined;
  if (!first) throw new Error("runScript não chegou à geração");
  return { first, queries, second: mocks.ai.mock.calls[1]?.[0] as { user: string; system: string } | undefined };
}

beforeEach(() => {
  mocks.ai.mockReset().mockRejectedValue(STOP);
  mocks.keys.mockReset().mockResolvedValue({ data: [] });
});

describe("DNA: transmissão real até o pedido de geração", () => {
  it.each([
    ["tom", "calmo e documental"], ["vocabulário", "preciso e acessível"],
    ["pessoa verbal", "terceira pessoa"], ["frases", "frases longas"],
    ["hook", "Por que [TEMA]?"], ["progressão", "consequência"],
    ["retenção", "curiosidade gradual"], ["payoff", "resposta no desfecho"], ["CTA", "sem CTA"],
  ])("transmite %s do relatório ao prompt", async (_field, value) => {
    expect((await capture()).first.user).toContain(value);
  });
  it("transmite esqueleto e anatomia explicitamente", async () => {
    const { first } = await capture();
    expect(first.user).toContain("pergunta → causa → consequência");
    expect(first.user).toContain("pergunta calma, sem impacto");
  });
  it("usa duração e cadência medidas no orçamento de palavras", async () => {
    const { first } = await capture();
    expect(first.user).toContain("~120s"); expect(first.user).toContain("216 palavras");
  });
  it("duração explícita vence duração da referência", async () => {
    const { first } = await capture({ settings: { target_seconds: 180 } });
    expect(first.user).toContain("~180s"); expect(first.user).toContain("324 palavras");
  });
  it("video_only é transmitido como restrição de mídia", async () => {
    expect((await capture()).first.user).toContain("SOMENTE VÍDEOS em movimento");
  });
  it("transmite narrativa V2 com a evidência, sem provar sua aplicação", async () => {
    const profile = { structured: { version: 2, narrative: { tone: { value: "contemplativo", confidence: "low", basis: "inferred", evidence: [] } } } };
    const { first } = await capture({ profile });
    expect(first.user).toContain('"value":"contemplativo"');
    expect(first.user).toContain('"confidence":"low"');
  });
  it("pede conteúdo novo e proíbe cópia de falas", async () => {
    const { first } = await capture();
    expect(first.user).toContain("conteúdo 100% novo, sem copiar falas");
    expect(first.user).toContain("nunca copie frases");
  });
  it("consulta somente análises concluídas da referência atual", async () => {
    const { queries } = await capture();
    expect(queries.find((q) => q.table === "analyses")?.filters).toEqual([["reference_id", "ref-A"], ["status", "done"]]);
  });
  it("não consulta análise quando não há referência", async () => {
    const { first, queries } = await capture({ referenceId: null });
    expect(queries.some((q) => q.table === "analyses")).toBe(false);
    expect(first.user).not.toContain("DNA DO FORMATO DE REFERÊNCIA");
  });
  it.each([null, {}, { format_dna: null }])("DNA ausente não impede captura: %j", async (report) => {
    const { first } = await capture({ report });
    expect(first.user).not.toContain("DNA DO FORMATO DE REFERÊNCIA");
    expect(first.user).not.toContain("calmo e documental");
  });
  it("DNA parcial não recebe vocabulário inventado na serialização", async () => {
    const { first } = await capture({ report: { format_dna: { cta: "pergunta final" } } });
    expect(first.user).toContain('"cta":"pergunta final"');
    expect(first.user).not.toContain('"vocabulary"');
  });
});

describe("regressões de fidelidade: cinco falhas corrigidas e limites explícitos", () => {
  it("DNA calmo não deveria receber uma personalidade genérica visceral obrigatória", async () => {
    expect((await capture()).first.system).not.toContain("narrativo, visceral, rápido");
  });
  it("DNA de gancho calmo não deveria receber impacto sonoro obrigatório", async () => {
    expect((await capture()).first.user).not.toContain("Efeito sonoro da cena 1: um único impacto grave seco");
  });
  it("campos de DNA extensos não deveriam perder o CTA no prompt inteiro", async () => {
    const { first } = await capture({ report: { format_dna: { narration: { vocabulary: "x".repeat(13000) }, cta: "CTA_UNICO_DA_REFERENCIA" } } });
    expect(first.user).toContain("CTA_UNICO_DA_REFERENCIA");
  });
  it("ampliação deveria receber novamente o DNA, não somente o roteiro anterior", async () => {
    const { second } = await capture({ repair: true });
    expect(second).toBeDefined(); expect(second?.user).toContain("calmo e documental");
  });
  it("cadência declarada no DNA deveria valer quando não há medida agregada", async () => {
    const { first } = await capture({ report: { format_dna: dna }, settings: { target_seconds: 120 } });
    expect(first.user).toContain("216 palavras");
  });
});

describe("cadência, contexto compartilhado e conflitos", () => {
  it.each([null, -1, 0, Infinity, NaN, "rápido"])("ignora cadência agregada inválida: %s", async (rate) => {
    const { first } = await capture({ report: { format_dna: dna, measured: { words_per_second: rate } }, settings: { target_seconds: 120 } });
    expect(first.user).toContain("216 palavras");
  });
  it("cadência explícita vence medida agregada e DNA sem mudar duração", async () => {
    const { first } = await capture({ settings: { words_per_second: 3, target_seconds: 120 } });
    expect(first.user).toContain("360 palavras"); expect(first.user).toContain("~120s");
  });
  it("medida agregada confiável vence cadência do DNA", async () => {
    const { first } = await capture({ report: { format_dna: dna, measured: { words_per_second: 2, confidence: "high" } }, settings: { target_seconds: 120 } });
    expect(first.user).toContain("240 palavras");
  });
  it("medida de baixa confiança cede ao DNA", async () => {
    const { first } = await capture({ report: { format_dna: dna, measured: { words_per_second: 3, confidence: "low" } }, settings: { target_seconds: 120 } });
    expect(first.user).toContain("216 palavras");
  });
  it("fallback finito é explicitamente documentado quando não há cadência válida", async () => {
    const { first } = await capture({ report: { format_dna: { narration: { words_per_second: -1 } } }, settings: { words_per_second: Infinity, target_seconds: 120 } });
    expect(first.user).toContain("300 palavras"); expect(first.user).toContain("Fallback sem cadência válida: 2.5");
  });
  it("Short respeita duração solicitada sem teto artificial de palavras", async () => {
    const { first } = await capture({ aspect: "9:16", settings: { target_seconds: 120, words_per_second: 3 } });
    expect(first.user).toContain("360 palavras"); expect(first.user).toContain("~120s");
    expect(first.user).not.toContain("entre 200 e 230");
  });
  it("revisão preserva contexto integral, restrições, métricas e SFX off", async () => {
    const { first, second } = await capture({ repair: true, settings: { sfx: false, target_seconds: 120 } });
    expect(second?.system).toBe(first.system); expect(second?.user).toContain(first.user);
    expect(second?.user).toContain('"sfx":false'); expect(second?.user).toContain("SFX desligados pelo usuário ficam vazios");
  });
  it("formato TikTok não impõe dopamina, impacto ou loop ao DNA calmo", async () => {
    const { first } = await capture({ settings: { style: "tiktok" } });
    expect(first.user).not.toContain("gancho brutal"); expect(first.user).not.toContain("LOOP INFINITO (obrigatório)");
    expect(first.user).toContain("calmo e documental");
  });
  it("mantém campos essenciais depois de vocabulário extenso", async () => {
    const full = { ...dna, subniche: "memória social", do_list: ["REGRA_POSITIVA"], dont_list: ["REGRA_NEGATIVA"], narration: { ...dna.narration, vocabulary: "x".repeat(13000) } };
    const { first } = await capture({ report: { format_dna: full } });
    for (const value of ["memória social", "REGRA_POSITIVA", "REGRA_NEGATIVA", "resposta no desfecho", "sem CTA", "consequência"]) expect(first.user).toContain(value);
  });
  it("referências diferentes não compartilham contexto entre chamadas", async () => {
    await capture(); mocks.ai.mockClear();
    const { first, queries } = await capture({ referenceId: "ref-B", report: { format_dna: { narration: { tone: "humor seco" } } } });
    expect(first.user).toContain("humor seco"); expect(first.user).not.toContain("calmo e documental");
    expect(queries.find((q) => q.table === "analyses")?.filters).toContainEqual(["reference_id", "ref-B"]);
  });
});

describe("módulo determinístico: cobertura real e limites", () => {
  it.each([[1.5, 20], [3, 10]])("estima 30 palavras à cadência %s", (wps, seconds) => {
    expect(estimateSpeech([{ narration: Array(30).fill("palavra").join(" ") }], wps).total_s).toBe(seconds);
  });
  it("inclui pausas e ignora pausa negativa", () => {
    expect(estimateSpeech([{ narration: "um dois três", pause_after_ms: 500 }, { narration: "quatro cinco seis", pause_after_ms: -100 }], 3)).toEqual({ per_scene_s: [1.5, 1], total_s: 2.5 });
  });
  it("estrutura genérica admite fechamento sem CTA", () => {
    expect(checkStructure(["hook", "curiosity_loop", "build", "tension", "reveal", "payoff"], "short")).toEqual([]);
  });
  it("estrutura genérica rejeita CTA antecipado", () => {
    expect(checkStructure(["hook", "cta", "build", "tension", "reveal", "payoff"], "short")).toContain("CTA fora do final");
  });
  it("beat desconhecido é convertido em build, sem aviso específico de ambiguidade", () => {
    expect(checkStructure(["hook", "desconhecido", "payoff"], "long")).toEqual([]);
  });
  it("regras de conhecimento de outro dono ou canal não são recuperadas", () => {
    const p: Principle = { id: "A", user_id: "owner-A", scope: "channel", reference_id: "ref-A", platform: null, niche: null, format: "any", pillar: "narration", rule: "tom calmo", source: "referência", confidence: "high", version: 1, status: "approved" };
    expect(retrievePrinciples([p, { ...p, id: "B", reference_id: "ref-B" }, { ...p, id: "C", user_id: "owner-C" }], { userId: "owner-A", referenceId: "ref-A", format: "long", niche: null, platform: null }).map((x) => x.id)).toEqual(["A"]);
  });
  // TODO explícito não equivale a teste aprovado ou reconhecimento implementado.
  it.todo("comparar tom, personalidade e vocabulário de uma geração real com referência humana");
  it.todo("comparar progressão, tensão, curiosidade e payoff com estrutura específica do DNA");
  it.todo("detectar cópia literal/paráfrase das transcrições, além da instrução no prompt");
  it.todo("verificar que a IA não transforma inferências de baixa confiança em fatos comprovados");
  it.todo("confirmar duração narrada e qualidade criativa em produção audiovisual real");
});