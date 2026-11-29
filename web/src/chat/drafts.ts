const drafts = new Map<string, string>();
let generation = 0;

export function draftGeneration() {
  return generation;
}

export function readDraft(key: string) {
  return drafts.get(key) ?? "";
}

export function writeDraft(key: string, value: string, expectedGeneration: number) {
  if (expectedGeneration === generation) drafts.set(key, value);
}

export function clearChatDrafts() {
  generation += 1;
  drafts.clear();
}
