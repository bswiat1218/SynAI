import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "./App";
import { AuthProvider } from "./auth/AuthContext";
import { Button } from "./components/ui/button";
import { MessageContent } from "./components/MessageContent";

const sessionBinding = "1".repeat(64);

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

function renderRoute(path: string) {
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
    expect(screen.getByRole("link", { name: "Inspect operator reconciliation" })).toHaveAttribute(
      "href", `/api/v1/operator/production-tasks/${task}/reconciliation`,
    );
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
      if (url.endsWith("/execute") && init?.method === "POST") {
        state = "uncertain";
        version += 1;
        return jsonResponse({ task_id: task, state, state_version: version, new_request: true });
      }
      if (url.includes("/events?")) return jsonResponse({
        task_id: task, project_id: project, state_version: version, has_more: false,
        events: Array.from({ length: version }, (_, i) => ({ state_version: i + 1, to_state: state })),
      });
      if (url.endsWith(`/production-tasks/${task}`)) return jsonResponse({
        task_id: task, project_id: project, snapshot_id: snapshot, state, state_version: version,
        target_id: "target", image_digest: "image", image_profile_id: "python-dev", resource_profile: "small", failure_code: null,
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
    expect(fetchMock.mock.calls.filter(([url, options]) => String(url).includes("production-tasks") && options?.method === "POST")).toHaveLength(2);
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
        target_id: "target", failure_code: null, plan: null, approval: null, route_models: {}, progress: {}, result: null,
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
        target_id: "target", failure_code: failure, plan: null, approval: null, route_models: {},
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
        target_id: "target", image_profile_id: profile, failure_code: null,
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
      ...summary(version), target_id: "target", plan: null, approval: null,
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
            state: "completed", progress: {}, result: { diff: "+stale-session" } }));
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

  it.each(["success", "refused", "ambiguous", "ambiguous-403", "storage-failure", "storage-removed", "storage-denied", "restore-denied", "storage-mismatch", "malformed-success"])("handles %s creation after switching projects", async (outcome) => {
    const first = "a".repeat(32);
    const second = "d".repeat(32);
    const snapshot = "c".repeat(32);
    const task = "b".repeat(32);
    const target = "e".repeat(32);
    const pending: { release?: () => void } = {};
    let creates = 0;
    const bodies: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: first, name: "First" }, { id: second, name: "Second" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true,
        targets: [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }],
      });
      if (url.endsWith(`/logical-projects/${first}/snapshots`)) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith(`/logical-projects/${second}/snapshots`)) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        creates += 1;
        bodies.push(String(init.body));
        if (outcome === "storage-removed" && creates === 2) {
          expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toContain(JSON.parse(bodies[0]).idempotency_key);
        }
        if (creates === 1) return new Promise<Response>((resolve, reject) => {
          pending.release = () => outcome === "success"
            ? resolve(jsonResponse({ task_id: task, project_id: first, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 }))
            : outcome === "malformed-success"
              ? resolve(jsonResponse({ project_id: first, snapshot_id: snapshot }))
            : outcome === "refused"
              ? resolve(jsonResponse({ error: { code: "csrf_rejected", message: "Request could not be verified.", request_id: "a".repeat(32) } }, 403))
            : reject(new Error("Connection lost"));
        });
        if (outcome === "ambiguous-403" && creates === 2) return jsonResponse({
          error: { code: "csrf_rejected", message: "Request could not be verified.", request_id: "a".repeat(32) },
        }, 403);
        return jsonResponse({ task_id: task, project_id: first, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 });
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    });
    vi.stubGlobal("fetch", fetchMock);
    renderRoute(`/projects/${first}/agent-tasks`);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(await screen.findByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    if (outcome === "storage-failure") {
      vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Storage denied", "SecurityError"); });
    }
    await userEvent.click(screen.getByRole("button", { name: "Create supervised task" }));
    if (outcome === "storage-failure") {
      expect(await screen.findByText(/Task creation was not sent because recovery state could not be saved or verified/)).toBeInTheDocument();
      expect(bodies).toHaveLength(0);
      return;
    }
    await waitFor(() => expect(pending.release).toBeDefined());
    await userEvent.selectOptions(screen.getByLabelText("Project"), second);
    await act(async () => { pending.release?.(); await Promise.resolve(); });
    expect(screen.getByRole("button", { name: "Sign out" })).toBeInTheDocument();
    if (outcome === "refused") {
      expect(await screen.findByText(/Task creation .* failed/)).toBeInTheDocument();
      expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toBeNull();
      expect(screen.queryByRole("button", { name: "Retry original creation" })).not.toBeInTheDocument();
      return;
    }
    if (outcome !== "success") {
      expect(await screen.findByText(/Creation outcome .* is unknown/)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Create supervised task" })).toBeDisabled();
      await userEvent.selectOptions(screen.getByLabelText("Project"), first);
      if (outcome === "storage-removed" || outcome === "restore-denied") sessionStorage.removeItem("synai:pending-task-creation:v1");
      if (outcome === "storage-mismatch") sessionStorage.setItem("synai:pending-task-creation:v1", JSON.stringify({
        binding: "f".repeat(64), attempt: { goal: "another session" },
      }));
      if (outcome === "restore-denied") {
        vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new DOMException("Storage denied", "SecurityError"); });
      }
      if (outcome === "storage-denied") {
        vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new DOMException("Storage denied", "SecurityError"); });
      }
      await userEvent.click(screen.getByRole("button", { name: "Retry original creation" }));
      if (outcome === "storage-denied" || outcome === "restore-denied" || outcome === "storage-mismatch") {
        expect(await screen.findByText(/recovery state could not be saved or verified/)).toBeInTheDocument();
        expect(screen.getByText(/original task creation outcome remains unknown/)).toBeInTheDocument();
        expect(screen.getByText(/Do not reload or close this tab/)).toBeInTheDocument();
        expect(bodies).toHaveLength(1);
        return;
      }
      await waitFor(() => expect(bodies).toHaveLength(2));
      expect(JSON.parse(bodies[1])).toEqual(JSON.parse(bodies[0]));
      if (outcome === "ambiguous-403") {
        expect(await screen.findByText(/Creation outcome .* is unknown/)).toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Create supervised task" })).toBeDisabled();
        await userEvent.click(screen.getByRole("button", { name: "Retry original creation" }));
        await waitFor(() => expect(bodies).toHaveLength(3));
        expect(JSON.parse(bodies[2])).toEqual(JSON.parse(bodies[0]));
      }
      return;
    }
    expect(await screen.findByText(`Task ${task.slice(0, 12)} was created for project ${first}. Select that project to inspect it.`)).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Project"), first);
    expect(screen.getByText(`Task ${task.slice(0, 12)} was created for project ${first}. Select that project to inspect it.`)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Task supervision" })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes(`/logical-projects/${second}/production-tasks/${task}`))).toBe(false);
  });

  it("restores a pending creation after reload and retries its key even when the target was removed", async () => {
    const project = "a".repeat(32);
    const other = "d".repeat(32);
    const snapshot = "c".repeat(32);
    const task = "b".repeat(32);
    const target = "e".repeat(32);
    const pending: { release?: () => void; retryRelease?: () => void } = {};
    const bodies: string[] = [];
    const bindings: (string | null)[] = [];
    let capabilities = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "First" }, { id: other, name: "Second" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({
        admission_available: true, execution_available: true, targets: ++capabilities === 1
          ? [{ target_id: target, image_digest: "f".repeat(64), image_profile_id: "test", resource_profile: "small" }] : [],
      });
      if (url.endsWith(`/logical-projects/${project}/snapshots`)) return jsonResponse({ snapshots: [{ snapshot_id: snapshot, state: "available", created_at: 1 }] });
      if (url.endsWith(`/logical-projects/${other}/snapshots`)) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks") && init?.method === "POST") {
        bodies.push(String(init.body));
        bindings.push(new Headers(init.headers).get("X-SynAI-Session-Binding"));
        if (bodies.length === 1) return new Promise<Response>((resolve) => {
          pending.release = () => resolve(jsonResponse({ task_id: task, project_id: project, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 }));
        });
        if (bodies.length === 2) return new Promise<Response>((resolve) => {
          pending.retryRelease = () => resolve(jsonResponse({ task_id: task, project_id: project, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 }));
        });
        return jsonResponse({ task_id: task, project_id: project, snapshot_id: snapshot, state: "created", state_version: 1, failure_code: null, created_at: 1, updated_at: 1 });
      }
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    const first = renderRoute(`/projects/${project}/agent-tasks`);
    await waitFor(() => expect(screen.getByLabelText("Immutable snapshot")).toHaveTextContent(snapshot.slice(0, 12)));
    await userEvent.selectOptions(screen.getByLabelText("Immutable snapshot"), snapshot);
    await userEvent.type(screen.getByLabelText("Goal"), "Fix the calculation");
    await userEvent.click(screen.getByRole("button", { name: "Create supervised task" }));
    await waitFor(() => expect(pending.release).toBeDefined());
    expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toContain(JSON.parse(bodies[0]).idempotency_key);
    first.unmount();
    const second = renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText(/task creation .* may be unresolved/i)).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Project"), other);
    sessionStorage.removeItem("synai:pending-task-creation:v1");
    const retry = screen.getByRole("button", { name: "Retry original creation" });
    await waitFor(() => expect(retry).toBeEnabled());
    await userEvent.click(retry);
    await waitFor(() => expect(pending.retryRelease).toBeDefined());
    expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toContain(JSON.parse(bodies[0]).idempotency_key);
    second.unmount();
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText(/task creation .* may be unresolved/i)).toBeInTheDocument();
    await userEvent.selectOptions(await screen.findByLabelText("Project"), other);
    const retryAgain = screen.getByRole("button", { name: "Retry original creation" });
    await waitFor(() => expect(retryAgain).toBeEnabled());
    await userEvent.click(retryAgain);
    expect(await screen.findByText(`Task ${task.slice(0, 12)} was created for project ${project}. Select that project to inspect it.`)).toBeInTheDocument();
    expect(JSON.parse(bodies[1])).toEqual(JSON.parse(bodies[0]));
    expect(JSON.parse(bodies[2])).toEqual(JSON.parse(bodies[0]));
    expect(bindings).toEqual([sessionBinding, sessionBinding, sessionBinding]);
    expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toBeNull();
    await act(async () => { pending.release?.(); pending.retryRelease?.(); await Promise.resolve(); });
    expect(sessionStorage.getItem("synai:pending-task-creation:v1")).toBeNull();
  });

  it("blocks creation without revealing a previous session's pending goal", async () => {
    const project = "a".repeat(32);
    sessionStorage.setItem("synai:pending-task-creation:v1", JSON.stringify({
      binding: "f".repeat(64), attempt: { goal: "private previous goal" },
    }));
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText(/previous browser session has an unresolved task creation/)).toBeInTheDocument();
    expect(screen.queryByText("private previous goal")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create (supervised task|task — execution unavailable)/ })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Retry original creation" })).not.toBeInTheDocument();
  });

  it("blocks creation when the stored recovery record is malformed", async () => {
    const project = "a".repeat(32);
    sessionStorage.setItem("synai:pending-task-creation:v1", "{");
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/v1/auth/session")) return jsonResponse({ authenticated: true, expires_at: 1_900_000_000 });
      if (url.endsWith("/api/v1/auth/csrf")) return jsonResponse({ csrf_token: "test-csrf-token" });
      if (url.endsWith("/api/v1/logical-projects")) return jsonResponse({ projects: [{ id: project, name: "Example" }] });
      if (url.endsWith("/api/v1/production-tasks/capability")) return jsonResponse({ admission_available: true, execution_available: true, targets: [] });
      if (url.endsWith("/snapshots")) return jsonResponse({ snapshots: [] });
      if (url.endsWith("/production-tasks")) return jsonResponse({ tasks: [] });
      throw new Error(`Unexpected request: ${url}`);
    }));
    renderRoute(`/projects/${project}/agent-tasks`);
    expect(await screen.findByText(/Task creation is disabled/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create (supervised task|task — execution unavailable)/ })).toBeDisabled();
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
