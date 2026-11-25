import { describe, expect, it, vi } from "vitest";
import { refineScriptOnce } from "@/server/script-refinement.server";

const script = (n: number) => ({ scenes: [{ narration: Array(n).fill("palavra").join(" ") }] });
describe("reparo único do roteiro", () => {
  it("preserva geração inicial se ampliação falha", async () => {
    const original = script(150);
    const repair = vi.fn().mockRejectedValue(new Error("429"));
    expect(await refineScriptOnce(original, true, repair)).toBe(original);
    expect(repair).toHaveBeenCalledTimes(1);
  });
  it("não chama IA quando não precisa ampliar", async () => {
    const repair = vi.fn();
    const original = script(220);
    expect(await refineScriptOnce(original, false, repair)).toBe(original);
    expect(repair).not.toHaveBeenCalled();
  });
  it("aceita ampliação e rejeita perda de conteúdo", async () => {
    expect(await refineScriptOnce(script(150), true, async () => script(220))).toEqual(script(220));
    const original = script(220);
    expect(await refineScriptOnce(original, true, async () => script(100))).toBe(original);
  });
});