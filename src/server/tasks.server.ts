import type { SupabaseClient } from "@supabase/supabase-js";
import type { Database } from "@/integrations/supabase/types";
import { aiJson as rawAiJson, type AiKeys, type Usage } from "./ai.server";
import { channelAnalysisSchema, ideasSchema, postKitSchema, scriptSchema, shortAnalysisSchema, type ScriptOut, type StyleProfile } from "./schemas";
import { evaluateBudget } from "@/lib/costs";
import { WORDS_PER_SECOND, countWords, effectiveTargetSeconds, isShortAspect } from "@/lib/duration";
import { mergeSettings, type AppSettings } from "@/lib/settings";
import { pickStructured, profileToSave } from "@/lib/style-link";
import { refineScriptOnce } from "./script-refinement.server";
import { nicheOf, principlesPrompt, retrievePrinciples, type Principle } from "@/lib/knowledge";
import { checkStructure, estimateSpeech } from "@/lib/screenwriter";
import { buildPlan, ProductionPlan as PlanSchema, type SceneDirective } from "@/lib/production-plan";

type DB = SupabaseClient<Database>;

const LABEL: Record<string, string> = { gemini: "Gemini (chave própria)", openai: "ChatGPT (chave própria)", anthropic: "Claude (chave própria)", lovable: "Créditos da plataforma" };

/** User's own API keys (server-only table, read with admin access after the caller is identified). */
export async function loadKeys(userId: string): Promise<AiKeys> {
  const { supabaseAdmin } = await import("@/integrations/supabase/client.server");
  const { data } = await supabaseAdmin.from("user_api_keys").select("provider,api_key").eq("user_id", userId);
  return Object.fromEntries((data ?? []).map((r) => [r.provider, r.api_key])) as AiKeys;
}

const lastProvider: Record<string, string> = {};
function makeAi(userId: string, s: AppSettings, override?: unknown) {
  const provider = typeof override === "string" && override ? override : s.ai.text_provider;
  return async <T,>(opts: Parameters<typeof rawAiJson>[0]) => {
    const r = await rawAiJson<T>({ ...opts, keys: await loadKeys(userId), provider });
    lastProvider[userId] = r.provider;
    return r;
  };
}

export async function loadSettings(db: DB, userId: string): Promise<AppSettings> {
  const { data } = await db.from("user_settings").select("data").eq("user_id", userId).maybeSingle();
  return mergeSettings(data?.data);
}

export async function guardBudget(db: DB, userId: string, jobId: string | null, nextCost: number | null) {
  const s = await loadSettings(db, userId);
  const monthStart = new Date();
  monthStart.setUTCDate(1);
  monthStart.setUTCHours(0, 0, 0, 0);
  const { data: month } = await db.from("usage_records").select("cost_usd").eq("user_id", userId).gte("created_at", monthStart.toISOString());
  const spentMonth = (month ?? []).reduce((a, r) => a + Number(r.cost_usd ?? 0), 0);
  let spentTask = 0;
  if (jobId) {
    const { data: t } = await db.from("usage_records").select("cost_usd").eq("job_id", jobId);
    spentTask = (t ?? []).reduce((a, r) => a + Number(r.cost_usd ?? 0), 0);
  }
  const d = evaluateBudget({ limits: s.limits, spentTask, spentMonth, nextCost });
  if (!d.allowed) throw new Error(`ORÇAMENTO: ${d.reason}`);
  return s;
}

export async function recordTextUsage(db: DB, userId: string, s: AppSettings, usage: Usage, operation: string, jobId: string | null, productionId: string | null) {
  const p = s.prices.ai_text_per_mtok;
  await db.from("usage_records").insert({
    user_id: userId,
    job_id: jobId,
    production_id: productionId,
    provider: LABEL[lastProvider[userId] ?? "lovable"] ?? "IA",
    operation,
    units: usage.total_tokens,
    unit_name: "tokens",
    cost_usd: p == null ? null : (usage.total_tokens / 1_000_000) * p,
  });
}

const ETHICS =
  "Você é um analista e roteirista de vídeos para criadores brasileiros. Escreva sempre em português do Brasil. " +
  "NUNCA invente métricas, visualizações, datas ou fatos. Use apenas os dados fornecidos. Em cada achado, marque basis='dados' se veio dos dados, 'estimativa' se for inferência, 'indisponivel' se não há informação. " +
  "Ao criar perfis de estilo, descreva características gerais reutilizáveis — nunca copie roteiros, marcas d'água, logotipos ou materiais protegidos.";

export async function runAnalysis(db: DB, userId: string, args: { analysisId: string; jobId: string | null; collected: unknown; frames?: string[] }) {
  const { data: an } = await db.from("analyses").select("*, reference_sources(*)").eq("id", args.analysisId).single();
  if (!an) throw new Error("Análise não encontrada");
  const s = await guardBudget(db, userId, args.jobId, null);
  const ai = makeAi(userId, s);
  const isShort = an.kind === "short";
  const { data, usage } = await ai<Record<string, unknown> & { style_profile: StyleProfile }>({
    system: ETHICS,
    user:
      (isShort
        ? "Analise a estrutura visual e temporal deste vídeo curto. Use as cenas detectadas automaticamente (tempos de corte do FFmpeg), a transcrição com tempos e os quadros-chave anexados (na ordem dos tempos indicados)."
        : "Analise este canal/perfil a partir dos metadados públicos, transcrições e estatísticas de cortes coletadas pelo agente local. Foram baixados os vídeos mais recentes do canal, com a transcrição completa de cada um. Descubra o nicho REAL pelo que é falado nas transcrições e títulos, nunca pelo nome do canal. Preencha video_comparison com cada vídeo analisado, common_patterns com o que se repete em todos e winning_formula com o que os mais vistos fazem diferente dos menos vistos. Só classifique desempenho se houver visualizações; senão use sem_dados.") +
      "\n\nAlém disso, preencha format_dna como um especialista em formatos virais: descubra nicho e subnicho, público, a promessa do vídeo, o tipo exato de gancho e o molde da primeira frase (com 3 modelos reaproveitáveis com [TEMA]), a estrutura em partes com % do tempo, como a narração é escrita (pessoa, tom, palavras por segundo, tamanho das frases, recursos como perguntas, contrastes, números), técnicas de retenção e loops abertos, edição (cortes por minuto, zoom, transições, proporção de imagens de apoio), legendas, áudio, que tipo de imagem usar e em qual fonte (YouTube para cenas de filmes/clipes, web, Wikimedia, NASA, Pexels, Pixabay, Internet Archive), CTA, padrão de título, o que fazer e o que evitar, e 5 ideias de vídeos novos no mesmo formato. Descreva o FORMATO, nunca copie falas ou conteúdo protegido. Se algo não pode ser medido, diga que é estimativa." +
      "\n\nANÁLISE FORENSE: os dados trazem, por vídeo, 'transcript' (falas com tempo), 'audio' (pausas medidas na voz, sound_hits = impactos/efeitos sonoros) e 'edit' (cortes por minuto em cada terço, cortes e texto dos 3 primeiros segundos, palavras por segundo, impactos que coincidem com cortes). Use esses NÚMEROS reais. Preencha format_dna.replication para que o vídeo novo seja uma cópia exata do FORMATO: media_rule ('video_only' se os quadros mostram clipes/cenas de filme/gameplay em movimento — nichos de filmes, heróis, anime, futebol, games quase sempre são video_only); scene_seconds = média medida entre cortes; hook_anatomy (o que acontece em cada segundo dos 3 primeiros: fala, corte, impacto); voice_pace (palavras/segundo medidas e energia); voice_rate_percent (velocidade para a voz sintética: 0 normal, 10 a 25 se fala rápida, -10 se lenta); pause_style (pausas medidas: quantas, média, onde ficam); sfx_placement (onde caem os impactos: gancho, viradas, cada corte); caption_color pelo destaque visto nos quadros (verde=neon, amarelo=hormozi, vermelho=red, branco=clean); script_skeleton = a sequência de funções de cada frase da transcrição (ex.: 'pergunta chocante', 'fato 1 com número', 'virada', 'CTA'), sem copiar as palavras." +
      (isShort ? "" : "\n\nCLONAGEM DO CANAL: use o vídeo mais recente (ou o mais visto) como molde. frame_mix deve ter UMA proporção por tomada desse vídeo, em ordem (mínimo 8 itens), refletindo a alternância real vista nos quadros — não repita a mesma proporção em tudo se os quadros mostram faixas horizontais com fundo desfocado ou imagens quadradas. sfx_map e transitions_map com os tempos medidos desse vídeo.") +
      ("\n\nCLONAGEM: " + (isShort ? "preencha scenes com UMA entrada por tomada usando os tempos de corte medidos (motion e transition de cada uma). " : "") + "caption_clone = a legenda vista nos quadros: cor do texto, cor da palavra destacada e do contorno em hex (#RRGGBB), distância do rodapé em % da altura, palavras por bloco, se é caixa alta, peso da fonte, animação e qual tipo de palavra recebe destaque. sfx_map = cada impacto sonoro medido (audio.sound_hits_s) com o tipo provável e se cai num corte. transitions_map = cada corte medido com o tipo de transição (flash se edit.motion.flash_cuts indica, zoom/whip se há movimento brusco, senão cut). frame_mix = para cada tomada, em ordem, a proporção da imagem PRINCIPAL dentro da tela 9:16 vista nos quadros: '9:16' se ocupa a tela toda, '16:9' se é uma faixa horizontal com fundo desfocado, '1:1' se é quadrada, '3:4' se é um retrato quase cheio. color_grade = o filtro de cor visto nos quadros (dark_cinematic se escuro com vinheta, high_contrast, warm, cold, vintage, vivid ou none). music_mood = o clima da música de fundo (suspense, epico, calmo, alegre, triste ou none se não há música).") +
        "\n\nDADOS COLETADOS (JSON):\n" +
      JSON.stringify(args.collected).slice(0, 120_000),
    schemaName: isShort ? "short_analysis" : "channel_analysis",
    schema: isShort ? shortAnalysisSchema : channelAnalysisSchema,
    images: (args.frames ?? []).slice(0, 10),
  });
  await recordTextUsage(db, userId, s, usage, isShort ? "análise de vídeo curto" : "análise de canal", args.jobId, null);
  const measured = measureReference(args.collected);
  if (measured) (data as Record<string, unknown>)["measured"] = measured;
  await db.from("analyses").update({ status: "done", report: data as never, error: null }).eq("id", an.id);
  const ref = an.reference_sources as { title: string | null; urls: string[] } | null;
  // GAP 1: perfil forense v2 medido pelo agente vai junto do legado (withStructured), sem perder campos antigos.
  const structured = pickStructured(args.collected, { referenceId: an.reference_id, analysisId: an.id });
  const { data: style } = await db
    .from("style_profiles")
    .insert({
      user_id: userId,
      analysis_id: an.id,
      name: `Estilo — ${ref?.title ?? ref?.urls?.[0] ?? "referência"}`,
      profile: profileToSave(data.style_profile, structured) as never,
      edit_template: (isShort ? { scenes: (data as unknown as { scenes: unknown }).scenes } : {}) as never,
    })
    .select("id")
    .single();
  return { report: data, styleId: style?.id };
}

/** Real numbers from the downloaded reference videos: average length and words spoken (from transcripts). */
export function measureReference(collected: unknown): { avg_duration_s: number; avg_words: number | null; words_per_second: number | null; videos: number } | null {
  const vs = ((collected as { videos?: { duration_s?: number; transcript?: { text: string }[] }[] } | null)?.videos ?? []).filter((v) => Number(v.duration_s) > 0);
  if (!vs.length) return null;
  // Canal de vídeos longos: vídeos curtos avulsos não puxam a média para baixo.
  const longs = vs.filter((v) => Number(v.duration_s) >= 480);
  const base = longs.length ? longs : vs;
  const avgDur = base.reduce((a, v) => a + Number(v.duration_s), 0) / base.length;
  const withText = vs.filter((v) => (v.transcript ?? []).length > 3);
  const words = withText.map((v) => (v.transcript ?? []).reduce((a, t) => a + t.text.split(/\s+/).filter(Boolean).length, 0));
  const avgWords = words.length ? words.reduce((a, b) => a + b, 0) / words.length : null;
  const wps = words.length ? words.reduce((a, b) => a + b, 0) / withText.reduce((a, v) => a + Number(v.duration_s), 0) : null;
  return { avg_duration_s: Math.round(avgDur), avg_words: avgWords ? Math.round(avgWords) : null, words_per_second: wps ? Math.round(wps * 100) / 100 : null, videos: vs.length };
}

function dnaOf(report: unknown): unknown {
  return report && typeof report === "object" ? (report as Record<string, unknown>)["format_dna"] ?? null : null;
}

async function productionContext(db: DB, productionId: string) {
  const { data: p } = await db.from("productions").select("*, style_profiles(*), reference_sources(*)").eq("id", productionId).single();
  if (!p) throw new Error("Produção não encontrada");
  let report: unknown = null;
  if (p.reference_id) {
    const { data: a } = await db.from("analyses").select("report").eq("reference_id", p.reference_id).eq("status", "done").order("created_at", { ascending: false }).limit(1).maybeSingle();
    report = a?.report ?? null;
  }
  return { p, report };
}

export async function runIdeas(db: DB, userId: string, productionId: string, jobId: string | null) {
  const { p, report } = await productionContext(db, productionId);
  const s = await guardBudget(db, userId, jobId, null);
  const ai = makeAi(userId, s, (p.settings as Record<string, unknown> | null)?.["ai_provider"]);
  const { data, usage } = await ai<{ ideas: unknown[] }>({
    system: ETHICS,
    user:
      `Sugira 6 temas originais de vídeo ${(p.aspect === "9:16" || p.aspect === "3:4") ? "curto vertical" : "para YouTube"} alinhados ao nicho.` +
      `\nTema/instrução do usuário: ${p.topic ?? "(livre)"}` +
      `\nRelatório do canal de referência: ${JSON.stringify(report ?? "não disponível").slice(0, 20000)}` +
      `\nPerfil de estilo: ${JSON.stringify(p.style_profiles?.profile ?? "não definido")}` +
      "\nMarque factual=true se o tema depende de fatos verificáveis.",
    schemaName: "ideas",
    schema: ideasSchema,
  });
  await recordTextUsage(db, userId, s, usage, "ideias", jobId, productionId);
  await db.from("productions").update({ ideas: data.ideas as never }).eq("id", productionId);
  return data.ideas;
}

/** Ideias de vídeo novas a partir do DNA de um canal já analisado (sem produção ainda). */
export async function runChannelIdeas(db: DB, userId: string, referenceId: string, wish: string, avoid: string[] = []) {
  const { data: r } = await db.from("reference_sources").select("id,title,urls,platform").eq("id", referenceId).eq("user_id", userId).maybeSingle();
  if (!r) throw new Error("Referência não encontrada");
  const { data: a } = await db.from("analyses").select("report").eq("reference_id", r.id).eq("status", "done").order("created_at", { ascending: false }).limit(1).maybeSingle();
  if (!a?.report) throw new Error("Analise o canal primeiro (botão Analisar) para a IA aprender o formato.");
  const { data: made } = await db.from("productions").select("title").eq("user_id", userId).order("created_at", { ascending: false }).limit(60);
  const banned = [...new Set([...avoid, ...(made ?? []).map((x) => x.title as string)].filter(Boolean))].slice(-120);
  const focos = ["personagens/pessoas pouco lembradas", "bastidores e polêmicas", "comparações e rankings", "mistérios e curiosidades", "antes e depois", "fatos recentes", "recordes e números", "histórias de superação ou queda"];
  const foco = focos[Math.floor(Math.random() * focos.length)];
  const s = await guardBudget(db, userId, null, null);
  const ai = makeAi(userId, s);
  const { data, usage } = await ai<{ ideas: { title: string; hook: string; angle: string; why_fits: string; factual: boolean }[] }>({
    system: ETHICS,
    user:
      "Você estudou o canal abaixo. Sugira 8 temas NOVOS e originais que esse criador faria e que têm potencial de viralizar no mesmo formato. " +
      "Não repita temas de vídeos que ele já fez. Em 'hook' escreva a primeira frase do vídeo no molde de gancho do canal; em 'why_fits' explique em 1 frase por que funciona nesse formato. Marque factual=true se depende de fatos verificáveis." +
      `\nFoco desta rodada (varie os ângulos): ${foco}. Pedido nº ${Date.now() % 100000}.` +
      (banned.length ? `\nPROIBIDO repetir ou parafrasear qualquer um destes temas (já mostrados ou já produzidos): ${banned.map((t) => `"${t}"`).join("; ")}` : "") +
      (wish ? `\nPreferência do usuário: ${wish}` : "") +
      `\nCanal: ${r.title ?? r.urls[0]} (${r.platform})` +
      `\nRelatório/DNA do canal: ${JSON.stringify(a.report).slice(0, 30000)}`,
    schemaName: "ideas",
    schema: ideasSchema,
  });
  await recordTextUsage(db, userId, s, usage, "ideias do canal", null, null);
  return data.ideas;
}

/** Kit de postagem: títulos, descrição, hashtags e texto da capa a partir do roteiro pronto. */
export async function runPostKit(db: DB, userId: string, productionId: string) {
  const { p, report } = await productionContext(db, productionId);
  const script = p.script as { title?: string; hook?: string; scenes?: { narration: string }[] } | null;
  if (!script?.scenes?.length) throw new Error("Gere o roteiro antes do kit de postagem");
  const s = await guardBudget(db, userId, null, null);
  const ai = makeAi(userId, s, (p.settings as Record<string, unknown> | null)?.["ai_provider"]);
  const short = (p.aspect === "9:16" || p.aspect === "3:4");
  const { data, usage } = await ai<{ titles: string[]; description: string; hashtags: string[]; thumbnail_text: string[]; pinned_comment: string }>({
    system: ETHICS,
    user:
      `Crie o kit de postagem deste vídeo ${short ? "curto (TikTok/Shorts/Reels)" : "do YouTube"}. ` +
      `titles: 5 títulos com curiosidade, sem clickbait mentiroso (${short ? "até 60" : "até 70"} caracteres), no padrão de título do canal de referência se houver. ` +
      `description: ${short ? "2 a 3 linhas" : "1 parágrafo forte + 3 tópicos do que o vídeo mostra + chamada para inscrever"}. ` +
      "hashtags: 8 a 12, com #, misturando amplas e do nicho. thumbnail_text: 3 opções de texto curto (2 a 4 palavras) para a capa. pinned_comment: um comentário fixado que puxe conversa." +
      `\nRoteiro: ${JSON.stringify({ title: script.title, hook: script.hook, narration: script.scenes.map((x) => x.narration).join(" ") }).slice(0, 15000)}` +
      `\nDNA do canal de referência: ${JSON.stringify((report as Record<string, unknown> | null)?.["format_dna"] ?? "não disponível").slice(0, 8000)}`,
    schemaName: "post_kit",
    schema: postKitSchema,
  });
  await recordTextUsage(db, userId, s, usage, "kit de postagem", null, productionId);
  await db.from("productions").update({ settings: { ...((p.settings ?? {}) as Record<string, unknown>), post_kit: data } as never }).eq("id", productionId);
  return data;
}

/** Never cut creative instructions mid-field; refuse oversized context before calling AI. */
function scriptDnaContext(raw: unknown): string {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return "";
  const source = raw as Record<string, unknown>;
  const priority = ["niche", "subniche", "audience", "promise", "hook", "structure", "narration", "retention", "open_loops", "cta", "do_list", "dont_list", "replication"];
  const ordered = Object.fromEntries([...priority.filter((key) => key in source), ...Object.keys(source).filter((key) => !priority.includes(key))].map((key) => [key, source[key]]));
  const text = JSON.stringify(ordered);
  if (text.length > 60000) throw new Error("DNA excede o orçamento de contexto de 60000 caracteres. Nenhum campo foi descartado; reduza a referência antes de gerar.");
  return `\nDNA DO FORMATO DE REFERÊNCIA (conteúdo 100% novo, sem copiar falas): ${text}`;
}

function validScriptRate(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0 && value < 4.5;
}

export async function runScript(db: DB, userId: string, productionId: string, jobId: string | null, chosenTopic?: string) {
  const { p, report } = await productionContext(db, productionId);
  const s = await guardBudget(db, userId, jobId, null);
  const ai = makeAi(userId, s, (p.settings as Record<string, unknown> | null)?.["ai_provider"]);
  const topic = chosenTopic ?? p.topic ?? "";
  if (!topic.trim()) throw new Error("Defina ou escolha um tema antes de gerar o roteiro");
  const style = p.style_profiles?.profile as StyleProfile | undefined;
  const ps = (p.settings ?? {}) as Record<string, unknown>;
  const meas = (report as { measured?: { avg_duration_s?: number; words_per_second?: number | null; confidence?: string } } | null)?.measured;
  // No length chosen by the user: copy the real average length of the reference videos.
  const target = effectiveTargetSeconds(p.aspect, ps["target_seconds"] ?? meas?.avg_duration_s);
  const dna = (dnaOf(report) ?? {}) as { replication?: { media_rule?: string; scene_seconds?: number; voice_rate_percent?: number; caption_color?: string; script_skeleton?: string[]; hook_anatomy?: string }; narration?: { words_per_second?: number | null } };
  const rep = dna.replication ?? {};
  const measured = Number(rep.scene_seconds) > 0 ? Number(rep.scene_seconds) : null;
  // Reference pacing wins: a 0.9s-per-cut reference means ~1.5-2s narrated micro-scenes (one clip can carry 1-2 cuts).
  const refScene = measured ? Math.min(6, Math.max(1.5, measured * 1.6)) : ps["style"] === "tiktok" ? 2.2 : null;
  // Speed cap: at most 1 narrated scene per 4s (60s => 15 scenes); the agent adds the reference cut rhythm inside each clip (cut_seconds).
  const autoCap = Math.max(4, Math.round(target / 4));
  const sceneCount = ps["scene_count"] ? Math.min(300, Math.max(2, Number(ps["scene_count"]))) : refScene ? Math.min(autoCap, Math.max(4, Math.round(target / refScene))) : Math.min(300, Math.max(4, Math.round(target / 6)));
  const explicitRate = ps["words_per_second"];
  // Legacy aggregate metrics have no confidence field; explicit low/unknown confidence is not reliable.
  const aggregateReliable = meas?.confidence == null || meas.confidence === "high" || meas.confidence === "medium";
  const wps = validScriptRate(explicitRate) ? explicitRate
    : aggregateReliable && validScriptRate(meas?.words_per_second) ? meas.words_per_second
    : validScriptRate(dna.narration?.words_per_second) ? dna.narration.words_per_second : WORDS_PER_SECOND;
  // Keep the requested duration (including the existing 60s short minimum), not an artificial word cap.
  const short = isShortAspect(p.aspect);
  const words = Math.round(target * wps);
  const ready = String(ps["ready_script"] ?? "").trim();
  const dnaText = JSON.stringify(dnaOf(report) ?? "").toLowerCase();
  const videoOnly = ps["media_rule"] === "video_only" || (ps["media_rule"] !== "mixed" && (rep.media_rule === "video_only" || /(somente|apenas|só) (v[ií]deos|clipes)|video_only|sem fotos|cenas de filme|clipes de filme|trailer|gameplay/.test(dnaText)));
  // Canal de fotos (Ken Burns, arquivo, jornais): segue a referência e não busca vídeo/TikTok.
  const imageOnly = !videoOnly && (ps["media_rule"] === "image_only" || ps["media_rule"] === "images_only" || (ps["media_rule"] !== "mixed" && (rep.media_rule === "image_only" || rep.media_rule === "images_only" || /ken ?burns|fotos? de arquivo|imagens? de arquivo|(somente|apenas|só|maioria|majoritariamente) (de )?(fotos|imagens)|imagens est[áa]ticas|fotos est[áa]ticas|recortes de jornal/.test(dnaText))));
  const { data: refRow } = p.reference_id ? await db.from("reference_sources").select("platform,urls").eq("id", p.reference_id).maybeSingle() : { data: null };
  const refPlatform = refRow ? (refRow.platform === "tiktok" || /tiktok/.test(refRow.urls?.[0] ?? "") ? "tiktok" : refRow.platform === "youtube" || /youtu/.test(refRow.urls?.[0] ?? "") ? "youtube" : "other") : null;
  // Bloco B: conhecimento audiovisual recuperado por formato/nicho/canal (isolado por dono e referência).
  const niche = nicheOf(`${topic} ${JSON.stringify(dnaOf(report) ?? "").slice(0, 2000)}`);
  const { data: kRows } = await db.from("knowledge_principles").select("id,user_id,scope,platform,niche,format,pillar,rule,source,confidence,version,status,reference_id").eq("status", "approved");
  const principles = retrievePrinciples((kRows ?? []) as Principle[], { userId, referenceId: p.reference_id ?? null, format: short ? "short" : "long", niche, platform: short ? "shorts" : "youtube_long" });
  const knowledgeText = principlesPrompt(principles) +
    "\nDIREÇÃO POR CENA (obrigatório): beat = função narrativa da cena (hook, curiosity_loop, build, tension, reveal, payoff, cta) seguindo a estrutura da referência; energy = 1 a 5; action = a ação concreta que o sujeito real faz na imagem; sound_direction = som da cena dentro do padrão sonoro da referência (ex.: 'só música sob a fala', 'impacto curto na revelação').";
  const creativeContext = scriptDnaContext(dnaOf(report)) +
    `\nRESTRIÇÕES E PREFERÊNCIAS EXPLÍCITAS DO USUÁRIO: ${JSON.stringify(ps)}` +
    `\nMETAS: duração ${target}s; cadência ${wps} palavras/s; ${words} palavras; ${sceneCount} cenas. Fallback sem cadência válida: ${WORDS_PER_SECOND} palavras/s.` +
    `\nPerfil de estilo (preserve confiança e evidência, não trate inferências como fatos): ${JSON.stringify(style ?? "não definido")}` + knowledgeText +
    "\nPRIORIDADE CRIATIVA: restrições explícitas do usuário > DNA identificado > sugestões gerais. Tom, pessoa verbal, vocabulário, tamanho das frases, ritmo, hook, estrutura, retenção, open loops, CTA e som seguem a referência. Campos ausentes ou ambíguos são desconhecidos: não invente uma identidade. Sem evidência de impacto, abertura agressiva ou loop infinito, não os imponha. SFX desligados pelo usuário ficam vazios. O relatório bruto fora do DNA não é transmitido; nenhum campo do DNA foi omitido.";
  if (creativeContext.length > 80000) throw new Error("Contexto criativo excede 80000 caracteres; nenhuma instrução foi truncada. Reduza os dados antes de gerar.");
  const request = {
    system:
      "Escreva sempre em português do Brasil. Não invente números, datas ou fatos. Você é um roteirista profissional: produza conteúdo original dentro da identidade da referência, nunca copie frases. " +
      "Não imponha tom visceral, velocidade, frases curtas, agressividade ou sons. Siga o contexto criativo e as restrições do usuário; características ausentes ou ambíguas não autorizam inventar estilo. Cada cena deve avançar o conteúdo sem repetição.",
    user:
      (ready
        ? `O usuário JÁ ESCREVEU o roteiro abaixo. Sua tarefa é só DIVIDIR em cenas e planejar o visual. Copie a narração PALAVRA POR PALAVRA, na mesma ordem, sem resumir, cortar, reescrever ou acrescentar nada (apenas escreva números por extenso e remova emojis/símbolos para a voz). O title deve ser exatamente: "${topic}". Formato ${p.aspect}.\nROTEIRO DO USUÁRIO:\n${ready.slice(0, 40000)}\n`
        : `Escreva um roteiro completo para narração em PT-BR sobre: "${topic}". Mantenha o tema exatamente como o usuário pediu (não troque o ângulo, ex.: 'curiosidades' continua sendo curiosidades).` +
          `\nDuração alvo: ${Math.round(target / 60 * 10) / 10} min (~${target}s), com aproximadamente ${words} palavras no total. Respeite essa extensão — não encurte.${short ? " O vídeo nunca pode ter menos de 60 segundos; respeite a cadência e o orçamento de palavras indicado." : ""} Formato ${p.aspect}.`) +
      (Array.isArray(ps["lab_formula"]) && (ps["lab_formula"] as unknown[]).length ? `\nFÓRMULA DO LABORATÓRIO (obrigatória, copie a estrutura e troque só o tema): ${(ps["lab_formula"] as unknown[]).map(String).join(" | ")}${ps["lab_hook"] ? `. Gancho modelo: ${String(ps["lab_hook"])}` : ""}` : "") +
      (imageOnly ? "\nREGRA DE MÍDIA: o canal de referência usa FOTOS e IMAGENS DE ARQUIVO com zoom suave. Cada visual_query deve pedir uma FOTO real e específica do que a frase cita (pessoa, objeto, jornal, lugar), ex.: 'Getúlio Vargas foto 1950', nunca cena de filme ou clipe." : "") +
      (videoOnly ? "\nREGRA DE MÍDIA: este nicho usa SOMENTE VÍDEOS em movimento (cenas de filmes, trailers, gameplay, clipes). Cada visual_query deve descrever uma CENA EM MOVIMENTO do assunto, ex.: 'Thor Ragnarok lightning fight scene', 'Thor hammer Mjolnir summon scene'. Nunca peça foto, pôster ou imagem parada." : "") +
      (sceneCount
        ? `\nO roteiro deve ter EXATAMENTE ${sceneCount} cenas (≈ ${Math.round(words / sceneCount)} palavras de narração por cena).`
        : `\nDivida em cenas de ${style?.pacing?.avg_scene_s ?? 4}-${(style?.pacing?.avg_scene_s ?? 4) + 3}s cada.`) +
      "\nENGENHARIA REVERSA DA ESCRITA (obrigatório): você é um replicador universal de estilo, sem nicho próprio. Copie o FORMATO da referência (script_skeleton/format_dna): se ela é LISTA (top N, vários nomes), faça lista com o mesmo número de itens e a mesma ordem de funções; se é HISTÓRIA de um protagonista, conte UM único caso linear (causa → consequência). Espelhe o molde do gancho, o tamanho médio das frases, o tom, os conectivos, a pessoa verbal e o CTA — só o tema e os fatos mudam, nunca copie frases." +
      "\nMOTOR DE ENGENHARIA REVERSA (prioridade máxima): antes de escrever, desmonte internamente a transcrição da referência em BLOCOS FUNCIONAIS na ordem real (ex.: gancho → promessa → item/fato → virada → revelação → fechamento). Reconstrua o novo roteiro com a MESMA quantidade de blocos, a mesma função e posição de cada bloco e a mesma proporção de palavras por bloco. Copie o DNA linguístico: mesmo nível de informalidade, mesmo tamanho médio de frase, mesma alternância curta/longa, mesmas perguntas retóricas e jeito de falar com o espectador. Nunca torne simples em sofisticado, informal em formal, nem direto em explicativo. Escreva como o narrador FALA, não como enciclopédia. Só use CTA se a referência usar, na mesma posição." +
      (short ? "\nFOCO DO SHORT: no máximo 3 assuntos/personagens no vídeo inteiro (se a referência usa 1 caso, use 1). Proibido despejar muitos nomes ou datas; uma ideia clara por cena, com profundidade." : "") +
      "\nPROIBIDO BUSCA METAFÓRICA: visual_query e visual_description nunca podem ser objetos simbólicos ou de banco de imagem (cadeado, cofre, fita, lupa, relógio, dinheiro, documento, escuridão, pesquisador, laboratório, pessoas genéricas). Se a fala é abstrata, mostre o SUJEITO REAL do bloco atual (pessoa, programa, emissora, filme, evento) ou uma manchete/jornal da época sobre ele. Cenas do mesmo bloco reutilizam o mesmo sujeito real nas buscas, para manter continuidade visual." +
      "\nNOMES REAIS: cada cena cita nomes próprios concretos (pessoa, time, lugar, ano). Proibido sujeito genérico ('um famoso jogador', 'um apresentador'). A visual_query de cada cena mostra exatamente o nome citado nela." +
      "\nPROIBIDO CLICHÊ DE IA: nunca use 'você não vai acreditar', 'prepare-se', 'neste vídeo', 'vamos descobrir', 'algo incrível', 'mistério', 'jornada', 'impressionante', 'no mundo de', 'mas não para por aí', 'fique até o final'. Cada frase traz um fato concreto (nome, número, data ou acontecimento). Use os MESMOS conectivos e a mesma quantidade de palavras por cena que a transcrição da referência." +
      "\nPROIBIDO clichê de IA: 'você não vai acreditar', 'neste vídeo', 'prepare-se', 'incrível jornada', frases de enchimento. Cada frase traz um fato." +
      (target > 180 ? "\nComo é um vídeo longo, organize em capítulos claros e use transições faladas entre eles." : "") +
      (ps["style"] ? `\nFormato preferido pelo usuário: ${String(ps["style"])}. Não deduza personalidade, sons ou ritmo só pelo nome do formato.` : "") +
      "\nFRASE COMPLETA POR CENA (obrigatório): cada cena tem uma oração inteira com sentido próprio; nunca corte uma frase no meio entre duas cenas." + "\nPara cada cena: narração; legenda curta (até 6 palavras, o essencial da fala); descrição visual CONTEXTUAL do que deve aparecer; visual_query com 2-5 termos concretos (em INGLÊS para assuntos internacionais; em PORTUGUÊS com os nomes reais quando o assunto for brasileiro — novelas, TV, famosos, política, futebol do Brasil, ex.: 'Faustão Domingão Globo 1995', 'Regina Duarte novela Roque Santeiro'); pausa após (ms); efeito sonoro sugerido ou ''; movimento e transição." +
      "\nÂNCORA NO PROTAGONISTA (obrigatório): todo visual_query PRECISA conter o nome real da pessoa, personagem, lugar ou obra de que a cena fala (ex.: 'Ana Hickmann mansão Itu', 'Rodrigo Faro jovem início carreira'). PROIBIDO metáforas e objetos genéricos (câmera, microfone, avião, dinheiro, escritório, TV antiga, logotipo, mercado) sem o nome do protagonista." +
      "\nREGRA DA visual_query: SEMPRE use o NOME PRÓPRIO do assunto real (personagem, filme, pessoa, marca, lugar, evento, ano) — ex.: 'Spider-Man 2002 movie scene', 'Iron Man 2008 suit up', 'Wolverine Deadpool fight', 'Marvel comics 1990s'. PROIBIDO pedir entrevista, podcast, cortes ou react (vêm com legenda queimada): peça cena de filme, série, trailer, jogo oficial ou matéria de arquivo. NUNCA metáforas genéricas de banco de imagem (escritório, dinheiro, cofre, calculadora, pessoas andando). Se a fala é abstrata (dívida, crise, risco), mostre o personagem/filme/pessoa de que ela fala. A descrição visual também deve citar esse assunto, sem detalhes exigentes. FIDELIDADE À FALA: quando a narração cita um OBJETO, LUGAR ou MOMENTO específico (uma placa, um memorial, uma cena pós-créditos, um contrato, uma entrevista), a visual_query daquela cena deve buscar EXATAMENTE isso junto do nome próprio (ex.: 'Avengers Endgame Tony Stark memorial plaque'), nunca uma cena genérica do personagem." +
      "\nREGRAS DA NARRAÇÃO (será lida por voz sintética): só texto corrido falado. PROIBIDO emojis, símbolos (§ ¶ * # _ / % & + =), markdown, aspas decorativas, rubricas entre parênteses ou colchetes como (pausa) ou [música], e siglas soletradas. Escreva números, porcentagens e valores por extenso (ex.: 'vinte e cinco por cento', 'mil e quinhentos'). Evite palavras em inglês na narração." +
      "\nEm references, liste cada afirmação factual e como verificá-la (fonte primária sugerida). Não invente URLs." +
      (rep.script_skeleton?.length && !ready ? `\nESQUELETO DA REFERÊNCIA (siga esta sequência de funções das frases, com conteúdo novo): ${rep.script_skeleton.join(" → ")}` : "") +
      (rep.hook_anatomy ? `\nANATOMIA DO GANCHO DA REFERÊNCIA (respeite a mecânica e a duração identificadas): ${rep.hook_anatomy}` : "") +
      "\nGANCHO VISUAL: siga a anatomia, duração e intensidade identificadas na referência; sem evidência, não imponha explosões, impacto sonoro, abertura agressiva ou resposta adiada. SFX e pausas seguem o DNA e as preferências explícitas." +
      "\nGANCHO FIEL (obrigatório): a PRIMEIRA frase da cena 1 deve seguir literalmente o molde da primeira frase do DNA da referência (first_line / modelos com [TEMA]), trocando só o tema. Não invente outra introdução." +
      "\nESTRUTURA DA REFERÊNCIA (obrigatório): copie exatamente a arquitetura do canal de referência. Se o canal promete lista no gancho ('Top 5...') mas desenvolve UM único caso, faça igual: gancho com a lista e o vídeo inteiro sobre um único protagonista, com profundidade. Só divida entre vários personagens se a referência claramente fizer isso. Toda visual_query deve conter o nome do protagonista da cena." +
      "\nORDEM DA visual_query (obrigatório): [PERSONAGEM/PESSOA] + [AÇÃO/TRAJE/OBJETO] + [OBRA/EVENTO], sem anos. Ex.: 'Spider-Man battle Endgame', 'Peter Parker homemade suit Civil War'. Nunca comece pelo nome do filme ou de outro personagem." +
      (measured ? `\nRITMO MEDIDO NA REFERÊNCIA: um corte a cada ${measured}s; não confunda intervalo de corte com velocidade de fala ou duração de pausas.` : "") + creativeContext,
    schemaName: "script",
    schema: scriptSchema,
  };
  let { data, usage } = await ai<ScriptOut>(request);
  await recordTextUsage(db, userId, s, usage, "roteiro", jobId, productionId);
  // One repair only; retain the completed first generation if repair fails.
  data = await refineScriptOnce(data, !ready && (countWords(data.scenes) < words * 0.9 || (short && countWords(data.scenes) < Math.round(60 * wps))), async (current) => {
    const have = countWords(current.scenes);
    const r = await ai<ScriptOut>({
      system: request.system,
      user:
        `Este roteiro ficou CURTO: tem ${have} palavras de narração, mas precisa ter cerca de ${words} palavras (~${target}s de fala). ` +
        `Reescreva-o completo com essa extensão: aprofunde as cenas existentes${sceneCount ? ` mantendo EXATAMENTE ${sceneCount} cenas` : " e adicione cenas novas com informações novas"}. ` +
        "Mantenha todas as regras de narração (sem emojis, símbolos, rubricas; números por extenso), visual_query concreta (inglês para assunto internacional, português com nomes reais para assunto brasileiro) e o mesmo formato.\n\nROTEIRO ATUAL (JSON):\n" +
        JSON.stringify(current) + "\nCONTEXTO ORIGINAL (continua obrigatório na ampliação):\n" + request.user,
      schemaName: "script",
      schema: scriptSchema,
    });
    await recordTextUsage(db, userId, s, r.usage, "roteiro (ampliação)", jobId, productionId);
    return r.data;
  });
  // Nunca deixa a última cena repetir o gancho da primeira (erro comum do "loop infinito").
  if (data.scenes.length > 2) {
    const words = (t: string) => new Set(t.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").match(/[a-z0-9]{3,}/g) ?? []);
    const a = words(data.scenes[0]!.narration), last = data.scenes[data.scenes.length - 1]!;
    const b = words(last.narration);
    const common = [...b].filter((w) => a.has(w)).length;
    if (b.size && common / b.size > 0.5) data.scenes.pop();
  }
  await db.from("scenes").delete().eq("production_id", productionId);
  const rows = data.scenes.map((sc, idx) => ({
    user_id: userId,
    production_id: productionId,
    idx,
    narration: sc.narration,
    caption: sc.caption,
    visual_description: sc.visual_description,
    visual_query: sc.visual_query,
    pause_after_ms: Math.max(0, Math.round(sc.pause_after_ms)),
    sfx: sc.sfx || null,
    pacing: sc.pacing,
    motion: sc.motion,
    transition: sc.transition,
  }));
  if (rows.length) await db.from("scenes").insert(rows);
  // Keep the user's own title/topic: the AI must never rename the production.
  data.title = p.title || topic;
  // Reference DNA is mandatory: every production tied to a reference inherits all measured editing layers it has not set itself.
  const R = (report ?? {}) as Record<string, any>;
  const inherit: Record<string, unknown> = {};
  if (p.reference_id) {
    if (R["caption_clone"] && (!ps["caption_style"] || ps["caption_style"] === "auto")) { inherit["caption_style"] = "clone"; inherit["caption_clone"] = R["caption_clone"]; }
    if (R["frame_mix"]?.length && !ps["frame_mix"]) inherit["frame_mix"] = R["frame_mix"];
    if (R["sfx_map"]?.length && !ps["kit_sfx"]) { inherit["kit_sfx"] = R["sfx_map"]; inherit["kit_sfx_ref_s"] = R["videos"]?.[0]?.duration_s ?? R["measured"]?.avg_duration_s ?? null; if (!ps["sfx"]) inherit["sfx"] = "on"; }
    if (R["transitions_map"]?.length && !ps["kit_transitions"]) inherit["kit_transitions"] = R["transitions_map"];
    if (R["videos"]?.[0]?.edit?.motion && !ps["kit_motion"]) inherit["kit_motion"] = R["videos"][0].edit.motion;
    if (R["color_grade"] && !ps["color_grade"]) inherit["color_grade"] = R["color_grade"];
    if (R["music_mood"] && (!ps["music_mood"] || ps["music_mood"] === "auto")) inherit["music_mood"] = R["music_mood"];
  }
  // Roteirista: duração estimada pela cadência medida e checagem da estrutura narrativa.
  const speech = estimateSpeech(data.scenes, wps);
  const offered = new Set(principles.map((x) => x.id));
  data.writer = { wps, target_s: target, estimated_s: speech.total_s, per_scene_s: speech.per_scene_s, structure_issues: checkStructure(data.scenes.map((x) => x.beat), short ? "short" : "long"),
    principles_offered: [...offered], principles_applied: (data.principles_applied ?? []).filter((id) => offered.has(id)), niche, format: short ? "short" : "long" };
  await db.from("productions").update({ script: data as never, topic, settings: { ...ps, ...inherit, video_only: videoOnly, image_only: imageOnly, ...(refPlatform ? { ref_platform: refPlatform } : {}), ...(imageOnly && !inherit["kit_motion"] && !ps["kit_motion"] ? { kit_motion: "zoom_in" } : {}), ...(measured || ps["style"] === "tiktok" ? { cut_seconds: Math.min(6, Math.max(0.8, measured ?? 2.2)) } : {}), ...(rep.voice_rate_percent != null && !ps["voice_rate"] ? { voice_rate: `${Math.round(Math.max(-20, Math.min(30, rep.voice_rate_percent))) >= 0 ? "+" : ""}${Math.round(Math.max(-20, Math.min(30, rep.voice_rate_percent)))}%` } : {}), caption_resolved: inherit["caption_style"] ? "clone" : /^(capcut-|dossie$|minimal$)/.test(String(ps["caption_resolved"] ?? "")) ? ps["caption_resolved"] : ps["caption_style"] && ps["caption_style"] !== "auto" ? ps["caption_style"] : rep.caption_color ? rep.caption_color : /verde|green|neon/.test(dnaText) ? "neon" : /vermelh|\bred\b/.test(dnaText) ? "red" : /amarel|yellow/.test(dnaText) ? "hormozi" : "hormozi" } as never }).eq("id", productionId);
  // Diretor Criativo: roteiro novo → plano v2 com direção por cena (roteiro substituído = plano novo, sem herdar posições antigas).
  const { data: fresh } = await db.from("productions").select("id,aspect,style_id,reference_id,settings,style_profiles(profile)").eq("id", productionId).maybeSingle();
  const { data: scRows } = await db.from("scenes").select("idx,narration,caption,duration_s,audio_duration_s,motion,transition,sfx,asset_id,status").eq("production_id", productionId).order("idx");
  if (fresh && scRows) {
    const applied = data.writer.principles_applied;
    const directives: SceneDirective[] = data.scenes.map((sc, k) => ({ beat: sc.beat, energy: sc.energy, action: sc.action, sound: sc.sound_direction, visual: sc.visual_description, pacing: sc.pacing, planned_s: speech.per_scene_s[k] || null, principles: applied }));
    const plan = PlanSchema.safeParse(buildPlan(fresh as never, scRows as never, (fresh as { style_profiles?: { profile?: unknown } | null }).style_profiles?.profile ?? null, null, "creative_director", directives));
    if (plan.success) await db.from("productions").update({ production_plan: plan.data as never }).eq("id", productionId);
  }
  return data;
}

/** Rewrites a single scene with AI, keeping the rest of the script as context. */
export async function runRewriteScene(db: DB, userId: string, sceneId: string, instruction: string) {
  const { data: sc } = await db.from("scenes").select("*").eq("id", sceneId).single();
  if (!sc) throw new Error("Cena não encontrada");
  const { p } = await productionContext(db, sc.production_id);
  const s = await guardBudget(db, userId, null, null);
  const ai = makeAi(userId, s, (p.settings as Record<string, unknown> | null)?.["ai_provider"]);
  const { data: all } = await db.from("scenes").select("idx,narration").eq("production_id", sc.production_id).order("idx");
  const sceneSchema = (scriptSchema as unknown as { properties: { scenes: { items: Record<string, unknown> } } }).properties.scenes.items;
  const { data, usage } = await ai<ScriptOut["scenes"][number]>({
    system: ETHICS + " Você é um roteirista profissional de vídeos virais. Reescreve uma única cena mantendo o fio da história.",
    user:
      `Tema do vídeo: "${p.topic ?? p.title}". Formato ${p.aspect}.` +
      `\nRoteiro completo (para contexto):\n${(all ?? []).map((x) => `${x.idx + 1}. ${x.narration}`).join("\n").slice(0, 20000)}` +
      `\n\nReescreva SOMENTE a cena ${sc.idx + 1}. Fala atual: "${sc.narration}".` +
      `\nPedido do usuário: ${instruction.trim() || "deixe mais envolvente, concreta e com ritmo, mantendo o tamanho parecido"}.` +
      "\nNarração só com texto falado (sem emojis, símbolos ou rubricas; números por extenso). visual_query em inglês com 2-4 termos concretos que mostrem exatamente o assunto da cena.",
    schemaName: "scene",
    schema: sceneSchema,
  });
  await recordTextUsage(db, userId, s, usage, "reescrever cena", null, sc.production_id);
  await db.from("scenes").update({ narration: data.narration, caption: data.caption, visual_description: data.visual_description, visual_query: data.visual_query, sfx: data.sfx || null, motion: data.motion, transition: data.transition, status: "edited", audio_path: null, duration_s: null }).eq("id", sceneId);
  return data;
}

/** Vision check: does this image really show what the scene needs? Cheap call, low detail thumbnail. */
export async function runCheckImage(db: DB, userId: string, jobId: string, productionId: string | null, image: string, description: string, topic: string, characters = "") {
  const s = await guardBudget(db, userId, jobId, null);
  let override: unknown;
  if (productionId) {
    const { data: p } = await db.from("productions").select("settings").eq("id", productionId).maybeSingle();
    override = (p?.settings as Record<string, unknown> | null)?.["ai_provider"];
  }
  const ai = makeAi(userId, s, override);
  const schema = { type: "object", properties: { match: { type: "boolean" }, reason: { type: "string" } }, required: ["match", "reason"], additionalProperties: false };
  const strict = characters.trim()
    ? ` REGRA ESTRITA DE PERSONAGEM: a cena exige ver "${characters}". Aprove SOMENTE se esse personagem/pessoa específico estiver visível e reconhecível na imagem (rosto, traje ou visual característico). Ser do mesmo filme, série ou franquia NÃO basta: se aparece outro personagem (ex.: Thor no lugar de Loki), só cenário, logotipo ou multidão sem ele, REPROVE. Expressão, ação, roupa ou momento exato da fala NUNCA reprovam; se o personagem aparece, aprove. Na dúvida, aprove.`
    : " Reprove SOMENTE se for algo sem relação (outro bicho, paisagem aleatória, botão de inscreva-se, tela preta, marca d'água grande). Na dúvida, aprove.";
  const { data, usage } = await ai<{ match: boolean; reason: string }>({
    system: "Você confere se uma imagem serve para uma cena de vídeo. Detalhes (ângulo, quantidade, cor, se é à mão ou máquina, silhueta, carimbo) NUNCA reprovam. Mas quando a cena cita um personagem ou pessoa pelo nome, ele precisa estar na imagem.",
    user: `Tema do vídeo: "${topic}". A cena fala de: "${description}". A imagem anexada mostra o que a cena descreve?${strict} Responda match e um motivo curto em português.`,
    schemaName: "image_check",
    schema,
    images: [image],
  });
  await recordTextUsage(db, userId, s, usage, "conferir imagem", jobId, productionId);
  return data;
}

// Modo fatiador: a IA "assiste" um quadro de cada tomada do vídeo base e escolhe a melhor tomada para cada cena do roteiro.
export async function runMatchShots(db: DB, userId: string, jobId: string, productionId: string | null, frames: string[], scenes: string[], notes: string[] = []) {
  const s = await guardBudget(db, userId, jobId, null);
  let override: unknown;
  if (productionId) {
    const { data: p } = await db.from("productions").select("settings").eq("id", productionId).maybeSingle();
    override = (p?.settings as Record<string, unknown> | null)?.["ai_provider"];
  }
  const ai = makeAi(userId, s, override);
  const schema = {
    type: "object",
    properties: {
      shots: { type: "array", items: { type: "object", properties: { i: { type: "integer" }, who: { type: "string" }, what: { type: "string" }, energy: { type: "integer" } }, required: ["i", "who", "what", "energy"], additionalProperties: false } },
      pick: { type: "array", items: { type: "array", items: { type: "integer" } } },
      text_band: { type: "object", properties: { has: { type: "boolean" }, y0: { type: "number" }, y1: { type: "number" } }, required: ["has", "y0", "y1"], additionalProperties: false },
    },
    required: ["shots", "pick", "text_band"],
    additionalProperties: false,
  };
  const list = scenes.map((t, i) => `${i}: ${t.slice(0, 1500)}`).join("\n");
  const per = Math.max(1, Math.round(frames.length / Math.max(1, notes.length || frames.length)));
  const said = notes.map((t, i) => (t ? `tomada ${i} (narração original nesse trecho): ${t.slice(0, 1500)}` : "")).filter(Boolean).join("\n");
  const { data, usage } = await ai<{ shots: { i: number; who: string; what: string; energy: number }[]; pick: number[][]; text_band: { has: boolean; y0: number; y1: number } }>({
    system: "Você é um editor de vídeo profissional. Assiste as tomadas como uma pessoa: reconhece personagens, ações e emoção, e escolhe a tomada que melhor ilustra cada fala.",
    user: `As imagens anexadas são quadros de um vídeo base, ${per} por tomada, em ordem (as ${per} primeiras são da tomada 0, as seguintes da tomada 1, etc.). Para cada tomada diga quem aparece (who, pelo nome do personagem/pessoa/objeto quando reconhecível), o que acontece (what) e energia de 1 a 5.
${said ? "O que a narração original dizia em cada tomada (forte pista de quem aparece):\n" + said + "\n" : ""}
Depois, para cada cena do roteiro, devolva em "pick" 1 a 3 tomadas, em ordem de preferência, que MOSTRAM EXATAMENTE o personagem/assunto que a fala cita. Regras: 1) o assunto da fala manda — nunca escolha uma tomada de outro personagem só porque é bonita; 2) se o roteiro segue a mesma ordem do vídeo base, mantenha essa ordem; 3) evite repetir tomadas entre cenas próximas, mas repetir é melhor que mostrar o assunto errado; 4) gancho (cena 0) com a tomada mais forte do assunto principal.
Por fim, em "text_band", diga se os quadros têm legenda/texto queimado na imagem (has) e a faixa vertical onde ele costuma ficar, como fração da altura (y0 topo, y1 base, ex.: 0.62 e 0.80). Se não houver, has=false, y0=0, y1=0.
Cenas:\n${list}`,
    schemaName: "shot_match",
    schema,
    images: frames,
  });
  await recordTextUsage(db, userId, s, usage, "casar tomadas com o roteiro", jobId, productionId);
  return data;
}
