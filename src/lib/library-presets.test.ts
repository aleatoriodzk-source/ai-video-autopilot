import { describe, expect, it } from "vitest";
import { libraryToSettings } from "./library-presets";

describe("Biblioteca → produção", () => {
  it("leva filtro, legenda, SFX escolhidos e volume da trilha", () => {
    const s = libraryToSettings({ color: "noir", caption: "capcut-bebas", sfx: ["whoosh", "drop"], duckDb: -22 }, "auto");
    expect(s).toEqual({ color_grade: "noir", caption_resolved: "capcut-bebas", sfx_kinds: ["whoosh", "impact"], music_db: -22 });
  });
  it("natural não manda filtro e legenda manual do formulário vence a Biblioteca", () => {
    const s = libraryToSettings({ color: "natural", caption: "neon" }, "hormozi");
    expect(s["color_grade"]).toBeUndefined();
    expect(s["caption_resolved"]).toBeUndefined();
  });
  it("limita o volume da trilha entre -30 e -10 dB", () => {
    expect(libraryToSettings({ duckDb: 5 }, "auto")["music_db"]).toBe(-10);
    expect(libraryToSettings({ duckDb: -80 }, "auto")["music_db"]).toBe(-30);
  });
});
