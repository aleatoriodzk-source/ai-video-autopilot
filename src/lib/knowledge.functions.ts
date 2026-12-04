import { createServerFn } from "@tanstack/react-start";
import { z } from "zod";
import { requireSupabaseAuth } from "@/integrations/supabase/auth-middleware";
import { candidateFromFeedback } from "./knowledge";

/** Feedback humano sobre roteiro/direção; aprovação com observação gera princípio CANDIDATO do canal (não aplicado até validar). */
export const recordCreativeFeedback = createServerFn({ method: "POST" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => z.object({
    productionId: z.string().uuid(), sceneIdx: z.number().int().min(0).nullable(),
    target: z.enum(["hook", "structure", "narration", "visual", "energy", "sound", "captions", "editing"]),
    verdict: z.enum(["approved", "rejected"]), note: z.string().max(500).nullable(),
  }).parse(d))
  .handler(async ({ data, context }) => {
    const { supabase, userId } = context;
    const { data: prod } = await supabase.from("productions").select("reference_id,script").eq("id", data.productionId).maybeSingle();
    if (!prod) throw new Error("Produção não encontrada");
    const applied = ((prod.script as { writer?: { principles_applied?: string[] } } | null)?.writer?.principles_applied) ?? [];
    const { data: fb, error } = await supabase.from("creative_feedback").insert({ user_id: userId, production_id: data.productionId, reference_id: prod.reference_id, scene_idx: data.sceneIdx,
      target: data.target, verdict: data.verdict, note: data.note, principle_ids: applied }).select("id,user_id,reference_id,target,verdict,note").single();
    if (error || !fb) throw new Error("Não foi possível salvar o feedback");
    const cand = candidateFromFeedback(fb);
    if (cand) await supabase.from("knowledge_principles").insert(cand);
    return { id: fb.id, candidate: !!cand };
  });

/** Validação humana: só princípios do próprio usuário mudam de estado. */
export const reviewPrinciple = createServerFn({ method: "POST" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => z.object({ id: z.string().uuid(), status: z.enum(["approved", "rejected"]) }).parse(d))
  .handler(async ({ data, context }) => {
    const { error } = await context.supabase.from("knowledge_principles").update({ status: data.status }).eq("id", data.id).eq("user_id", context.userId);
    if (error) throw new Error("Não foi possível revisar o princípio");
    return { ok: true };
  });
