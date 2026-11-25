import { countWords } from "@/lib/duration";

/** One optional repair; a provider failure must never discard the initial script. */
export async function refineScriptOnce<T extends { scenes: { narration: string }[] }>(
  initial: T,
  needed: boolean,
  refine: (current: T) => Promise<T>,
): Promise<T> {
  if (!needed) return initial;
  try {
    const candidate = await refine(initial);
    return countWords(candidate.scenes) > countWords(initial.scenes) ? candidate : initial;
  } catch {
    return initial;
  }
}