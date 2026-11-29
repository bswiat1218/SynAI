import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { Button } from "./components/ui/button";
import { MessageContent } from "./components/MessageContent";

const sessionBinding = "1".repeat(64);
const approvedTaskAuthority = {
  image_profile_id: "python-dev",
  plan: { goal: "Fix calculation" },
  approval: {
    approval_id: "e".repeat(32), decision: "approved", plan_digest: "d".repeat(64),
    authority_digest: "f".repeat(64), image_profile_id: "python-dev", expires_at: 4_000_000_000, scope: {},
  },
};

function jsonResponse(body: unknown, status = 200) {
  if (body && typeof body === "object" && !("session_binding" in body)
    && (("authenticated" in body && body.authenticated === true) || "csrf_token" in body)) {
    body = { ...body, session_binding: sessionBinding };
  }
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderRoute(path: string, defaultRecovery = true) {
  if (defaultRecovery) {
    const fetch = globalThis.fetch;
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      String(input).endsWith("/api/v1/production-task-creation")
        ? Promise.resolve(jsonResponse({ generation: 0, pending: null }))
        : fetch(input, init));
  }
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  );
}

function authenticatedApi() {
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input);
    if (url.endsWith("/api/v1/auth/session")) {
      return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
    }
    if (url.endsWith("/api/v1/auth/csrf")) {
      return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
    }
    if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [] });
    if (url.endsWith("/api/v1/projects")) return jsonResponse({ projects: [] });
    if (url.endsWith("/api/v1/devices")) return jsonResponse({ devices: [] });
    if (url.endsWith("/api/v1/devices/pairing-challenges")) {
      return jsonResponse({
        challenge_id: "a".repeat(32),
        challenge_secret: "one-time-pairing-secret",
        expires_at: 1_900_000_000,
        protocol_versions: [1],
      }, 201);
    }
    if (url.endsWith("/api/v1/models")) return jsonResponse({ models: [] });
    if (url.endsWith("/api/v1/execution-targets")) return jsonResponse({ available: false });
    if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
      schema_version: 1, admission_available: false, execution_available: false,
      reason: "production_broker_not_qualified",
    });
    if (/\/api\/v1\/logical-projects\/[^/]+\/bindings$/.test(url)) return jsonResponse({ bindings: [] });
    if (/\/api\/v1\/logical-projects\/[^/]+\/snapshots$/.test(url)) return jsonResponse({ snapshots: [] });
    if (/\/api\/v1\/logical-projects\/[^/]+\/tasks$/.test(url)) return jsonResponse({ tasks: [], execution_available: false });
    if (/\/api\/v1\/logical-projects\/[^/]+$/.test(url)) {
      return jsonResponse({ id: "00000000000000000000000000000000", name: "Test project", created_at: 1_700_000_000 });
    }
    return jsonResponse({ conversations: [] });
  }));
}

describe("SynAI web foundation", () => {
  it("keeps the task draft unsent and presents uncertain production tasks separately", async () => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ schema_version: 1, admission_available: false, execution_available: false, reason: "production_broker_not_qualified" });
      if (url.endsWith(`/logical-projects/${project}/snapshots`)) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1_700_000_000 }] });
      if (url.endsWith(`/logical-projects/${project}/production-tasks`)) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "uncertain", state_version: 9,
        failure_code: "execution_uncertain", created_at: 1_700_000_000, updated_at: 1_700_000_000,
      }] });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText(/Production Broker qualification/)).toBeInTheDocument();
    expect(await screen.findByText("Uncertain — operator intervention required")).toBeInTheDocument();
    expect(screen.getByText("Select this task to inspect operator reconciliation.")).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    expect(screen.getByRole("button", { name: /Create task/ })).toBeDisabled();
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("production-tasks"))
      .every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  });

  it("supervises an approved task and never presents an uncertain outcome as success", async () => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    const digest = "d".repeat(64);
    let state = "awaiting_approval";
    let version = 1;
    let executionReserved = false;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        schema_version: 1, admission_available: true, execution_available: true, reason: null, targets: [],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        failure_code: null, created_at: 1_700_000_000, updated_at: 1_700_000_000,
      }] });
      if (url.endsWith("/decision") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.expected_plan_digest).toBe(digest);
        expect(body.approve).toBe(true);
        state = "approved";
        version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, decision: "approved" });
      }
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        executionReserved = true;
        version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.endsWith("/execute") && init?.method === "POST") {
        state = "uncertain";
        version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.endsWith(`/api/v1/operator/production-tasks/${task}/reconciliation?project_id=${project}`)) {
        expect(new Headers(init?.headers).get("X-SynAI-Session-Binding")).toBe(sessionBinding);
        return jsonResponse({ task_id: task, remaining_uncertainty: ["worker_cleanup_unresolved"] });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: state })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        target_id: "target", image_digest: "image", image_profile_id: "python-dev", resource_profile: "small", failure_code: null,
        preparation_requested: true, execution_reserved: executionReserved, execution_requested: state === "uncertain",
        execution_reservation_invalid: false,
        plan: { goal: "Fix calculation", steps: [{ paths: ["app/calc.py"] }] },
        approval: { approval_id: "approval", decision: state === "awaiting_approval" ? "pending" : "approved",
          plan_digest: digest, authority_digest: "authority", image_profile_id: "python-dev",
          expires_at: 4_000_000_000, scope: { paths: { "app/calc.py": ["patch_file"] }, checks: ["tests"] } },
        route_models: { implementation: "coder" }, progress: { completed_steps: [], repair_attempts: 0 },
        result: null,
      });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByText("Waiting for approval")).toBeInTheDocument();
    expect(screen.getAllByText(/app\/calc.py/, { selector: "pre" })).toHaveLength(2);
    await userEvent.click(screen.getByRole("button", { name: "Approve plan" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Execute approved task" })).toBeEnabled());
    await userEvent.click(screen.getByRole("button", { name: "Execute approved task" }));
    expect(await screen.findByText(/execution slot remains held/)).toBeInTheDocument();
    expect(screen.getByText(/worker-custody proof must resolve ownership/)).toBeInTheDocument();
    expect(screen.getByText("No completed result is available.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Inspect operator reconciliation" }));
    expect(await screen.findByText(/worker_cleanup_unresolved/, { selector: "pre" })).toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([url, options]) => String(url).includes("production-tasks") && options?.method === "POST")).toHaveLength(3);
  });

  it("does not retry an ambiguous execution during polling or reload", async () => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let state = "approved", version = 1, executions = 0, executionReserved = false, executionRequested = false;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true, targets: [],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version, failure_code: null,
      }] });
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        executionReserved = true; version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.endsWith("/execute") && init?.method === "POST") {
        executions += 1;
        executionRequested = true; version += 1;
        throw new Error("Execution response lost");
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: state })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        target_id: "target", failure_code: null, preparation_requested: false,
        execution_reserved: executionReserved, execution_requested: executionRequested, execution_reservation_invalid: false,
        ...approvedTaskAuthority, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    const first = renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    const execute = await screen.findByRole("button", { name: "Execute approved task" });
    await waitFor(() => expect(execute).toBeEnabled());
    await userEvent.click(execute);
    expect(await screen.findByText(/Execution response lost/)).toBeInTheDocument();
    await waitFor(() => expect(execute).toBeDisabled());
    first.unmount();
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByRole("button", { name: "Execute approved task" })).toBeDisabled();
    expect(await screen.findByText(/Execution was already requested/)).toBeInTheDocument();
    expect(executions).toBe(1);
  });

  it.each(["reservation", "dispatch"])("keeps execution fenced after reload with a delayed %s response", async (delay) => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let version = 1, reserved = false, requested = false, executions = 0, reservationKey = "";
    const pending: { release?: () => void } = {};
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version, failure_code: null,
      }] });
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        reserved = true; version += 1;
        const body = JSON.parse(String(init.body));
        expect(body.expected_state_version).toBe(1);
        reservationKey = body.idempotency_key;
        const response = { task_id: task, state: "approved", state_version: version, new_request: true };
        if (delay === "reservation") return new Promise<Response>((resolve) => {
          pending.release = () => resolve(jsonResponse(response));
        });
        return jsonResponse(response);
      }
      if (url.endsWith("/execute") && init?.method === "POST") {
        executions += 1;
        expect(JSON.parse(String(init.body)).idempotency_key).toBe(reservationKey);
        return new Promise<Response>((resolve) => {
          pending.release = () => {
            requested = true; version += 1;
            resolve(jsonResponse({ task_id: task, state: "approved", state_version: version, new_request: true }));
          };
        });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: "approved" })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version,
        target_id: "target", failure_code: null, preparation_requested: false,
        execution_reserved: reserved, execution_requested: requested, execution_reservation_invalid: false,
        ...approvedTaskAuthority, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    }));
    const first = renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Execute approved task" }));
    await waitFor(() => expect(pending.release).toBeDefined());
    first.unmount();
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByText(/execution request may still be in flight/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
    pending.release?.();
    if (delay === "dispatch") expect(await screen.findByText(/Execution was already requested/)).toBeInTheDocument();
    else await act(async () => { await Promise.resolve(); });
    expect(executions).toBe(delay === "dispatch" ? 1 : 0);
  });

  it.each(["old", "new"])("arbitrates a delayed reservation across reload when the %s request wins", async (winner) => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let version = 1, reservedKey = "", requested = false, executions = 0, reservations = 0;
    const pending: { commit?: () => void } = {};
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version, failure_code: null,
      }] });
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.expected_state_version).toBe(1);
        const key: string = body.idempotency_key;
        const commit = () => {
          if (reservedKey) return jsonResponse({ error: { code: "idempotency_conflict", message: "Already reserved" } }, 409);
          reservedKey = key; version += 1;
          return jsonResponse({ task_id: task, state: "approved", state_version: version, new_request: true });
        };
        reservations += 1;
        if (reservations === 1) return new Promise<Response>((resolve) => {
          pending.commit = () => resolve(commit());
        });
        return commit();
      }
      if (url.endsWith("/execute") && init?.method === "POST") {
        expect(JSON.parse(String(init.body)).idempotency_key).toBe(reservedKey);
        executions += 1; requested = true; version += 1;
        return jsonResponse({ task_id: task, state: "approved", state_version: version, new_request: true });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: "approved" })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version,
        target_id: "target", failure_code: null, preparation_requested: false,
        execution_reserved: !!reservedKey, execution_requested: requested, execution_reservation_invalid: false,
        ...approvedTaskAuthority, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    }));
    const first = renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Execute approved task" }));
    await waitFor(() => expect(pending.commit).toBeDefined());
    first.unmount();
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    const execute = await screen.findByRole("button", { name: "Execute approved task" });
    await waitFor(() => expect(execute).toBeEnabled());
    if (winner === "old") {
      pending.commit?.();
      expect(await screen.findByText(/execution request may still be in flight/i)).toBeInTheDocument();
      expect(execute).toBeDisabled();
    } else {
      await userEvent.click(execute);
      await waitFor(() => expect(executions).toBe(1));
      pending.commit?.();
      expect(await screen.findByText(/Execution was already requested/)).toBeInTheDocument();
    }
    await act(async () => { await Promise.resolve(); });
    expect(executions).toBe(winner === "new" ? 1 : 0);
  });

  it.each(["legacy", "stale", "conflict"])("disables execution for a %s request without retrying", async (scenario) => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let version = 1, reserved = false, attempts = 0;
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version, failure_code: null,
      }] });
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        attempts += 1; reserved = true; version += 1;
        return jsonResponse({ error: { code: "idempotency_conflict", message: "Already reserved" } }, 409);
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: "approved" })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state: "approved", state_version: version,
        target_id: "target", failure_code: null, preparation_requested: false,
        execution_reserved: reserved || scenario === "stale", execution_requested: scenario !== "conflict",
        execution_reservation_invalid: scenario !== "conflict",
        ...approvedTaskAuthority, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    const execute = await screen.findByRole("button", { name: "Execute approved task" });
    if (scenario === "legacy") {
      expect(await screen.findByText(/predates execution reservations/)).toBeInTheDocument();
      expect(attempts).toBe(0);
    } else if (scenario === "stale") {
      expect(await screen.findByText(/recorded request no longer matches the current approval/)).toBeInTheDocument();
      expect(attempts).toBe(0);
    } else {
      await waitFor(() => expect(execute).toBeEnabled());
      await userEvent.click(execute);
      expect(await screen.findByText(/could not be safely reserved/)).toBeInTheDocument();
      expect(attempts).toBe(1);
    }
    expect(execute).toBeDisabled();
    await waitFor(() => expect(screen.getByRole("button", { name: "Cancel task" })).toBeEnabled());
  });

  it("keeps queued preparation disabled and rejects malformed durable command flags", async () => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let malformed = false;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null,
      }] });
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: 1, has_more: false,
        events: [{ state_version: 1, to_state: "created" }],
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state: "created", state_version: 1,
        target_id: "target", failure_code: null, preparation_requested: malformed ? null : true,
        execution_reserved: false, execution_requested: false, execution_reservation_invalid: false,
        plan: null, approval: null, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByText(/Preparation was already requested/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Prepare plan" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel task" })).toBeEnabled();
    malformed = true;
    expect(await screen.findByText(/Task command status is unavailable/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Prepare plan" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Cancel task" })).toBeDisabled();
    expect(fetchMock.mock.calls.filter(([url, options]) =>
      String(url).includes(`/production-tasks/${task}/`) && options?.method === "POST")).toHaveLength(0);
  });

  it("times out an ambiguous execution without replay and still permits cancellation", async () => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32);
    let state = "approved", version = 1, executions = 0, executionReserved = false;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 8000 ? 50 : timeout, ...args));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version, failure_code: null,
      }] });
      if (url.endsWith("/execute/reserve") && init?.method === "POST") {
        executionReserved = true; version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.endsWith("/execute") && init?.method === "POST") {
        executions += 1;
        return new Promise<Response>(() => {});
      }
      if (url.endsWith("/cancel") && init?.method === "POST") {
        state = "cancelled"; version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: state })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        target_id: "target", failure_code: null, preparation_requested: false,
        execution_reserved: executionReserved, execution_requested: false, execution_reservation_invalid: false,
        ...approvedTaskAuthority, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    const execute = await screen.findByRole("button", { name: "Execute approved task" });
    await waitFor(() => expect(execute).toBeEnabled());
    await userEvent.click(execute);
    expect(await screen.findByText(/outcome.*unknown.*timed out/i)).toBeInTheDocument();
    expect(execute).toBeDisabled();
    const cancel = screen.getByRole("button", { name: "Cancel task" });
    await waitFor(() => expect(cancel).toBeEnabled());
    await userEvent.click(cancel);
    expect(await screen.findByText("cancelled", { selector: ".status-message strong" })).toBeInTheDocument();
    expect(executions).toBe(1);
  });

  it.each(["valid", "foreign", "stale"])("paginates bounded event history and handles a %s page", async (page) => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    const pendingPage: { release?: () => void } = {};
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        schema_version: 1, admission_available: true, execution_available: true, targets: [],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state: "executing", state_version: 201, failure_code: null,
      }] });
      if (url.includes("/events?")) {
        const second = url.includes("after_version=200");
        const response = {
          task_id: page === "foreign" && second ? "d".repeat(32) : task, project_id: project,
          state_version: page === "stale" && second ? 200 : 201,
          has_more: !second, events: Array.from({ length: second ? 1 : 200 }, (_, i) => ({
            state_version: second ? 201 : i + 1, to_state: "executing",
          })),
        };
        if (second && page === "valid") return new Promise<Response>((resolve) => {
          pendingPage.release = () => resolve(jsonResponse(response));
        });
        return jsonResponse(response);
      }
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state: "executing", state_version: 201,
        target_id: "target", failure_code: null, preparation_requested: true, execution_reserved: true, execution_requested: true,
        execution_reservation_invalid: false,
        plan: null, approval: null, route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url} ${init?.method ?? "GET"}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByText("v200 · executing")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Next events" }));
    if (page !== "valid") {
      expect(await screen.findByText(page === "foreign"
        ? /Task response has the wrong identity/
        : /A stale or inconsistent task update was rejected/)).toBeInTheDocument();
      expect(screen.queryByText("v201 · executing")).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Cancel task" })).toBeDisabled();
      await userEvent.click(screen.getByRole("button", { name: "Previous events" }));
      expect(await screen.findByText("v200 · executing")).toBeInTheDocument();
    } else {
      await waitFor(() => expect(pendingPage.release).toBeDefined());
      expect(screen.getByRole("button", { name: "Cancel task" })).toBeDisabled();
      pendingPage.release?.();
      expect(await screen.findByText("v201 · executing")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Next events" })).toBeDisabled();
      await userEvent.click(screen.getByRole("button", { name: "Previous events" }));
      expect(await screen.findByText("v200 · executing")).toBeInTheDocument();
    }
    expect(fetchMock.mock.calls.filter(([url]) => String(url).includes("production-tasks"))
      .every(([, options]) => !options?.method || options.method === "GET")).toBe(true);
  });

  it.each([
    ["repairing", null, "Repairing"],
    ["failed", "repair_attempts_exhausted", "Verification failed"],
    ["cancelled", "task_cancelled", "cancelled"],
    ["timed_out", "task_deadline", "Timed out"],
    ["completed", null, "completed"],
  ])("presents the %s state and durable outcomes without enabling unavailable execution", async (state, failure, label) => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        schema_version: 1, admission_available: false, execution_available: false, reason: "production_broker_not_qualified",
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: 1, failure_code: failure,
      }] });
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: 1, has_more: false,
        events: [{ state_version: 1, to_state: state }],
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: 1,
        target_id: "target", failure_code: failure, preparation_requested: true, execution_reserved: true, execution_requested: true,
        execution_reservation_invalid: false,
        plan: null, approval: null, route_models: {},
        progress: { completed_steps: ["step-1"], repair_attempts: 1,
          verification_history: [{ outcome: "code_failure" }], review: { outcome: "passed_with_warnings" } },
        result: state === "completed" ? { diff: "+fixed", diff_incomplete: false, diff_truncated: false } : null,
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    expect(await screen.findByText(label, { selector: ".status-message strong" })).toBeInTheDocument();
    expect(screen.getByText(/code_failure/, { selector: "pre" })).toHaveTextContent("passed_with_warnings");
    expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
    if (state === "completed") expect(screen.getByText("+fixed")).toBeInTheDocument();
    else expect(screen.getByText("No completed result is available.")).toBeInTheDocument();
  });

  it.each([
    ["awaiting_approval", "Deny plan", "decision", "python-dev", false],
    ["awaiting_approval", "Deny plan", "decision", null, false],
    ["executing", "Cancel task", "cancel", "python-dev", false],
    ["awaiting_approval", "Approve plan", "decision", "python-dev", true],
  ])("handles a deliberate %s action with the existing task authority", async (initialState, button, endpoint, profile, expireDuringConfirmation) => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    let state = initialState;
    let version = 1;
    vi.spyOn(window, "confirm").mockImplementation(() => {
      if (expireDuringConfirmation) vi.spyOn(Date, "now").mockReturnValue(4_000_000_001_000);
      return true;
    });
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        schema_version: 1, admission_available: true, execution_available: true, targets: [],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version, failure_code: null,
      }] });
      if (url.endsWith(`/${endpoint}`) && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body.idempotency_key).toBeTruthy();
        if (endpoint === "decision") expect(body).toMatchObject({ approve: false, approval_id: "approval", expected_plan_digest: "digest" });
        state = endpoint === "decision" ? "denied" : "cancelled";
        version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: state })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        target_id: "target", image_profile_id: profile, failure_code: null, preparation_requested: true, execution_reserved: false, execution_requested: false,
        execution_reservation_invalid: false,
        plan: { goal: "Fix" }, approval: { approval_id: "approval", decision: "pending", plan_digest: "digest",
          image_profile_id: "python-dev", expires_at: 4_000_000_000, scope: {} },
        route_models: {}, progress: {}, result: null,
      });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    const action = await screen.findByRole("button", { name: button });
    expect(action).toBeEnabled();
    if (profile === null) expect(screen.getByRole("button", { name: "Approve plan" })).toBeDisabled();
    await userEvent.click(action);
    if (expireDuringConfirmation) {
      expect(await screen.findByText(/approval changed while confirming/)).toBeInTheDocument();
      expect(fetchMock.mock.calls.filter(([url, options]) => String(url).endsWith(`/${endpoint}`) && options?.method === "POST")).toHaveLength(0);
      return;
    }
    await waitFor(() => expect(action).toBeDisabled());
    expect(fetchMock.mock.calls.filter(([url, options]) => String(url).endsWith(`/${endpoint}`) && options?.method === "POST")).toHaveLength(1);
  });

  it("rejects a production task response for another project", async () => {
    const project = "a".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ schema_version: 1, admission_available: false, execution_available: false, reason: "production_broker_not_qualified" });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [{
        task_id: "b".repeat(32), project_id: "d".repeat(32), snapshot_id: "c".repeat(32),
        state: "completed", state_version: 1,
      }] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText("Task response belongs to another project.")).toBeInTheDocument();
    expect(screen.queryByText("completed")).not.toBeInTheDocument();
  });

  it("rejects a task list larger than the server contract", async () => {
    const project = "a".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: Array.from({ length: 257 }, (_, i) => ({
        task_id: i.toString(16).padStart(32, "0"), project_id: project, state: "completed", state_version: 1,
      })) });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText("Task response exceeds the list limit.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Inspect task/ })).not.toBeInTheDocument();
  });

  it.each(["list", "detail", "events", "list-completed"])("marks the older task projection stale when %s advances first", async (first) => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    const pending: { list?: () => void; detail?: () => void; events?: () => void } = {};
    let lists = 0;
    let details = 0;
    let eventRequests = 0;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 100 : timeout, ...args));
    const summary = (version: number) => ({
      task_id: task, project_id: project, snapshot_id: snapshot,
      state: version === 1 ? (first === "list-completed" ? "completed" : "approved") : "uncertain",
      state_version: version, failure_code: null, created_at: 1, updated_at: 1,
    });
    const detail = (version: number) => ({
      ...summary(version), target_id: "target", ...approvedTaskAuthority,
      preparation_requested: false, execution_reserved: false, execution_requested: false, execution_reservation_invalid: false,
      route_models: {}, progress: {}, result: first === "list-completed" && version === 1
        ? { diff: "+old", diff_incomplete: false, diff_truncated: false } : null,
    });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        schema_version: 1, admission_available: true, execution_available: true, targets: [],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) {
        lists += 1;
        if (lists === 1) return jsonResponse({ tasks: [summary(1)] });
        if (lists === 2) return new Promise<Response>((resolve) => {
          pending.list = () => resolve(jsonResponse({ tasks: [summary(first === "detail" ? 1 : 2)] }));
        });
        return new Promise<Response>(() => {});
      }
      if (url.includes("/events?")) {
        eventRequests += 1;
        const events = (version: number) => ({
          task_id: task, project_id: project, state_version: version, has_more: false,
          events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: "approved" })),
        });
        if (eventRequests === 1) return jsonResponse(events(1));
        if (eventRequests === 2) return new Promise<Response>((resolve) => {
          pending.events = () => resolve(jsonResponse(events(2)));
        });
        return new Promise<Response>(() => {});
      }
      if (url.endsWith(`/production-tasks/${task}`)) {
        details += 1;
        if (details === 1) return jsonResponse(detail(1));
        if (details === 2) return new Promise<Response>((resolve) => {
          pending.detail = () => resolve(jsonResponse(detail(2)));
        });
        return new Promise<Response>(() => {});
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    if (first === "list-completed") expect(await screen.findByText("+old")).toBeInTheDocument();
    else expect(await screen.findByRole("button", { name: "Execute approved task" })).toBeEnabled();
    await waitFor(() => {
      expect(pending.list).toBeDefined();
      expect(pending.detail).toBeDefined();
      expect(pending.events).toBeDefined();
    });
    if (first === "events") {
      pending.events?.();
      expect(await screen.findByText(/Task detail is older than the latest observed version/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
      expect(screen.getByText(/Task list is older than the latest observed version/)).toBeInTheDocument();
    } else if (first !== "detail") {
      pending.list?.();
      expect(await screen.findByText(/Task detail is older than the latest observed version/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
      if (first === "list-completed") {
        expect(screen.queryByText("+old")).not.toBeInTheDocument();
        expect(screen.queryByText("completed", { selector: ".status-message strong" })).not.toBeInTheDocument();
      }
      pending.detail?.();
      pending.events?.();
      expect(await screen.findByText(/execution slot remains held/)).toBeInTheDocument();
    } else {
      pending.detail?.();
      expect(await screen.findByText(/Task list is older than the latest observed version/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Execute approved task" })).toBeDisabled();
      pending.events?.();
      pending.list?.();
      expect(await screen.findByText(/A stale task update was rejected/)).toBeInTheDocument();
    }
  });

  it("ignores an old project's pending task detail after changing projects", async () => {
    const first = "a".repeat(32);
    const second = "d".repeat(32);
    const task = "b".repeat(32);
    const snapshot = "c".repeat(32);
    const pending: { release?: () => void } = {};
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({
        projects: [{ id: first, name: "First" }, { id: second, name: "Second" }],
      });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith(`/logical-projects/${first}/production-tasks`)) return jsonResponse({ tasks: [{
        task_id: task, project_id: first, snapshot_id: snapshot, state: "completed", state_version: 1,
      }] });
      if (url.endsWith(`/logical-projects/${second}/production-tasks`)) return jsonResponse({ tasks: [] });
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: first, state_version: 1, has_more: false, events: [{ state_version: 1 }],
      });
      if (url.endsWith(`/production-tasks/${task}`)) return new Promise<Response>((resolve) => {
        pending.release = () => resolve(jsonResponse({
          task_id: task, project_id: first, snapshot_id: snapshot, state: "completed", state_version: 1,
          result: { diff: "+wrong-project" },
        }));
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${first}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    await waitFor(() => expect(pending.release).toBeDefined());
    await userEvent.selectOptions(screen.getByLabelText("Project"), second);
    expect(await screen.findByText("No production task records for this session.")).toBeInTheDocument();
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    expect(screen.queryByText("+wrong-project")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Task supervision" })).not.toBeInTheDocument();
  });

  it.each(["mixed", "changed-snapshot"])("rejects a %s task list without hiding newer observations", async (kind) => {
    const project = "a".repeat(32);
    const taskA = "b".repeat(32);
    const taskB = "d".repeat(32);
    const snapshot = "c".repeat(32);
    const summary = (task: string, version: number, snap = snapshot) => ({
      task_id: task, project_id: project, snapshot_id: snap, state: "approved", state_version: version,
      failure_code: null, created_at: 1, updated_at: 1,
    });
    const pending: { release?: () => void } = {};
    let requests = 0;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 100 : timeout, ...args));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) {
        requests += 1;
        if (requests === 1) return jsonResponse({ tasks: [summary(taskA, 2), summary(taskB, 1)] });
        if (requests === 2) return new Promise<Response>((resolve) => {
          pending.release = () => resolve(jsonResponse({ tasks: kind === "mixed"
            ? [summary(taskA, 1), summary(taskB, 2)] : [summary(taskA, 3, "e".repeat(32)), summary(taskB, 1)] }));
        });
        return new Promise<Response>(() => {});
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findAllByRole("button", { name: /Inspect task/ })).toHaveLength(2);
    await waitFor(() => expect(pending.release).toBeDefined());
    pending.release?.();
    expect(await screen.findByText(/A stale task update was rejected/)).toBeInTheDocument();
    if (kind === "mixed") expect(screen.getByText("Updating — task status is stale")).toBeInTheDocument();
  });

  it.each(["omission", "detail-404", "broadcast"])("clears retained task data on %s session invalidation", async (trigger) => {
    const project = "a".repeat(32);
    const task = "b".repeat(32);
    const pending: { list?: () => void; detail?: () => void } = {};
    const channel: { onmessage: ((event: MessageEvent) => void) | null; close: () => void; postMessage: () => void } = {
      onmessage: null, close: vi.fn(), postMessage: vi.fn(),
    };
    vi.stubGlobal("BroadcastChannel", vi.fn(function () { return channel; }));
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 100 : timeout, ...args));
    let requests = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) {
        requests += 1;
        if (requests === 1) return jsonResponse({ tasks: [{
          task_id: task, project_id: project, snapshot_id: "c".repeat(32), state: "completed", state_version: 1,
        }] });
        if (requests === 2) return new Promise<Response>((resolve) => {
          pending.list = () => resolve(jsonResponse({ tasks: [] }));
        });
        return new Promise<Response>(() => {});
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: 1, has_more: false, events: [{ state_version: 1 }],
      });
      if (url.endsWith(`/production-tasks/${task}`)) return new Promise<Response>((resolve) => {
        pending.detail = () => resolve(trigger === "detail-404"
          ? jsonResponse({ error: { code: "task_not_found", message: "Not found", request_id: "a".repeat(32) } }, 404)
          : jsonResponse({ task_id: task, project_id: project, state_version: 1, snapshot_id: "c".repeat(32),
            state: "completed", preparation_requested: true, execution_reserved: true, execution_requested: true,
            execution_reservation_invalid: false,
            progress: {}, result: { diff: "+stale-session" } }));
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await userEvent.click(await screen.findByRole("button", { name: /Inspect task/ }));
    await waitFor(() => expect(pending.detail).toBeDefined());
    if (trigger === "omission") {
      await waitFor(() => expect(pending.list).toBeDefined());
      pending.list?.();
    } else if (trigger === "detail-404") pending.detail?.();
    else act(() => channel.onmessage?.(new MessageEvent("message", { data: "changed" })));
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    if (trigger !== "detail-404") await act(async () => { pending.detail?.(); await Promise.resolve(); });
    expect(screen.queryByText("+stale-session")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Task supervision" })).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("does not restore a session from initialization after a cross-tab change", async () => {
    const channel: { onmessage: ((event: MessageEvent) => void) | null; close: () => void; postMessage: () => void } = {
      onmessage: null, close: vi.fn(), postMessage: vi.fn(),
    };
    const pending: { release?: () => void } = {};
    vi.stubGlobal("BroadcastChannel", vi.fn(function () { return channel; }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return new Promise<Response>((resolve) => {
        pending.release = () => resolve(jsonResponse({ authenticated: true, expires_at: 1_900_000_000 }));
      });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute("/agent-tasks");
    await waitFor(() => expect(pending.release).toBeDefined());
    act(() => channel.onmessage?.(new MessageEvent("message", { data: "changed" })));
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it("rejects a session and CSRF response bound to different logins", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({
        authenticated: true, expires_at: 1_900_000_000, session_binding: "a".repeat(64),
      });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({
        csrf_token: "test-csrf-token", session_binding: "b".repeat(64),
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute("/agent-tasks");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
  });

  it("broadcasts a successful login even if another tab changed the session while it was pending", async () => {
    const channel: { onmessage: ((event: MessageEvent) => void) | null; close: () => void; postMessage: ReturnType<typeof vi.fn> } = {
      onmessage: null, close: vi.fn(), postMessage: vi.fn(),
    };
    const pending: { release?: () => void } = {};
    vi.stubGlobal("BroadcastChannel", vi.fn(function () { return channel; }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({
        error: { code: "unauthenticated", message: "Authentication required.", request_id: "a".repeat(32) },
      }, 401);
      if (url.endsWith("/api/v1/auth/login")) return new Promise<Response>((resolve) => {
        pending.release = () => resolve(jsonResponse({ authenticated: true, csrf_token: "test-csrf-token", expires_at: 1_900_000_000 }));
      });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute("/agent-tasks");
    await userEvent.type(await screen.findByLabelText("Password"), "password-for-test");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(pending.release).toBeDefined());
    act(() => channel.onmessage?.(new MessageEvent("message", { data: "changed" })));
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    expect(await screen.findByText(/Browser session changed while signing in/)).toBeInTheDocument();
    expect(channel.postMessage).toHaveBeenCalledWith("changed");
    expect(screen.queryByRole("button", { name: "Sign out" })).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });

  it.each(["login", "logout"])("invalidates other tabs when a %s response body is unreadable", async (operation) => {
    const channel: { onmessage: ((event: MessageEvent) => void) | null; close: () => void; postMessage: ReturnType<typeof vi.fn> } = {
      onmessage: null, close: vi.fn(), postMessage: vi.fn(),
    };
    vi.stubGlobal("BroadcastChannel", vi.fn(function () { return channel; }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return operation === "login"
        ? jsonResponse({ error: { code: "unauthenticated", message: "Authentication required.", request_id: "a".repeat(32) } }, 401)
        : jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith(`/api/v1/auth/${operation}`)) return new Response("{", { status: 200 });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute("/agent-tasks");
    if (operation === "login") {
      await userEvent.type(await screen.findByLabelText("Password"), "password-for-test");
      await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
      expect(await screen.findByRole("alert")).toBeInTheDocument();
    } else {
      await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
      expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    }
    expect(channel.postMessage).toHaveBeenCalledWith("changed");
    vi.unstubAllGlobals();
  });

  it("clears chat drafts and ignores late writes after an uncertain sign-out", async () => {
    const pending: { release?: () => void } = {};
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "old-csrf-token" });
      if (url.endsWith("/api/v1/auth/logout")) return new Response("{", { status: 200 });
      if (url.endsWith("/api/v1/auth/login")) return jsonResponse({ authenticated: true, csrf_token: "new-csrf-token", expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/models")) return jsonResponse({ models: [{ name: "test-model" }] });
      if (url.endsWith("/api/v1/chat/sessions") && init?.method === "POST") return new Promise<Response>((resolve) => {
        pending.release = () => resolve(jsonResponse({ id: "c".repeat(32) }));
      });
      if (url.includes("/api/v1/chat/sessions?")) return jsonResponse({ conversations: [] });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [] });
      if (url.endsWith("/api/v1/projects")) return jsonResponse({ projects: [] });
      if (url.endsWith("/api/v1/devices")) return jsonResponse({ devices: [] });
      if (url.endsWith("/api/v1/execution-targets")) return jsonResponse({ targets: [] });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/chat");
    const composer = await screen.findByLabelText("Message");
    await screen.findByRole("option", { name: "test-model" });
    await userEvent.type(composer, "Private draft");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(pending.release).toBeDefined());
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByText(/Sign-out could not be confirmed by the server/)).toBeInTheDocument();
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    await userEvent.type(screen.getByLabelText("Password"), "password-for-test");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await userEvent.click((await screen.findAllByRole("link", { name: "Chat" }))[0]);
    expect(await screen.findByLabelText("Message")).toHaveValue("");
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith("/turns"))).toBe(false);
  });

  it("ignores an old session's delayed 401 after signing in again", async () => {
    const project = "a".repeat(32);
    const pending: { release?: () => void } = {};
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "old-csrf-token" });
      if (url.endsWith("/api/v1/auth/logout")) return jsonResponse({ authenticated: false, expires_at: 1 });
      if (url.endsWith("/api/v1/auth/login")) return jsonResponse({ authenticated: true, csrf_token: "new-csrf-token", expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return new Promise<Response>((resolve) => {
        pending.release = () => resolve(jsonResponse({
          error: { code: "unauthenticated", message: "Authentication required.", request_id: "a".repeat(32) },
        }, 401));
      });
      if (url.endsWith("/api/v1/projects")) return jsonResponse({ projects: [] });
      if (url.endsWith("/api/v1/devices")) return jsonResponse({ devices: [] });
      if (url.endsWith("/api/v1/models")) return jsonResponse({ models: [] });
      if (url.includes("/api/v1/chat/sessions")) return jsonResponse({ conversations: [] });
      if (url.endsWith("/api/v1/execution-targets")) return jsonResponse({ targets: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    await waitFor(() => expect(pending.release).toBeDefined());
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await userEvent.type(await screen.findByLabelText("Password"), "password-for-test");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("button", { name: "Sign out" })).toBeInTheDocument();
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
  });

  it("recovers an ambiguous creation after reload without browser storage", async () => {
    const project = "a".repeat(32), snapshot = "c".repeat(32), task = "b".repeat(32), target = "e".repeat(32);
    let generation = 0;
    let pending: { task_id: string; project_id: string; snapshot_id: string; target_id: string; goal: string; idempotency_key: string } | null = null;
    const bodies: string[] = [];
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Storage denied", "SecurityError"); });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("Storage denied", "SecurityError"); });
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) {
        expect(new Headers(init?.headers).get("X-SynAI-Session-Binding")).toBe(sessionBinding);
        return jsonResponse({ generation, pending });
      }
      if (url.endsWith("/api/v1/production-task-creation/acknowledge")) {
        expect(JSON.parse(String(init?.body))).toEqual({ task_id: task, generation });
        pending = null; generation += 1;
        return jsonResponse({ generation });
      }
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        bodies.push(String(init.body));
        const request = JSON.parse(String(init.body));
        expect(request.creation_generation).toBe(generation);
        pending = { task_id: task, project_id: project, snapshot_id: snapshot, target_id: target, goal: request.goal, idempotency_key: request.idempotency_key };
        throw new Error("Connection lost after commit");
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    const first = renderRoute(`/projects/${project}/agent-tasks`, false);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    const create = screen.getByRole("button", { name: "Create supervised task" });
    await waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    expect(await screen.findByText(/awaiting acknowledgment/)).toBeInTheDocument();
    expect(create).toBeDisabled();
    first.unmount();
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByText(/Fix the calculation/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create supervised task" })).toBeDisabled();
    await userEvent.click(screen.getByRole("button", { name: "Acknowledge creation" }));
    await waitFor(() => expect(screen.queryByText(/awaiting acknowledgment/)).not.toBeInTheDocument());
    expect(bodies).toHaveLength(1);
    expect(generation).toBe(1);
  });

  it("times out creation without replay and preserves the exact explicit retry", async () => {
    const project = "a".repeat(32), snapshot = "c".repeat(32), target = "e".repeat(32);
    const bodies: string[] = [];
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 8000 ? 50 : timeout, ...args));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: 0, pending: null });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        bodies.push(String(init.body));
        return new Promise<Response>(() => {});
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    const create = screen.getByRole("button", { name: "Create supervised task" });
    await waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    expect(await screen.findByText(/Creation outcome.*unknown.*timed out/)).toBeInTheDocument();
    expect(bodies).toHaveLength(1);
    const retry = screen.getByRole("button", { name: "Retry original creation" });
    await waitFor(() => expect(retry).toBeEnabled());
    await userEvent.click(retry);
    await waitFor(() => expect(bodies).toHaveLength(2));
    expect(bodies[1]).toBe(bodies[0]);
  });

  it("times out creation acknowledgment as unknown without automatic replay", async () => {
    const project = "a".repeat(32);
    let acknowledgments = 0;
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 8000 ? 50 : timeout, ...args));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: 0, pending: {
        task_id: "b".repeat(32), project_id: project, snapshot_id: "c".repeat(32),
        target_id: "e".repeat(32), goal: "Fix the calculation", idempotency_key: "pending-task-key",
      } });
      if (url.endsWith("/api/v1/production-task-creation/acknowledge") && init?.method === "POST") {
        acknowledgments += 1;
        return new Promise<Response>(() => {});
      }
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    await userEvent.click(await screen.findByRole("button", { name: "Acknowledge creation" }));
    expect(await screen.findByText(/Acknowledgment outcome is unknown.*timed out/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Acknowledge creation" })).toBeEnabled());
    expect(acknowledgments).toBe(1);
  });

  it("recovers an exhausted-generation backlog without allowing new creation", async () => {
    const project = "a".repeat(32), snapshot = "c".repeat(32), target = "e".repeat(32);
    const records = ["first", "second"].map((label, index) => ({
      task_id: (index ? "d" : "b").repeat(32), project_id: project, snapshot_id: snapshot, target_id: target,
      goal: `${label} legacy task`, idempotency_key: `${label}-legacy-key`,
    }));
    let index = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({
        generation: Number.MAX_SAFE_INTEGER, pending: records[index] ?? null,
      });
      if (url.endsWith("/api/v1/production-task-creation/acknowledge") && init?.method === "POST") {
        expect(JSON.parse(String(init.body))).toEqual({ task_id: records[index].task_id, generation: Number.MAX_SAFE_INTEGER });
        index += 1;
        return jsonResponse({ acknowledged: true, generation: Number.MAX_SAFE_INTEGER });
      }
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByText(/first legacy task/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Acknowledge creation" }));
    expect(await screen.findByText(/second legacy task/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Acknowledge creation" }));
    expect(await screen.findByText(/Task creation capacity is exhausted/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create supervised task" })).toBeDisabled();
  });

  it("explains cross-tab CSRF rejection without replaying creation", async () => {
    const project = "a".repeat(32), snapshot = "c".repeat(32), target = "e".repeat(32);
    let attempts = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: 0, pending: null });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        attempts += 1;
        return jsonResponse({ error: {
          code: "csrf_rejected", message: "Request could not be verified.", request_id: "a".repeat(32),
        } }, 403);
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    const create = screen.getByRole("button", { name: "Create supervised task" });
    await waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    expect(await screen.findByText(/Browser verification changed or expired.*Reload this tab/)).toBeInTheDocument();
    expect(attempts).toBe(1);
  });

  it("disables creation when server recovery is invalid or unavailable", async () => {
    const project = "a".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: -1, pending: null });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByText(/Task creation is disabled.*invalid/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create (supervised task|task — execution unavailable)/ })).toBeDisabled();
  });

  it.each([
    ["supplementary characters", "\u{1f600}".repeat(8193)],
    ["Python-valid whitespace semantics", "\ufeff"],
  ])("recovers a server-valid goal with %s", async (_label, goal) => {
    const project = "a".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: 0, pending: {
        task_id: "b".repeat(32), project_id: project, snapshot_id: "c".repeat(32),
        target_id: "e".repeat(32), goal, idempotency_key: "unicode-goal-key",
      } });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByText(/awaiting acknowledgment/)).toBeInTheDocument();
    expect(screen.queryByText(/Task creation is disabled/)).not.toBeInTheDocument();
  });

  it("does not select a delayed creation under a different project", async () => {
    const project = "a".repeat(32), other = "d".repeat(32), snapshot = "c".repeat(32);
    const task = "b".repeat(32), target = "e".repeat(32);
    const delayed: { release?: () => void } = {};
    let pending: object | null = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation: 0, pending });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "First" }, { id: other, name: "Second" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith(`/logical-projects/${project}/snapshots`)) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith(`/logical-projects/${other}/snapshots`)) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        const request = JSON.parse(String(init.body));
        pending = { task_id: task, project_id: project, snapshot_id: snapshot, target_id: target,
          goal: request.goal, idempotency_key: request.idempotency_key };
        return new Promise<Response>((resolve) => {
          delayed.release = () => resolve(jsonResponse({ task_id: task, project_id: project, snapshot_id: snapshot,
            state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 }));
        });
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`, false);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    const create = screen.getByRole("button", { name: "Create supervised task" });
    await waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    await waitFor(() => expect(delayed.release).toBeDefined());
    await userEvent.selectOptions(screen.getByLabelText("Project"), other);
    await act(async () => { delayed.release?.(); await Promise.resolve(); });
    expect(await screen.findByText(`Task ${task.slice(0, 12)} was created for project ${project}. Select that project to inspect it.`)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes(`/logical-projects/${other}/production-tasks/${task}`))).toBe(false);
    expect(await screen.findByText(/awaiting acknowledgment/)).toBeInTheDocument();
  });

  it.each(["before", "after"])("rejects a delayed creation %s polling observes another tab", async (timing) => {
    const project = "a".repeat(32), snapshot = "c".repeat(32), target = "e".repeat(32);
    const oldTask = "b".repeat(32), newerTask = "d".repeat(32);
    const delayed: { release?: () => void } = {};
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timing === "after" && timeout === 10_000 ? 50 : timeout, ...args));
    let generation = 0;
    let pending: object | null = null;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({ generation, pending });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        return new Promise<Response>((resolve) => {
          delayed.release = () => resolve(jsonResponse({ task_id: oldTask, project_id: project, snapshot_id: snapshot,
            state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 }));
        });
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      if (url.includes(`/production-tasks/${oldTask}`)) return jsonResponse({ error: {
        code: "task_not_found", message: "Task not found.", request_id: "f".repeat(32),
      } }, 404);
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${project}/agent-tasks`, false);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Original goal");
    const create = screen.getByRole("button", { name: "Create supervised task" });
    await waitFor(() => expect(create).toBeEnabled());
    await userEvent.click(create);
    await waitFor(() => expect(delayed.release).toBeDefined());
    generation = 1;
    pending = { task_id: newerTask, project_id: project, snapshot_id: snapshot, target_id: target,
      goal: "Newer task from another tab", idempotency_key: "newer-task-key-001" };
    if (timing === "after") expect(await screen.findByText(/Newer task from another tab/)).toBeInTheDocument();
    await act(async () => { delayed.release?.(); await Promise.resolve(); });
    expect(await screen.findByText(/newer or different task creation was observed/i)).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes(`/production-tasks/${oldTask}`))).toBe(false);
    expect(screen.getByText(/Newer task from another tab/)).toBeInTheDocument();
  });

  it("rejects stale recovery state after another tab advances the generation", async () => {
    const project = "a".repeat(32), task = "b".repeat(32), snapshot = "c".repeat(32), target = "e".repeat(32);
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    let reads = 0;
    const pending = { task_id: task, project_id: project, snapshot_id: snapshot, target_id: target,
      goal: "original goal", idempotency_key: "original-key-001" };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) {
        reads += 1;
        if (reads === 1) return jsonResponse({ generation: 0, pending });
        if (reads === 2) return jsonResponse({ generation: 1, pending: null });
        return jsonResponse({ generation: 0, pending });
      }
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByText(/Task creation is disabled.*stale/)).toBeInTheDocument();
    expect(screen.queryByText(/awaiting acknowledgment/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Create supervised task" })).toBeDisabled();
  });

  it("invalidates recovery when the cookie has been replaced in another tab", async () => {
    const project = "a".repeat(32);
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/production-task-creation")) return jsonResponse({
        error: { code: "session_changed", message: "Browser session changed.", request_id: "a".repeat(32) },
      }, 409);
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`, false);
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("invalidates an empty task list when the server detects a missed session change", async () => {
    const project = "a".repeat(32);
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 ? 50 : timeout, ...args));
    let taskRequests = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: false, execution_available: false });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) {
        expect(new Headers(init?.headers).get("X-SynAI-Session-Binding")).toBe(sessionBinding);
        return ++taskRequests === 1 ? jsonResponse({ tasks: [] }) : jsonResponse({
          error: { code: "session_changed", message: "Browser session changed.", request_id: "a".repeat(32) },
        }, 409);
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText("No production task records for this session.")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });

  it("marks a hung task poll stale and retries", async () => {
    const project = "a".repeat(32);
    const originalTimeout = window.setTimeout.bind(window);
    vi.spyOn(window, "setTimeout").mockImplementation((handler, timeout, ...args) =>
      originalTimeout(handler, timeout === 10_000 || timeout === 8000 ? 50 : timeout, ...args));
    let taskRequests = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ schema_version: 1, admission_available: false, execution_available: false, reason: "production_broker_not_qualified" });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) {
        taskRequests += 1;
        if (taskRequests === 1) return jsonResponse({ tasks: [{
          task_id: "b".repeat(32), project_id: project, snapshot_id: "c".repeat(32),
          state: "executing", state_version: 3, failure_code: null,
        }] });
        return new Promise<Response>(() => {});
      }
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText("executing")).toBeInTheDocument();
    expect(await screen.findByText(/Showing saved data; refresh failed.*timed out/)).toBeInTheDocument();
    await waitFor(() => expect(taskRequests).toBeGreaterThanOrEqual(3));
  });

  it("guards project routes and presents the login route", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
      jsonResponse({ error: { code: "unauthenticated", message: "Authentication required.", request_id: "abc" } }, 401),
    ));
    renderRoute("/workbench/00000000000000000000000000000000");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toHaveAttribute("type", "password");
  });

  it("renders a bounded API login error without disclosing request data", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ error: { code: "unauthenticated", message: "Invalid credentials.", request_id: "abc" } }, 401))
      .mockResolvedValueOnce(jsonResponse({ error: { code: "unauthenticated", message: "Invalid credentials.", request_id: "abc" } }, 401));
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/login");
    await screen.findByRole("heading", { name: "Sign in" });
    await userEvent.type(screen.getByLabelText("Password"), "wrong secret");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid credentials.");
    expect(screen.getByRole("alert")).not.toHaveTextContent("wrong secret");
  });

  it("loads the Command Center only after session and CSRF initialization", async () => {
    vi.stubGlobal("fetch", vi.fn()
      .mockResolvedValueOnce(jsonResponse({ authenticated: true, expires_at: 1_900_000_000 }))
      .mockResolvedValueOnce(jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" })));
    renderRoute("/");
    expect(await screen.findByRole("heading", { name: "Project Command Center" })).toBeInTheDocument();
    expect(screen.getByRole("navigation", { name: "Primary navigation" })).toBeInTheDocument();
  });

  it("renders the Workbench shell and a resizable details region", async () => {
    authenticatedApi();
    renderRoute("/workbench/00000000000000000000000000000000");
    expect((await screen.findAllByRole("heading", { name: "Test project" })).length).toBeGreaterThan(0);
    expect(screen.getByRole("complementary", { name: "Project details inspector" })).toHaveClass("details-pane");
    expect(screen.getByText(/does not access a source workspace or execute tasks/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open project chat/ })).toHaveAttribute(
      "href", "/projects/00000000000000000000000000000000/chat",
    );
    await userEvent.click(screen.getByRole("button", { name: /^Chat$/ }));
    expect(await screen.findByRole("textbox", { name: "Message" })).toBeInTheDocument();
    expect(screen.getByText(/No source files or client workspace are provided to the model/)).toBeInTheDocument();
  });

  it("creates and clearly displays a short-lived device pairing challenge", async () => {
    authenticatedApi();
    renderRoute("/devices");
    expect(await screen.findByRole("heading", { name: "Devices" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Create pairing challenge" }));
    expect(await screen.findByText("one-time-pairing-secret")).toBeInTheDocument();
    expect(screen.getByText(/synai-client pair/)).toBeInTheDocument();
    expect(screen.getByText(/private key locally/)).toBeInTheDocument();
  });

  it("provides keyboard focus styling and uses Slate Dark tokens", async () => {
    render(<Button variant="secondary">Keyboard action</Button>);
    await userEvent.tab();
    expect(screen.getByRole("button", { name: "Keyboard action" })).toHaveFocus();
    expect(screen.getByRole("button", { name: "Keyboard action" }).className).toContain("focus-visible:ring-sky-300");
    expect(document.documentElement.dataset.theme).toBe("slate-dark");
    await waitFor(() => {
      expect(document.documentElement).toHaveClass("dark");
    });
  });

  it("opens keyboard-operable collapsed navigation at narrow layouts", async () => {
    authenticatedApi();
    renderRoute("/");
    await screen.findByRole("heading", { name: "Project Command Center" });
    await userEvent.click(screen.getByRole("button", { name: "Open navigation" }));
    expect(await screen.findByRole("dialog", { name: "Navigation" })).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Command Center" }).length).toBeGreaterThan(0);
    fireEvent.keyDown(screen.getByRole("dialog", { name: "Navigation" }), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Navigation" })).not.toBeInTheDocument());
  });

  it("creates a general browser conversation without a project or execution controls", async () => {
    const conversationId = "a".repeat(32);
    const sentBodies: Array<{ url: string; body: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
      if (url.endsWith("/api/v1/models")) return jsonResponse({ models: [{ name: "test-model" }] });
      if (url.endsWith("/api/v1/chat/sessions?limit=100")) return jsonResponse({ conversations: [] });
      if (url.endsWith("/api/v1/chat/sessions") && init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as unknown;
        sentBodies.push({ url, body });
        return jsonResponse({
          schema_version: 1, id: conversationId, project_id: null, title: "New conversation",
          model: "test-model", state: "idle", created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z", messages: [],
        }, 201);
      }
      if (url.endsWith(`/api/v1/chat/sessions/${conversationId}/turns`)) {
        sentBodies.push({ url, body: JSON.parse(String(init?.body)) as unknown });
        return jsonResponse({ conversation_id: conversationId, model: "test-model", state: "running" }, 202);
      }
      if (url.endsWith(`/api/v1/chat/sessions/${conversationId}`)) {
        return jsonResponse({
          schema_version: 1, id: conversationId, project_id: null, title: "Hello from browser",
          model: "test-model", state: "running", created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z", messages: [],
        });
      }
      return jsonResponse({ conversations: [] });
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute("/chat");
    const composer = await screen.findByRole("textbox", { name: "Message" });
    await userEvent.type(composer, "Hello from browser");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(sentBodies).toHaveLength(2));
    expect(sentBodies[0].body).toEqual({ model: "test-model", project_id: null });
    expect(sentBodies[1].body).toEqual({ prompt: "Hello from browser", model: "test-model" });
    expect(screen.getByText(/no tools, terminal, filesystem, or patch authority/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Run|Approve|Terminal/ })).not.toBeInTheDocument();
  });

  it("renders model-provided HTML as inert text", () => {
    render(<MessageContent content={"<img src=x onerror=alert(1)>"} />);
    expect(screen.getByText("<img src=x onerror=alert(1)>")).toBeInTheDocument();
    expect(document.querySelector("img")).not.toBeInTheDocument();
  });

  it("returns to sign-in when an authenticated request discovers an expired session", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "a-long-test-csrf-token-value-12345" });
      if (url.endsWith("/api/v1/models")) {
        return jsonResponse({ error: { code: "unauthenticated", message: "Authentication required.", request_id: "abc" } }, 401);
      }
      return jsonResponse({ conversations: [] });
    }));
    renderRoute("/chat");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
  });
});
