import { createServerFn } from "@tanstack/react-start";
import { z } from "zod";
import { requireSupabaseAuth } from "@/integrations/supabase/auth-middleware";
import { buildPlan, readPlan, lockSceneMedia, applySceneChoices, ProductionPlan, type PlanRead } from "./production-plan";

async function load(supabase: any, productionId: string) {
  const { data: prod, error } = await supabase.from("productions").select("id,aspect,style_id,reference_id,settings,production_plan,style_profiles(profile)").eq("id", productionId).maybeSingle();
  if (error || !prod) throw new Error("Produção não encontrada");
  const { data: scenes } = await supabase.from("scenes").select("idx,narration,caption,duration_s,audio_duration_s,motion,transition,sfx,asset_id,status").eq("production_id", productionId).order("idx");
  return { prod, scenes: scenes ?? [], profile: prod.style_profiles?.profile ?? null };
}

const Id = z.object({ productionId: z.string().uuid() });

export const getProductionPlan = createServerFn({ method: "GET" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => Id.parse(d))
  .handler(async ({ data, context }): Promise<PlanRead> => {
    const { prod, scenes, profile } = await load(context.supabase, data.productionId);
    return readPlan(prod, scenes, profile);
  });

/** Gera (ou regenera) o plano pelo Creative Director, preservando escolhas manuais. */
export const generateProductionPlan = createServerFn({ method: "POST" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => Id.parse(d))
  .handler(async ({ data, context }) => {
    const { prod, scenes, profile } = await load(context.supabase, data.productionId);
    const prev = readPlan(prod, scenes, profile);
    const plan = ProductionPlan.parse(buildPlan(prod, scenes, profile, prev.origin === "stored_v2" ? prev.plan : null));
    const { error } = await context.supabase.from("productions").update({ production_plan: plan }).eq("id", prod.id);
    if (error) throw new Error("Não foi possível salvar o plano");
    return { plan };
  });

export const lockPlanSceneMedia = createServerFn({ method: "POST" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => Id.extend({ idx: z.number().int().min(0), assetId: z.string().uuid().nullable(), branch: z.enum(["A", "B"]).nullable() }).parse(d))
  .handler(async ({ data, context }) => {
    const { prod, scenes, profile } = await load(context.supabase, data.productionId);
    const plan = ProductionPlan.parse(lockSceneMedia(readPlan(prod, scenes, profile).plan, data.idx, data.assetId, data.branch));
    const { error } = await context.supabase.from("productions").update({ production_plan: plan }).eq("id", prod.id);
    if (error) throw new Error("Não foi possível salvar a escolha");
    return { plan };
  });

const Choice = z.object({ idx: z.number().int().min(0), asset_id: z.string().nullable(), branch: z.enum(["A", "B"]).nullable(), locked: z.boolean() });

/** Autosave do NLE: aplica as escolhas sobre o plano mais recente (nunca sobre uma cópia velha). */
export const savePlanChoices = createServerFn({ method: "POST" })
  .middleware([requireSupabaseAuth])
  .inputValidator((d) => Id.extend({ choices: z.array(Choice).max(500) }).parse(d))
  .handler(async ({ data, context }) => {
    const { prod, scenes, profile } = await load(context.supabase, data.productionId);
    const plan = ProductionPlan.parse(applySceneChoices(readPlan(prod, scenes, profile).plan, data.choices));
    const { error } = await context.supabase.from("productions").update({ production_plan: plan }).eq("id", prod.id);
    if (error) throw new Error("Não foi possível salvar as escolhas");
    return { revision: plan.revision };
  });
