import { afterEach, describe, expect, it, vi } from "vitest";
import { aiJson, providerOrder } from "@/server/ai.server";

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); });

it("429 alterna duas chaves uma vez e segue ao próximo provedor", async () => {
  vi.stubEnv("GEMINI_API_KEY", "");
  const request = vi.fn().mockResolvedValueOnce(new Response("quota", { status: 429 }))
    .mockResolvedValueOnce(new Response("quota", { status: 429 }))
    .mockResolvedValueOnce(new Response(JSON.stringify({ choices: [{ message: { content: '{"ok":true}' } }] })));
  vi.stubGlobal("fetch", request);
  const result = await aiJson({ system: "JSON", user: "ok", schemaName: "teste", schema: {}, provider: "gemini", keys: { gemini: "test-key-one-123,test-key-two-456", openai: "test-openai" } });
  expect(result.provider).toBe("openai");
  expect(request).toHaveBeenCalledTimes(3);
  const first = request.mock.calls[0]?.[1] as RequestInit;
  const second = request.mock.calls[1]?.[1] as RequestInit;
  expect(new Headers(first.headers).get("x-goog-api-key")).not.toBe(new Headers(second.headers).get("x-goog-api-key"));
});

describe("escolha de IA", () => {
  it("usa a IA escolhida primeiro e as outras chaves como reserva", () => {
    expect(providerOrder("anthropic", { gemini: "g", anthropic: "a" })).toEqual(["anthropic", "gemini", "lovable"]);
  });
  it("ignora IA escolhida sem chave", () => {
    expect(providerOrder("openai", { gemini: "g" })).toEqual(["gemini", "lovable"]);
  });
  it("créditos da plataforma só quando escolhidos ou como último recurso", () => {
    expect(providerOrder("lovable", { gemini: "g" })).toEqual(["lovable", "gemini"]);
  });
});

import { friendlyError } from "@/lib/friendly-error";
describe("mensagens de erro", () => {
  it("503 vira IA sobrecarregada", () => {
    expect(friendlyError("Gemini respondeu 503: overloaded")?.title).toBe("A IA está sobrecarregada");
  });
  it("402 manda salvar chave própria", () => {
    expect(friendlyError("402 Not enough credits")?.title).toBe("Créditos da plataforma acabaram");
  });
});

import { scriptIsShort } from "@/lib/duration";
describe("duração do roteiro", () => {
  const scene = (n: number) => ({ narration: Array(n).fill("palavra").join(" ") });
  it("roteiro de 1 minuto com 100 palavras é curto e precisa ampliar", () => {
    expect(scriptIsShort([scene(100)], 60)).toBe(true);
  });
  it("roteiro de 1 minuto com 150 palavras está bom", () => {
    expect(scriptIsShort([scene(150)], 60)).toBe(false);
  });
});
