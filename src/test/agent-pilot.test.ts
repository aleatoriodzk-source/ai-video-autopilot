import { beforeEach, expect, it, vi } from 'vitest';
import { Route } from '@/routes/api/public/agent';

// Real HTTP handler with in-memory database and AI task doubles. No live requests.
const state = vi.hoisted(() => ({ pilot: true, job: true, filters: [] as [string, unknown][],
  patches: [] as Record<string, unknown>[], ai: vi.fn() }));
vi.mock('@tanstack/react-router', () => ({ createFileRoute: () => (options: unknown) => options }));
vi.mock('@/server/tasks.server', () => ({ runScript: state.ai, runIdeas: state.ai, runImage: state.ai,
  runCheckImage: state.ai, runMatchShots: state.ai }));
vi.mock('@/integrations/supabase/client.server', () => ({ supabaseAdmin: {
  from(table: string) {
    const result = { data: table === 'agents' ? { id: 'agent', user_id: 'owner', revoked: false } :
      state.job ? { id: '00000000-0000-4000-8000-000000000001', user_id: 'owner', status: 'running',
        payload: { pilot_mode: state.pilot, stop_after: 'visuals' } } : null };
    const chain = { select: () => chain, update: (patch: Record<string, unknown>) => {
      if (table === 'jobs') state.patches.push(patch); return chain;
    },
      eq: (key: string, value: unknown) => { if (table === 'jobs') state.filters.push([key, value]); return chain; },
      maybeSingle: async () => result,
      single: async () => result,
      then: (resolve: (r: typeof result) => unknown) => Promise.resolve(result).then(resolve) };
    return chain;
  },
} }));
const post = (Route as unknown as { server: { handlers: { POST: (arg: { request: Request }) => Promise<Response> } } }).server.handlers.POST;
beforeEach(() => { state.pilot = true; state.job = true; state.filters = []; state.patches = []; state.ai.mockReset(); });

it.each(['ai_script', 'ai_ideas', 'ai_image', 'ai_match_shots', 'ai_analyze', 'ai_future', 'check_image'])
  ('bloqueia %s pelo job armazenado antes de chamar IA', async action => {
    const response = await post({ request: new Request('http://localhost/api/public/agent', {
      method: 'POST', headers: { authorization: `Bearer ${'test-only-credential'.repeat(3)}`, 'content-type': 'application/json' },
      body: JSON.stringify({ action, job_id: '00000000-0000-4000-8000-000000000001', pilot_mode: false }),
    }) });
    expect(response.status).toBe(403);
    expect(await response.json()).toMatchObject({ blocked: true });
    expect(state.filters).toContainEqual(['user_id', 'owner']);
    expect(state.ai).not.toHaveBeenCalled();
  });

it('não aceita job ausente para contornar a proteção', async () => {
  state.job = false;
  const response = await post({ request: new Request('http://localhost/api/public/agent', {
    method: 'POST', headers: { authorization: `Bearer ${'test-only-credential'.repeat(3)}` },
    body: JSON.stringify({ action: 'check_image', job_id: '00000000-0000-4000-8000-000000000001' }),
  }) });
  expect(response.status).toBeGreaterThanOrEqual(400);
  expect(state.ai).not.toHaveBeenCalled();
});

it('progresso do agente não remove as travas persistidas do piloto', async () => {
  const response = await post({ request: new Request('http://localhost/api/public/agent', {
    method: 'POST', headers: { authorization: `Bearer ${'test-only-credential'.repeat(3)}` },
    body: JSON.stringify({ action: 'update_job', job_id: '00000000-0000-4000-8000-000000000001',
      patch: { payload: { pilot_mode: false, stop_after: 'render', retry_at: 'test' } } }),
  }) });
  expect(response.status).toBe(200);
  expect(state.patches[0]?.['payload']).toEqual({ pilot_mode: true, stop_after: 'visuals', retry_at: 'test' });
});
