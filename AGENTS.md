<!-- LOVABLE:BEGIN -->
> [!IMPORTANT]
> This project is connected to [Lovable](https://lovable.dev). Avoid rewriting
> published git history — force pushing, or rebasing/amending/squashing commits
> that are already pushed — as it rewrites history on Lovable's side and the
> user will likely lose their project history.
>
> Commits you push to the connected branch sync back to Lovable and show up in
> the editor, so keep the branch in a working state.
<!-- LOVABLE:END -->
- Server function files (*.functions.ts) live in src/lib, never src/server — src/server is blocked from the browser bundle.
- Structured style profiles (v2) live in src/lib/style-profile.ts and are stored inside the existing style_profiles.profile JSON under `structured`, keeping legacy fields; always read via readStyleProfile — avoids destructive migrations.
- Renderer style (agent/style_apply.py) resolves params with precedence: cost/safety lock > explicit user (edited scenes, sfx off, manual caption, settings.user_overrides) > v2 profile traits (measured high/medium; inferred only medium+, flagged) > legacy DNA > defaults; without a v2 profile the legacy path runs unchanged — keeps old productions working.
- resolveStyleLink selects newest completed valid V2 within the same owner/reference, validates and preserves pins, persists only unrendered unlinked productions, and flags expected DNA missing — prevents cross-reference drift and silent defaults.
- Every agent file imported at runtime must also be in public/downloads/agente-estudio-windows.zip (root entries) — the Windows agent runs from that zip.
- Render uses WAV scene durations, cumulative frame boundaries and outgoing overlap handles; final_mix checks AV drift, mixes to WAV separately, then muxes to voice duration — avoids truncation and FFmpeg 8 loudnorm timestamp gaps.
- Renderer checks must measure the final MP4 (shots, decoded audio, burned captions), not the plan or the ASS file — receiving a parameter is not proof it was applied.
- agent/audit.py compares the final MP4 (forensics) with the v2 reference in 7 dimensions without any fidelity score, and step_validate re-renders only failing scenes (max 2 attempts) by invalidating their clip cache; results go in productions.validation.audit (no schema change).

- Visual selection runs bounded scene workers with scene-owned files and a shared FFmpeg semaphore; collect failures before advancing so an incomplete scene cannot masquerade as success.
- Automatic/manual/reference Stage 5 selections use per-scene atomic local journals and staging, fingerprinted inputs and media hashes; publish valid replacements before removing obsolete media, resume unfinished registration without repeating downloads, and journal trims so resume cannot cut a clip twice.
- Agent HTTP sessions are thread-local; scene workers never share a requests.Session.
- Script refinement: max one repair, keep the first script on failure; exhausted rate-limited keys are skipped.

- Etapa 5 selection rules (relevance/homonyms, progressive queries, 9:16 frame budget, caption contrast) live in agent/selection_rules.py; checkpoints also adopt scenes published as visual_ok with a valid local file — avoids re-downloading finished scenes after signature changes.
- Stage 5 web photos must pass selection_rules.relevance (commercial/watermark gates, full identity or surname, historical conflict check) before download; full identities bypass only profession guesses, never commerce or historical gates. Candidates from scene_queries are compared (exact > generic > score) and reasons are stored in assets.meta.selection — downloading HD is not proof of relevance. Queries never borrow words from the video title or drop the surname.
- Stage 5 public image search preserves result titles, source pages and candidate-owned original/preview URLs; provider-wide pacing and cooldown apply across scene workers. When the original fails, a sharp preview (shorter side >= 400px) may be Lanczos-upscaled and is tagged preview_upscaled; smaller previews are rejected — user prefers a usable photo over an empty scene.
- Stage 5 never stops the whole production for exhausted searches (NoMedia): the scene borrows the nearest approved media with meta.needs_review; only network/panel failures raise "Etapa 5 incompleta" for scene-only retry — avoids the 60 s queue loop.
- Vertical scenes never discard a relevant 16:9 photo: over budget or in the hook it is converted to vertical over a blurred copy; the hook insists on clips (up to 5 YouTube candidates) unless the channel is image-only — the reference DNA decides media type.
- visuals.CANCEL kills tracked child processes on pause/cancel so the next job starts at once.
- production_plan v2 (src/lib/production-plan.ts, Zod) is the single direction contract, stored in productions.production_plan; NULL/invalid plans are derived from scenes on read and never written back, and manual_lock scenes are never overwritten by automatic regeneration — keeps old productions working and protects manual choices.
- The Creative Director (buildPlan) is deterministic (DNA v2 + user overrides + defaults, no AI call); the agent validates the plan in agent/production_plan.py and falls back to the scene path when invalid — zero extra cost and no crash on bad plans.
- NLE A/B choices autosave via savePlanChoices (src/lib/creative-director.functions.ts), applied with applySceneChoices on the latest stored plan, never on a stale client copy — avoids overwriting agent updates.
- Stage 5 publishes A/B options once per run via the agent action plan_options (agent/plan_options.py + mergeAgentOptions): A = approved media, B = cinematic edit found by metadata only (lazy download when chosen), never a duplicate of A — avoids races between scene workers and extra downloads.
- Editor research queries live in productions.settings.scene_research and a locked B choice enters the scene checkpoint signature only when present — only the changed scenes are redone and old productions keep their checkpoints.
- The plan drives the render only for a scene's `user_set` fields (crop/motion/transition_in via savePlanFraming → agent/plan_render.py); others keep the DNA path — old productions unchanged.
- final_mix loudnorms the whole mix; step_validate measures fps/LUFS on the final MP4 (LUFS drift = warning).
- Library picks reach productions.settings only via libraryToSettings and live in user_settings.data.biblioteca; sfx_kinds apply only without a reference SFX kit — reference DNA wins.
- Block B: principles in knowledge_principles (user_id NULL = curated) via src/lib/knowledge.ts; channel scope = same owner+reference, feedback only adds `candidate` rows until reviewPrinciple — isolation + human-validated learning.
- runScript stores script.writer and a fresh plan with optional scene.direction (agent ignores it) — Block A render unchanged.
