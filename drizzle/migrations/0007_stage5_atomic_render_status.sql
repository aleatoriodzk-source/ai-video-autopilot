CREATE FUNCTION public.stage5_sync_render_status() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
 IF NEW.type = 'production' AND NEW.production_id IS NOT NULL AND
   (NEW.status IN ('rendering','done') OR (NEW.status = 'running' AND NEW.step IN ('scenes','captions','audio','render','validate'))) THEN
   UPDATE public.productions SET status = NEW.status, current_step = NEW.step WHERE id = NEW.production_id;
 END IF;
 RETURN NEW;
END;
$$;
REVOKE ALL ON FUNCTION public.stage5_sync_render_status() FROM PUBLIC, anon, authenticated;
CREATE TRIGGER stage5_atomic_render_status AFTER INSERT OR UPDATE ON public.jobs FOR EACH ROW EXECUTE FUNCTION public.stage5_sync_render_status();