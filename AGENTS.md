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

- Etapa 5 selection rules (relevance/homonyms, progressive queries, 9:16 frame budget, caption contrast) live in agent/selection_rules.py; checkpoints adopt a published visual_ok scene with a valid local file only when it has no journal and no explicit request (manual media, editor research, locked choice); a journal with another signature is discarded and the scene reselected — never silently reuse a result that does not match the current scene.
- Stage 5 tracks used media per canonical source and time interval (visuals.UsedIntervals + selection_rules.canonical_source): a video serves several scenes in distinct intervals, failed sources are blocked for the run, and a scene never borrows another scene's photo — reuse without repetition or fake success.
- production_plan v2 (src/lib/production-plan.ts, Zod) is the single direction contract, stored in productions.production_plan; NULL/invalid plans are derived from scenes on read and never written back, and manual_lock scenes are never overwritten by automatic regeneration — keeps old productions working and protects manual choices.
- The Creative Director (buildPlan) is deterministic (DNA v2 + user overrides + defaults, no AI call); the agent validates the plan in agent/production_plan.py and falls back to the scene path when invalid — zero extra cost and no crash on bad plans.
- NLE A/B choices autosave via savePlanChoices (src/lib/creative-director.functions.ts), applied with applySceneChoices on the latest stored plan, never on a stale client copy — avoids overwriting agent updates.
- Editor research queries live in productions.settings.scene_research and a locked B choice enters the scene checkpoint signature only when present — only the changed scenes are redone and old productions keep their checkpoints.
- The plan drives the render only for a scene's `user_set` fields (crop/motion/transition_in via savePlanFraming → agent/plan_render.py); others keep the DNA path — old productions unchanged.
- final_mix loudnorms the whole mix; step_validate measures fps/LUFS on the final MP4 (LUFS drift = warning).
- Library picks reach productions.settings only via libraryToSettings and live in user_settings.data.biblioteca; sfx_kinds apply only without a reference SFX kit — reference DNA wins.
- Block B: principles in knowledge_principles (user_id NULL = curated) via src/lib/knowledge.ts; channel scope = same owner+reference, feedback only adds `candidate` rows until reviewPrinciple — isolation + human-validated learning.
- runScript stores script.writer and a fresh plan with optional scene.direction (agent ignores it) — Block A render unchanged.
- Stage 5 YouTube queries: name_phrases strips PT verbs/function words that open a sentence; _yt_searches quotes only 2+-word entities; animation negatives (_NEG/BANNED_TITLE) are dropped only when anim_niche(topic/DNA) says HQ/anime/animation — avoids empty searches without loosening other niches.
- Stage 5 window quality rejects uniform black, exact freezing and insufficient duration without penalizing darkness or low motion; signal statistics are technical checks, never semantic proof of entity/action or intro recognition.
- YouTube candidate eligibility uses contextual whole-identity aliases plus work/universe/action metadata in selection_rules; selection.visual_verified stays false because metadata and signalstats cannot establish visual semantics.
- YouTube extraction uses a pinned isolated runtime published by an atomic pointer only after yt-dlp/EJS/Deno health checks; startup never upgrades the active environment or reinstalls all dependencies.
- International scene queries translate a bounded visual vocabulary and preserve scene identities/years; unknown prose is not silently treated as translated English.

- Script generation and its single expansion reuse the same complete creative request; oversized DNA is rejected before AI, never sliced — prevents identity loss across calls.

- Stage 5 partial failures stop automatic jobs in awaiting_review without completing visuals; database triggers serialize scene media writes with render/completion gates on the production row to prevent incomplete success.
- verify_scene_media is authorized only by the server: the env allowlist, or the owner's stored settings (ai.verify_media) on a non-pilot job; the agent enables the verifier from heartbeat settings unless config.json carries a boolean temporal_verify, and VerifyClient stops calling after a run-wide block (auth, quota, budget) — the agent can never unlock AI calls and blocked runs do not waste requests.
