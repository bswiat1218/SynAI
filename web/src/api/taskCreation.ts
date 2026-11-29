export type TaskCreationAttempt = {
  projectId: string; snapshotId: string; targetId: string; goal: string; idempotencyKey: string;
};

const STORAGE_KEY = "synai:pending-task-creation:v1";
const ID = /^[a-f0-9]{32}$/;
const BINDING = /^[a-f0-9]{64}$/;
const KEY = /^[A-Za-z0-9_-]{16,128}$/;

export function readPendingTask(binding: string): { kind: "empty" | "foreign" } | { kind: "owned"; attempt: TaskCreationAttempt } {
  const raw = sessionStorage.getItem(STORAGE_KEY);
  if (raw === null) return { kind: "empty" };
  if (raw.length > 131072) throw new Error("Stored task-creation state is too large.");
  const value: unknown = JSON.parse(raw);
  if (!value || typeof value !== "object" || !("binding" in value) || typeof value.binding !== "string"
    || !BINDING.test(value.binding)) throw new Error("Stored task-creation state is invalid.");
  if (value.binding !== binding) return { kind: "foreign" };
  if (!("attempt" in value) || !value.attempt || typeof value.attempt !== "object") {
    throw new Error("Stored task-creation state is invalid.");
  }
  const attempt = value.attempt;
  if (!("projectId" in attempt) || typeof attempt.projectId !== "string" || !ID.test(attempt.projectId)
    || !("snapshotId" in attempt) || typeof attempt.snapshotId !== "string" || !ID.test(attempt.snapshotId)
    || !("targetId" in attempt) || typeof attempt.targetId !== "string" || !ID.test(attempt.targetId)
    || !("goal" in attempt) || typeof attempt.goal !== "string" || !attempt.goal.trim() || attempt.goal.length > 16384
    || !("idempotencyKey" in attempt) || typeof attempt.idempotencyKey !== "string" || !KEY.test(attempt.idempotencyKey)) {
    throw new Error("Stored task-creation state is invalid.");
  }
  return { kind: "owned", attempt: {
    projectId: attempt.projectId, snapshotId: attempt.snapshotId, targetId: attempt.targetId,
    goal: attempt.goal, idempotencyKey: attempt.idempotencyKey,
  } };
}

export function savePendingTask(binding: string, attempt: TaskCreationAttempt) {
  if (readPendingTask(binding).kind !== "empty") throw new Error("Another task creation is unresolved.");
  sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ binding, attempt }));
}

export function verifyPendingTask(binding: string, attempt: TaskCreationAttempt) {
  const pending = readPendingTask(binding);
  if (pending.kind !== "owned" || pending.attempt.idempotencyKey !== attempt.idempotencyKey
    || pending.attempt.projectId !== attempt.projectId || pending.attempt.snapshotId !== attempt.snapshotId
    || pending.attempt.targetId !== attempt.targetId || pending.attempt.goal !== attempt.goal) {
    throw new Error("Stored task-creation state changed.");
  }
}

export function clearPendingTask(binding: string, attempt: TaskCreationAttempt) {
  verifyPendingTask(binding, attempt);
  sessionStorage.removeItem(STORAGE_KEY);
}
