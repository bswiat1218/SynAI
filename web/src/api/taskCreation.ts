import { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest, currentSessionGeneration } from "./client";
import type { ProductionTaskCreationResponse } from "./contracts";

export type TaskCreationAttempt = {
  projectId: string; snapshotId: string; targetId: string; goal: string; idempotencyKey: string;
  generation: number;
};

function parseRecovery(value: unknown): ProductionTaskCreationResponse {
  if (!value || typeof value !== "object" || !("generation" in value) || !("pending" in value)
    || typeof value.generation !== "number" || !Number.isSafeInteger(value.generation) || value.generation < 0) {
    throw new Error("Task creation recovery response is invalid.");
  }
  if (value.pending === null) return { generation: value.generation, pending: null };
  const pending = value.pending;
  const id = /^[a-f0-9]{32}$/;
  if (!pending || typeof pending !== "object"
    || !("task_id" in pending) || typeof pending.task_id !== "string" || !id.test(pending.task_id)
    || !("project_id" in pending) || typeof pending.project_id !== "string" || !id.test(pending.project_id)
    || !("snapshot_id" in pending) || typeof pending.snapshot_id !== "string" || !id.test(pending.snapshot_id)
    || !("target_id" in pending) || typeof pending.target_id !== "string" || !id.test(pending.target_id)
    || !("goal" in pending) || typeof pending.goal !== "string" || pending.goal.length === 0
    || pending.goal.length > 32768 || Array.from(pending.goal).length > 16384
    || !("idempotency_key" in pending) || typeof pending.idempotency_key !== "string"
    || !/^[A-Za-z0-9_.:-]{8,128}$/.test(pending.idempotency_key)) {
    throw new Error("Task creation recovery response is invalid.");
  }
  return { generation: value.generation, pending: {
    task_id: pending.task_id, project_id: pending.project_id, snapshot_id: pending.snapshot_id,
    target_id: pending.target_id, goal: pending.goal, idempotency_key: pending.idempotency_key,
  } };
}

export async function readTaskCreationRecovery(binding: string, signal: AbortSignal) {
  return parseRecovery(await apiRequest<unknown>("/api/v1/production-task-creation", {
    signal, headers: { "X-SynAI-Session-Binding": binding },
  }));
}

export function useTaskCreationRecovery(binding: string | null) {
  const [state, setState] = useState<ProductionTaskCreationResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [stateBinding, setStateBinding] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const latest = useRef<{ binding: string; state: ProductionTaskCreationResponse } | null>(null);
  const sequence = useRef(0);
  const current = useCallback(
    () => latest.current?.binding === binding ? latest.current.state : null,
    [binding],
  );
  const refresh = useCallback((acknowledged?: { binding: string; taskId: string; generation: number }) => {
    sequence.current += 1;
    if (acknowledged?.generation === Number.MAX_SAFE_INTEGER && latest.current?.binding === acknowledged.binding
      && latest.current.state.generation === acknowledged.generation
      && latest.current.state.pending?.task_id === acknowledged.taskId) {
      latest.current = null;
    }
    setState(null);
    setError(null);
    setRevision((value) => value + 1);
  }, []);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let timeout: number | undefined;
    let controller: AbortController | undefined;
    if (!binding) {
      setState(null);
      setError("Session binding is unavailable.");
      return;
    }
    const poll = async () => {
      const request = ++sequence.current;
      const session = currentSessionGeneration();
      controller = new AbortController();
      const current = controller;
      try {
        const deadline = new Promise<never>((_, reject) => {
          timeout = window.setTimeout(() => {
            reject(new Error("Task creation recovery timed out."));
            current.abort();
          }, 8000);
        });
        const result = await Promise.race([
          readTaskCreationRecovery(binding, current.signal),
          deadline,
        ]);
        if (!active || request !== sequence.current || session !== currentSessionGeneration()) return;
        const previous = latest.current?.binding === binding ? latest.current.state : null;
        if (previous && (result.generation < previous.generation
          || (result.generation === previous.generation && previous.pending !== null
            && JSON.stringify(result.pending) !== JSON.stringify(previous.pending)))) {
          throw new Error("A stale task creation recovery response was rejected. Reload this tab to recheck the server record.");
        }
        latest.current = { binding, state: result };
        setState(result);
        setStateBinding(binding);
        setError(null);
      } catch (cause) {
        if (active && request === sequence.current && session === currentSessionGeneration()) {
          setError(cause instanceof Error ? cause.message : "Task creation recovery is unavailable.");
          setStateBinding(binding);
        }
      } finally {
        window.clearTimeout(timeout);
        if (active) timer = window.setTimeout(() => void poll(), 10_000);
      }
    };
    void poll();
    return () => {
      active = false;
      controller?.abort();
      window.clearTimeout(timeout);
      window.clearTimeout(timer);
    };
  }, [binding, revision]);

  return { state: stateBinding === binding ? state : null, error: stateBinding === binding ? error : null, current, refresh };
}
