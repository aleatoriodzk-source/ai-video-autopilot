import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useServerFn } from "@tanstack/react-start";
import { toast } from "sonner";
import { getProductionPlan, savePlanChoices, requestSceneResearch, savePlanFraming } from "@/lib/creative-director.functions";
import { activeJob, redoStep } from "@/lib/jobs";
import { FRAMING_MOTIONS, FRAMING_TRANSITIONS, type Candidate, type PlanScene } from "@/lib/production-plan";

type Choice = { idx: number; asset_id: string | null; branch: "A" | "B" | null; locked: boolean };
type State = Record<number, Choice>;

const INTENT: Record<string, string> = { hook: "Gancho", build: "Desenvolvimento", payoff: "Clímax", cta: "Chamada final" };
const RIGHTS: Record<string, string> = { licensed_verified: "Licença verificada", public_domain_verified: "Domínio público verificado", use_under_review: "Uso sujeito a avaliação", unknown: "Direitos desconhecidos", restricted: "Restrito" };
const VERIF: Record<string, string> = { verified: "Conferida pela IA", unverified: "Não conferida", pending: "Aguardando conferência" };
const btn = "rounded-md border border-border px-2.5 py-1 text-xs hover:bg-accent disabled:opacity-40";

const MOTION_LABEL: Record<string, string> = { zoom_in: "Aproximar", zoom_out: "Afastar", pan_left: "Deslizar para a esquerda", pan_right: "Deslizar para a direita", parallax: "Profundidade (2.5D)" };
const TRANS_LABEL: Record<string, string> = { cut: "Corte seco", fade: "Dissolver", flash: "Flash branco", zoom: "Zoom", whip: "Chicote", glitch: "Glitch" };
type Framing = { crop: { x: number; y: number; zoom: number } | null; motion: string | null; transition_in: string | null };
const framingOf = (s: PlanScene): Framing => {
  const us = new Set(s.user_set ?? []);
  return { crop: us.has("crop") ? { x: s.crop.x, y: s.crop.y, zoom: s.crop.zoom } : null, motion: us.has("motion") ? s.motion : null, transition_in: us.has("transition_in") ? s.transition_in : null };
};

/** Enquadramento, movimento e transição de uma cena. Salva sozinho e vale no próximo render. */
function FramingEditor({ s, productionId, onChange }: { s: PlanScene; productionId: string; onChange: () => void }) {
  const save = useServerFn(savePlanFraming);
  const [f, setF] = useState<Framing>(() => framingOf(s));
  const [open, setOpen] = useState(!!(s.user_set ?? []).length);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    const t = setTimeout(async () => {
      try { await save({ data: { productionId, edits: [{ idx: s.idx, ...f }] } }); onChange(); }
      catch { toast.error(`Não consegui salvar o enquadramento da cena ${s.idx + 1}.`); }
    }, 700);
    return () => clearTimeout(t);
  }, [f, productionId, s.idx, save, onChange]);
  const crop = f.crop ?? { x: 0.5, y: 0.5, zoom: 1 };
  const setCrop = (k: "x" | "y" | "zoom", v: number) => setF((p) => ({ ...p, crop: { ...(p.crop ?? { x: 0.5, y: 0.5, zoom: 1 }), [k]: v } }));
  const sel = "min-w-0 rounded-md border border-input bg-background px-2 py-1 text-xs";
  if (!open) return <button className={btn + " mt-2"} onClick={() => setOpen(true)}>Ajustar enquadramento e movimento</button>;
  return (
    <div className="mt-2 space-y-2 rounded-md bg-muted/40 p-2 text-xs">
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2">
        <span className="min-w-0 font-semibold">Enquadramento e movimento {f.crop || f.motion || f.transition_in ? "· seu ajuste" : "· automático"}</span>
        <button className={btn} onClick={() => setF({ crop: null, motion: null, transition_in: null })}>Voltar ao automático</button>
      </div>
      <div className="grid gap-2 sm:grid-cols-3">
        {([["x", "Foco horizontal", 0, 1, 0.05], ["y", "Foco vertical", 0, 1, 0.05], ["zoom", "Zoom", 1, 2.5, 0.1]] as const).map(([k, lab, lo, hi, st]) => (
          <label key={k} className="grid gap-1">
            <span className="text-muted-foreground">{lab}: {k === "zoom" ? `${crop.zoom.toFixed(1)}x` : `${Math.round(crop[k] * 100)}%`}{!f.crop ? " (auto)" : ""}</span>
            <input type="range" min={lo} max={hi} step={st} value={crop[k]} onChange={(e) => setCrop(k, Number(e.target.value))} aria-label={`${lab} da cena ${s.idx + 1}`} />
          </label>
        ))}
      </div>
      <div className="grid gap-2 sm:grid-cols-2">
        <label className="grid gap-1"><span className="text-muted-foreground">Movimento da foto</span>
          <select className={sel} value={f.motion ?? ""} onChange={(e) => setF((p) => ({ ...p, motion: e.target.value || null }))}>
            <option value="">Automático (segue a referência)</option>
            {FRAMING_MOTIONS.map((m) => <option key={m} value={m}>{MOTION_LABEL[m]}</option>)}
          </select></label>
        {s.idx > 0 ? (
          <label className="grid gap-1"><span className="text-muted-foreground">Transição de entrada</span>
            <select className={sel} value={f.transition_in ?? ""} onChange={(e) => setF((p) => ({ ...p, transition_in: e.target.value || null }))}>
              <option value="">Automática (segue a referência)</option>
              {FRAMING_TRANSITIONS.map((m) => <option key={m} value={m}>{TRANS_LABEL[m]}</option>)}
            </select></label>
        ) : null}
      </div>
      <p className="text-muted-foreground">Vale no próximo "Aplicar no vídeo". Em vídeos, só o foco e o zoom são usados.</p>
    </div>
  );
}

const fromScene = (s: PlanScene): Choice => ({ idx: s.idx, asset_id: s.media.active.asset_id, branch: s.media.active.branch, locked: s.media.manual_lock });

/** Comparador A/B por cena: escolha com 1 clique, trava manual, desfazer/refazer e salvamento automático. */
export function PlanABPanel({ productionId }: { productionId: string }) {
  const getPlan = useServerFn(getProductionPlan);
  const save = useServerFn(savePlanChoices);
  const research = useServerFn(requestSceneResearch);
  const [queries, setQueries] = useState<Record<number, string>>({});
  const [applying, setApplying] = useState(false);
  const [dirtyMedia, setDirtyMedia] = useState(false);
  const { data, isLoading, error } = useQuery({ queryKey: ["plan", productionId], queryFn: () => getPlan({ data: { productionId } }) });
  const [cur, setCur] = useState<State>({});
  const [past, setPast] = useState<State[]>([]);
  const [future, setFuture] = useState<State[]>([]);
  const [status, setStatus] = useState<"idle" | "pending" | "saving" | "saved" | "error">("idle");
  const saved = useRef<State>({});

  useEffect(() => {
    if (!data) return;
    const s: State = {};
    for (const sc of data.plan.scenes) s[sc.idx] = fromScene(sc);
    saved.current = s; setCur(s); setPast([]); setFuture([]);
  }, [data]);

  const commit = useCallback((next: State) => { setPast((p) => [...p.slice(-49), cur]); setFuture([]); setCur(next); }, [cur]);
  const undo = useCallback(() => { setPast((p) => { if (!p.length) return p; setFuture((f) => [cur, ...f]); setCur(p[p.length - 1]!); return p.slice(0, -1); }); }, [cur]);
  const redo = useCallback(() => { setFuture((f) => { if (!f.length) return f; setPast((p) => [...p, cur]); setCur(f[0]!); return f.slice(1); }); }, [cur]);

  // Autosave: envia só o que mudou, 1,2 s depois da última alteração.
  useEffect(() => {
    const diff = Object.values(cur).filter((c) => JSON.stringify(c) !== JSON.stringify(saved.current[c.idx]));
    if (!diff.length) return;
    setStatus("pending");
    const t = setTimeout(async () => {
      setStatus("saving");
      try { await save({ data: { productionId, choices: diff } }); for (const c of diff) saved.current[c.idx] = c; setStatus("saved"); }
      catch { setStatus("error"); toast.error("Não consegui salvar as escolhas. Tento de novo na próxima mudança."); }
    }, 1200);
    return () => clearTimeout(t);
  }, [cur, productionId, save]);

  useEffect(() => {
    const k = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || (e.target as HTMLElement)?.closest("input,textarea")) return;
      if (e.key.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? redo() : undo(); }
      else if (e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
    };
    window.addEventListener("keydown", k); return () => window.removeEventListener("keydown", k);
  }, [undo, redo]);

  const markDirty = useCallback(() => setDirtyMedia(true), []);
  if (isLoading) return <div className="text-xs text-muted-foreground">Carregando o plano de direção…</div>;
  if (error || !data) return <div className="text-xs text-destructive">Não consegui abrir o plano de direção.</div>;

  const askSearch = async (idx: number) => {
    const q = (queries[idx] ?? "").trim();
    try { await research({ data: { productionId, idx, query: q } }); setDirtyMedia(true); toast.success(q ? `Cena ${idx + 1}: o agente vai buscar "${q}"` : `Cena ${idx + 1}: busca automática de volta`); }
    catch { toast.error("Não consegui salvar a nova busca."); }
  };
  // Refaz só a Etapa 5 em diante; cenas sem mudança são reaproveitadas pelo agente.
  const applyToVideo = async () => {
    setApplying(true);
    try {
      const j = await activeJob(productionId);
      if (!j) { toast.error("Essa produção não tem tarefa para refazer."); return; }
      await redoStep(j.id, (j.completed_steps as string[] | null) ?? [], "visuals");
      setDirtyMedia(false); toast.success("Pronto: o agente refaz só as cenas que você mudou.");
    } catch { toast.error("Não consegui mandar refazer as mídias."); }
    finally { setApplying(false); }
  };
  const pick = (s: PlanScene, o: Candidate) => { if (!o.asset_id) setDirtyMedia(true); commit({ ...cur, [s.idx]: { idx: s.idx, asset_id: o.asset_id, branch: o.branch, locked: true } }); };
  const toggleLock = (idx: number) => { const c = cur[idx]!; commit({ ...cur, [idx]: { ...c, locked: !c.locked } }); };
  const label = { idle: "", pending: "Alterações não salvas…", saving: "Salvando…", saved: "Tudo salvo", error: "Erro ao salvar" }[status];

  return (
    <div className="space-y-3">
      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2">
        <div className="min-w-0 text-xs text-muted-foreground">
          {data.origin === "upgraded_v1" ? "Plano montado a partir das cenas (vídeo antigo). " : ""}Escolher uma opção trava a cena: o robô nunca troca sua escolha.
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <span className="text-xs text-muted-foreground" aria-live="polite">{label}</span>
          <button className={btn} onClick={undo} disabled={!past.length} title="Ctrl+Z">Desfazer</button>
          <button className={btn} onClick={redo} disabled={!future.length} title="Ctrl+Shift+Z">Refazer</button>
          <button className={btn + (dirtyMedia ? " border-primary" : "")} onClick={applyToVideo} disabled={applying || status === "pending" || status === "saving"}>{applying ? "Enviando…" : "Aplicar no vídeo"}</button>
        </div>
      </div>
      <ol className="space-y-2">
        {data.plan.scenes.map((s) => {
          const c = cur[s.idx];
          return (
            <li key={s.idx} className="rounded-md border border-border p-3">
              <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2">
                <div className="min-w-0">
                  <div className="text-xs font-semibold">Cena {s.idx + 1} · {INTENT[s.intent]}{s.needs_review && !c?.locked ? <span className="ml-2 text-amber-500">revisar</span> : null}</div>
                  <p className="line-clamp-2 text-xs text-muted-foreground">{s.narration}</p>
                </div>
                <button className={btn + (c?.locked ? " bg-accent" : "")} onClick={() => toggleLock(s.idx)}>{c?.locked ? "Travada (soltar)" : "Travar escolha"}</button>
              </div>
              {s.media.options.length ? (
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  {s.media.options.map((o) => {
                    const active = c?.branch === o.branch && c?.asset_id === o.asset_id;
                    return (
                      <button key={o.branch} onClick={() => pick(s, o)} aria-pressed={active}
                        className={"rounded-md border p-2 text-left text-xs transition-colors " + (active ? "border-primary bg-primary/10" : "border-border hover:bg-accent")}>
                        {o.preview_url ? <img src={o.preview_url} alt="" loading="lazy" className="mb-1 aspect-video w-full rounded object-cover" /> : null}
                        <div className="font-semibold">Opção {o.branch} · {o.branch === "A" ? "contextual" : "corte cinematográfico"} · {o.kind === "video" ? "vídeo" : "foto"}</div>
                        <div className="text-muted-foreground">{o.source} · {o.lang.toUpperCase()} · {o.score != null ? `nota ${Math.round(o.score * 100)}` : "sem nota"}</div>
                        <div className="text-muted-foreground">{RIGHTS[o.rights]} · {VERIF[o.verification]}{!o.asset_id ? " · baixa só se escolhida" : ""}</div>
                        {o.query ? <div className="truncate text-muted-foreground">Busca: {o.query}</div> : null}
                      </button>
                    );
                  })}
                </div>
              ) : <div className="mt-2 text-xs text-muted-foreground">Ainda sem opções A/B — o agente preenche na Etapa 5.</div>}
              <div className="mt-2 grid grid-cols-[minmax(0,1fr)_auto] gap-2">
                <input value={queries[s.idx] ?? ""} onChange={(e) => setQueries((q) => ({ ...q, [s.idx]: e.target.value }))} maxLength={200}
                  placeholder="Nova busca para esta cena (ex.: Cristiano Ronaldo gol bicicleta)" aria-label={`Nova busca da cena ${s.idx + 1}`}
                  className="min-w-0 rounded-md border border-input bg-background px-2 py-1 text-xs" />
                <button className={btn} onClick={() => void askSearch(s.idx)}>Buscar de novo</button>
              </div>
              <FramingEditor s={s} productionId={productionId} onChange={markDirty} />
            </li>
          );
        })}
      </ol>
    </div>
  );
}
