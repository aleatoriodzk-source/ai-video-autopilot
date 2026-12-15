CREATE FUNCTION public.stage5_media_ready(pid uuid) RETURNS boolean LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
 SELECT EXISTS (SELECT 1 FROM public.scenes WHERE production_id = pid)
 AND NOT EXISTS (
   SELECT 1 FROM public.scenes s LEFT JOIN public.assets a ON a.id = s.asset_id
   WHERE s.production_id = pid AND (s.status IS DISTINCT FROM 'visual_ok' OR a.id IS NULL
     OR a.user_id IS DISTINCT FROM s.user_id OR a.kind NOT IN ('image','video')
     OR (NULLIF(a.local_path,'') IS NULL AND NULLIF(a.storage_path,'') IS NULL))
 );
$$;
REVOKE ALL ON FUNCTION public.stage5_media_ready(uuid) FROM PUBLIC, anon, authenticated;

CREATE FUNCTION public.stage5_partial_guard() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE pid uuid; parent public.productions%ROWTYPE; ready boolean;
BEGIN
 IF TG_TABLE_NAME = 'scenes' THEN
   pid := COALESCE(NEW.production_id, OLD.production_id);
   SELECT * INTO parent FROM public.productions WHERE id = pid FOR UPDATE;
   -- Scene media cannot change underneath an active render; edits remain allowed after pause/completion.
   IF TG_OP = 'DELETE' OR (TG_OP = 'UPDATE' AND (NEW.asset_id IS DISTINCT FROM OLD.asset_id OR NEW.status IS DISTINCT FROM OLD.status)) OR TG_OP = 'INSERT' THEN
     IF parent.status = 'rendering' OR (parent.status = 'running' AND parent.current_step IN ('scenes','captions','audio','render','validate')) THEN
       RAISE EXCEPTION 'Etapa 5: pause a produção antes de alterar mídia durante a renderização' USING ERRCODE = '23514';
     END IF;
   END IF;
   IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
   RETURN NEW;
 END IF;
 IF TG_TABLE_NAME = 'jobs' THEN
   pid := NEW.production_id;
   IF pid IS NULL OR NEW.type <> 'production' THEN RETURN NEW; END IF;
   SELECT * INTO parent FROM public.productions WHERE id = pid FOR UPDATE;
   ready := public.stage5_media_ready(pid);
   IF NOT ready THEN
     IF NEW.status IN ('rendering','done') OR NEW.step IN ('scenes','captions','audio','render','validate') OR 'visuals' = ANY(NEW.completed_steps) THEN
       NEW.completed_steps := ARRAY(SELECT x FROM unnest(NEW.completed_steps) x WHERE x NOT IN ('visuals','scenes','captions','audio','render','validate'));
       IF NEW.status NOT IN ('queued','paused','cancelled','failed') THEN NEW.status := 'awaiting_review'; END IF;
       NEW.step := 'visuals';
       NEW.wait_reason := 'Etapa 5 incompleta: revise as cenas pendentes ou sem mídia válida';
       UPDATE public.productions SET status = 'awaiting_review', current_step = 'visuals' WHERE id = pid;
     END IF;
   END IF;
   RETURN NEW;
 END IF;
 -- An UPDATE already holds the production row lock. Scene media writers use that same lock.
 IF TG_TABLE_NAME = 'productions' THEN
   IF NEW.status IN ('rendering','rendered','done') OR (NEW.status = 'running' AND NEW.current_step IN ('scenes','captions','audio','render','validate')) OR NEW.output_path IS DISTINCT FROM OLD.output_path THEN
     IF NOT public.stage5_media_ready(NEW.id) THEN
       IF NEW.output_path IS DISTINCT FROM OLD.output_path THEN
         RAISE EXCEPTION 'Etapa 5 incompleta: publicação do vídeo bloqueada' USING ERRCODE = '23514';
       END IF;
       NEW.status := 'awaiting_review'; NEW.current_step := 'visuals';
     END IF;
   END IF;
   RETURN NEW;
 END IF;
 RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION public.stage5_partial_guard() FROM PUBLIC, anon, authenticated;
CREATE TRIGGER stage5_scene_media_lock BEFORE INSERT OR UPDATE OR DELETE ON public.scenes FOR EACH ROW EXECUTE FUNCTION public.stage5_partial_guard();
CREATE TRIGGER stage5_job_completion_guard BEFORE INSERT OR UPDATE ON public.jobs FOR EACH ROW EXECUTE FUNCTION public.stage5_partial_guard();
CREATE TRIGGER stage5_production_completion_guard BEFORE UPDATE ON public.productions FOR EACH ROW EXECUTE FUNCTION public.stage5_partial_guard();