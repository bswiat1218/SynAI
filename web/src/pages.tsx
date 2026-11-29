import {
  Activity,
  ArrowUpRight,
  Bot,
  Check,
  ChevronRight,
  CircleHelp,
  Copy,
  Cpu,
  FolderKanban,
  MessageSquare,
  Plus,
  ShieldCheck,
  SlidersHorizontal,
  Smartphone,
  SquareTerminal,
  Waypoints,
  XCircle,
} from "lucide-react";
import {
  useEffect,
  useCallback,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type FormEvent,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { ApiError, apiRequest, currentSessionGeneration, notifySessionExpired } from "./api/client";
import { useResource } from "./api/useResource";
import { readTaskCreationRecovery, useTaskCreationRecovery, type TaskCreationAttempt } from "./api/taskCreation";
import type {
  ChatConversationListResponse,
  ChatConversationResponse,
  ProjectActivityListResponse,
  DeviceListResponse,
  DeviceMetadataResponse,
  ExecutionTargetStatusResponse,
  LogicalProjectListResponse,
  LogicalProjectResponse,
  ModelListResponse,
  ProjectListResponse,
  ProductionTaskCapabilityResponse,
  ProductionTaskCommandResponse,
  ProductionTaskDecisionResponse,
  ProductionTaskDetailResponse,
  ProductionTaskExecutionReservationRequest,
  ProductionTaskEventsResponse,
  ProductionTaskListResponse,
  ProductionTaskSummaryResponse,
  PairingChallengeResponse,
  SnapshotListResponse,
  SnapshotRequestResponse,
  TaskListResponse,
  WorkspaceBindingListResponse,
} from "./api/contracts";
import { useAuth } from "./auth/AuthContext";
import { draftGeneration, readDraft, writeDraft } from "./chat/drafts";
import { MessageContent } from "./components/MessageContent";
import { Button } from "./components/ui/button";
import { Card, CardTitle } from "./components/ui/card";

export function CommandCenter() {
  const projects = useResource<LogicalProjectListResponse>("/api/v1/logical-projects");
  const legacy = useResource<ProjectListResponse>("/api/v1/projects");
  const conversations = useResource<ChatConversationListResponse>("/api/v1/chat/sessions?limit=12");
  const devices = useResource<DeviceListResponse>("/api/v1/devices");
  const models = useResource<ModelListResponse>("/api/v1/models");
  const sandboxes = useResource<ExecutionTargetStatusResponse>("/api/v1/execution-targets");

  return (
    <section className="page-stack" aria-labelledby="command-center-title">
      <PageHeading eyebrow="Workspace overview" title="Project Command Center">
        Projects, conversations, and distributed-device metadata. Chat has no access to source files or execution tools.
      </PageHeading>
      <div className="dashboard-grid">
        <section className="dashboard-section dashboard-projects" aria-labelledby="projects-heading">
          <SectionHeading icon={<FolderKanban size={17} />} title="Projects" to="/projects" />
          <ResourceMessage loading={projects.loading} error={projects.error} stale={projects.stale} />
          {projects.data?.projects.length ? (
            <div className="project-list">
              {projects.data.projects.slice(0, 5).map((project) => (
                <ProjectOverview key={project.id} project={project} />
              ))}
            </div>
          ) : !projects.loading && !projects.error ? (
            <EmptyState title="No logical projects" detail="Create a logical project or register an existing source device when one is available." />
          ) : null}
          <ResourceMessage loading={legacy.loading} error={legacy.error} />
          {!!legacy.data?.projects.length && (
            <div className="legacy-projects">
              <h3>Legacy host-path registrations</h3>
              {legacy.data.projects.map((project) => (
                <div className="legacy-project" key={project.id}>
                  <div>
                    <strong>{project.name}</strong>
                    <span>Read-only compatibility record · host-path project</span>
                  </div>
                  <span className="status-pill status-neutral">{project.status}</span>
                </div>
              ))}
              <p className="small-note">These records do not grant new host filesystem authority and cannot be used as distributed projects.</p>
            </div>
          )}
        </section>

        <section className="dashboard-section" aria-labelledby="recent-conversations-heading">
          <SectionHeading icon={<MessageSquare size={17} />} title="Recent conversations" to="/chat" />
          <ResourceMessage loading={conversations.loading} error={conversations.error} stale={conversations.stale} />
          {conversations.data?.conversations.length ? (
            <ul className="compact-list">
              {conversations.data.conversations.slice(0, 6).map((conversation) => (
                <li key={conversation.id}>
                  <Link to={`/chat/${conversation.id}`} className="list-link">
                    <span className="list-main">
                      <strong>{conversation.title || "New conversation"}</strong>
                      <span>{conversation.model || "Model not selected"} · {conversation.project_id ? "Project chat" : "General chat"}</span>
                    </span>
                    <span className={`status-pill ${statusClass(conversation.state)}`}>{conversation.state}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : !conversations.loading && !conversations.error ? (
            <EmptyState title="No conversations yet" detail="Start a general chat without registering a project." action={<Button asChild><Link to="/chat">Start a chat</Link></Button>} />
          ) : null}
        </section>

        <section className="dashboard-section" aria-labelledby="tasks-heading">
          <SectionHeading icon={<Bot size={17} />} title="Agent Tasks" to="/agent-tasks" />
          <p className="muted-copy">Execution is disabled until Phase 13F.</p>
          {projects.data?.projects.map((project) => (
            <TaskSummary key={project.id} project={project} />
          ))}
          {!projects.loading && !projects.error && projects.data?.projects.length === 0 && (
            <EmptyState title="No executable Agent Tasks" detail="Task execution is not available in this phase." />
          )}
        </section>

        <section className="dashboard-section" aria-labelledby="devices-heading">
          <SectionHeading icon={<Smartphone size={17} />} title="Devices" to="/devices" />
          <ResourceMessage loading={devices.loading} error={devices.error} stale={devices.stale} />
          {devices.data?.devices.length ? (
            <ul className="compact-list">
              {devices.data.devices.slice(0, 4).map((device) => <DeviceSummary device={device} key={device.id} />)}
            </ul>
          ) : !devices.loading && !devices.error ? (
            <EmptyState title="No registered devices" detail="A registered device is not an operational Client Agent." />
          ) : null}
        </section>

        <section className="dashboard-section" aria-labelledby="models-heading">
          <SectionHeading icon={<Cpu size={17} />} title="Models and service health" />
          {models.loading ? <p className="muted-copy">Checking Ollama model availability…</p> : null}
          {models.error ? (
            <StatusMessage tone="warning" title="Ollama unavailable">
              Saved projects and conversations remain available. Reconnect the configured Ollama service to start a turn.
            </StatusMessage>
          ) : models.data ? (
            <div className="service-summary">
              <span className="status-dot status-dot-good" />
              <div><strong>{models.data.models.length ? "Ollama reachable" : "Ollama reachable; no models found"}</strong>
                <span>{models.data.models.length ? `${models.data.models.length} model${models.data.models.length === 1 ? "" : "s"} available` : "Install or make a chat model available to start a conversation."}</span>
              </div>
            </div>
          ) : null}
        </section>

        <section className="dashboard-section" aria-labelledby="sandboxes-heading">
          <SectionHeading icon={<SquareTerminal size={17} />} title="Sandboxes" to="/sandboxes" />
          <ResourceMessage error={sandboxes.error} />
          {sandboxes.data && (
            <StatusMessage tone={sandboxes.data.broker_available ? "warning" : "neutral"} title="Execution disabled">
              {sandboxes.data.broker_available
                ? "Broker metadata is available, but chat and Agent Task execution remain disabled."
                : "Sandbox Broker is not installed. No containers or execution targets are running."}
            </StatusMessage>
          )}
        </section>
      </div>
    </section>
  );
}

function ProjectOverview({ project }: { project: LogicalProjectResponse }) {
  const snapshots = useResource<SnapshotListResponse>(`/api/v1/logical-projects/${project.id}/snapshots`);
  const bindings = useResource<WorkspaceBindingListResponse>(`/api/v1/logical-projects/${project.id}/bindings`);
  const latest = snapshots.data?.snapshots[0];
  return (
    <article className="project-overview">
      <div className="project-overview-title">
        <span className="project-mark"><FolderKanban size={17} /></span>
        <div><strong>{project.name}</strong><span>Logical distributed project</span></div>
        <Button asChild variant="ghost" aria-label={`Open ${project.name} Workbench`}>
          <Link to={`/workbench/${project.id}`}><ArrowUpRight size={16} /></Link>
        </Button>
      </div>
      <div className="project-facts">
        <span><b>Source devices</b> {bindings.data?.bindings.length ?? (bindings.loading ? "Loading…" : "None")}</span>
        <span><b>Latest snapshot</b> {latest ? `${latest.state} · ${dateLabel(latest.created_at)}` : snapshots.loading ? "Loading…" : snapshots.error ? "Unavailable" : "None"}</span>
        <span><b>Project created</b> {dateLabel(project.created_at)}</span>
      </div>
      {(snapshots.error || bindings.error) && <p className="small-note">Some project status data could not be loaded.</p>}
    </article>
  );
}

function TaskSummary({ project }: { project: LogicalProjectResponse }) {
  const tasks = useResource<TaskListResponse>(`/api/v1/logical-projects/${project.id}/tasks`);
  if (!tasks.data && !tasks.loading && tasks.error) return <p className="small-note">{project.name}: task status unavailable.</p>;
  if (!tasks.data?.tasks.length) return null;
  return <p className="small-note">{project.name}: {tasks.data.tasks.length} saved task record(s), execution unavailable.</p>;
}

function DeviceSummary({ device }: { device: DeviceMetadataResponse }) {
  return (
    <li className="device-summary">
      <span className={`status-dot ${device.connected ? "status-dot-good" : device.state === "revoked" ? "status-dot-bad" : ""}`} />
      <span className="list-main"><strong>{deviceName(device)}</strong>
        <span>{device.state} · {device.connection_state === "connected" ? "connected now" : device.recently_active ? "recent authenticated activity" : "offline"}</span>
      </span>
    </li>
  );
}

export function ProjectsPage() {
  const logical = useResource<LogicalProjectListResponse>("/api/v1/logical-projects");
  const legacy = useResource<ProjectListResponse>("/api/v1/projects");
  const auth = useAuth();
  const [name, setName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const create = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!auth.csrfToken || !name.trim()) return;
    setCreating(true);
    setError(null);
    try {
      const bytes = crypto.getRandomValues(new Uint8Array(24));
      const key = Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
      await apiRequest<LogicalProjectResponse>("/api/v1/logical-projects", {
        method: "POST",
        body: JSON.stringify({ name: name.trim(), registration_key: key }),
      }, auth.csrfToken);
      setName("");
      logical.reload();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Project could not be created.");
    } finally {
      setCreating(false);
    }
  };
  return (
    <section className="page-stack">
      <PageHeading eyebrow="Project registry" title="Projects">
        Logical project identities organize metadata only. Creating one does not register a device, expose files, or grant a workspace mount.
      </PageHeading>
      <Card>
        <CardTitle>Create logical project</CardTitle>
        <form className="inline-form" onSubmit={(event) => void create(event)}>
          <label className="sr-only" htmlFor="project-name">Project name</label>
          <input id="project-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={128} placeholder="Project name" required />
          <Button disabled={creating || !auth.csrfToken}>{creating ? "Creating…" : "Create project"}</Button>
        </form>
        {error && <ErrorNotice message={error} />}
      </Card>
      <ResourceMessage loading={logical.loading} error={logical.error} stale={logical.stale} />
      {logical.data?.projects.length ? (
        <div className="project-cards">
          {logical.data.projects.map((project) => (
            <ProjectOverview key={project.id} project={project} />
          ))}
        </div>
      ) : !logical.loading && !logical.error ? (
        <EmptyState title="No logical projects" detail="Create a project identity above. A source device and snapshots are separate, explicit registrations." />
      ) : null}
      <section className="subsection">
        <h2>Legacy host-path projects</h2>
        <p className="muted-copy">Compatibility registrations remain read-only and are not converted into distributed projects.</p>
        <ResourceMessage loading={legacy.loading} error={legacy.error} />
        {legacy.data?.projects.length ? legacy.data.projects.map((project) => (
          <div className="legacy-project" key={project.id}>
            <div><strong>{project.name}</strong><span>Host-path compatibility record · {project.access}</span></div>
            <span className="status-pill status-neutral">{project.status}</span>
          </div>
        )) : !legacy.loading && !legacy.error ? <EmptyState title="No legacy project registrations" detail="No operator-configured host-path project is registered." /> : null}
      </section>
    </section>
  );
}

export function WorkbenchPage() {
  const { projectId = "" } = useParams();
  const location = useLocation();
  const project = useResource<LogicalProjectResponse>(`/api/v1/logical-projects/${projectId}`);
  const bindings = useResource<WorkspaceBindingListResponse>(`/api/v1/logical-projects/${projectId}/bindings`);
  const snapshots = useResource<SnapshotListResponse>(`/api/v1/logical-projects/${projectId}/snapshots`);
  const devices = useResource<DeviceListResponse>("/api/v1/devices");
  const activity = useResource<ProjectActivityListResponse>(`/api/v1/logical-projects/${projectId}/activity?limit=100`);
  const tasks = useResource<TaskListResponse>(`/api/v1/logical-projects/${projectId}/tasks`);
  const conversations = useResource<ChatConversationListResponse>(`/api/v1/chat/sessions?project_id=${projectId}`);
  const [detailOpen, setDetailOpen] = useState(true);
  const [detailWidth, setDetailWidth] = useState(304);
  const [panel, setPanel] = useState<"project" | "chat" | "snapshots" | "activity" | "memory">(
    () => location.pathname.includes("/chat") ? "chat" : "project",
  );
  const refreshProjectData = useCallback(() => {
    activity.reload();
    project.reload();
    bindings.reload();
    devices.reload();
    snapshots.reload();
    tasks.reload();
  }, [activity.reload, bindings.reload, devices.reload, project.reload, snapshots.reload, tasks.reload]);
  const style = { "--inspector-width": `${detailWidth}px` } as CSSProperties;
  if (project.error && !project.data) return <ErrorPage title="Project unavailable" message={project.error} />;
  return (
    <section className="page-stack workbench-page">
      <PageHeading eyebrow="Developer Workbench" title={project.data?.name ?? (project.loading ? "Loading project…" : "Project Workbench")}>
        Project-scoped chat and distributed metadata. This Workbench does not access a source workspace or execute tasks.
      </PageHeading>
      <div className="workbench-toolbar">
        <span className="status-pill status-neutral">Project {projectId.slice(0, 8)}</span>
        <div className="mode-links" aria-label="Workbench modes">
          <Link className="mode-link" to={`/projects/${projectId}/chat`}><MessageSquare size={15} /> Chat</Link>
          <Link className="mode-link" to={`/projects/${projectId}/agent-tasks`}><Bot size={15} /> Agent Tasks <span className="disabled-label">disabled</span></Link>
        </div>
        <Button variant="secondary" className="inspector-toggle" onClick={() => setDetailOpen((open) => !open)} aria-expanded={detailOpen}>
          {detailOpen ? "Hide details" : "Show details"}
        </Button>
      </div>
      <div className={`workbench-grid ${detailOpen ? "" : "workbench-no-inspector"}`} style={style}>
        <nav className="workbench-navigation" aria-label="Project navigation">
          <span className="eyebrow">Project</span>
          <button type="button" className={panel === "project" ? "selected" : ""} onClick={() => setPanel("project")}><FolderKanban size={16} />Overview</button>
          <button type="button" className={panel === "chat" ? "selected" : ""} onClick={() => setPanel("chat")}><MessageSquare size={16} />Chat</button>
          <button type="button" className={panel === "snapshots" ? "selected" : ""} onClick={() => setPanel("snapshots")}><Copy size={16} />Snapshots</button>
          <button type="button" className={panel === "activity" ? "selected" : ""} onClick={() => setPanel("activity")}><Activity size={16} />Activity</button>
          <button type="button" className={panel === "memory" ? "selected" : ""} onClick={() => setPanel("memory")}><CircleHelp size={16} />Memory status</button>
          <hr />
          <Link to="/projects"><ChevronRight size={15} />All projects</Link>
          <Link to={`/projects/${projectId}/chat`}><MessageSquare size={15} />Conversations</Link>
        </nav>
        <section className="workbench-main-pane" aria-label="Workbench content">
          {panel === "project" && (
            <>
              <div className="pane-heading"><div><span className="eyebrow">Project overview</span><h2>{project.data?.name ?? "Project details"}</h2></div>
                <Button asChild><Link to={`/projects/${projectId}/chat`}><MessageSquare size={16} />Open project chat</Link></Button>
              </div>
              <div className="workbench-content-grid">
                <InfoCard title="Source Device" value={bindings.data?.bindings[0] ? `${deviceNameFor(bindings.data.bindings[0].device_id)} · ${bindings.data.bindings[0].name}` : "No device bindings"} detail={devices.data?.devices.find((device) => device.id === bindings.data?.bindings[0]?.device_id)?.connection_state ?? "Connection status unavailable"} loading={bindings.loading || devices.loading} error={bindings.error || devices.error} />
                <InfoCard title="Execution Target" value="Unavailable" detail="Sandbox Broker is not installed; no task can be executed." />
                <InfoCard title="Apply Destination" value="Unavailable" detail="No client-side apply destination exists in this phase." />
                <InfoCard title="Snapshots" value={snapshots.data ? `${snapshots.data.snapshots.length} retained record(s)` : "No snapshots"} detail="Immutable source metadata; no source files are exposed to Chat." loading={snapshots.loading} error={snapshots.error} />
                <InfoCard title="Agent Tasks" value={tasks.data ? `${tasks.data.tasks.length} saved record(s)` : "No task records"} detail="Execution remains disabled until Phase 13F." loading={tasks.loading} error={tasks.error} />
                <InfoCard title="Project conversations" value={conversations.data ? `${conversations.data.conversations.length} conversation(s)` : "No conversations"} detail="Project association is metadata only." loading={conversations.loading} error={conversations.error} />
              </div>
              <WorkspaceBindingsControl
                projectId={projectId}
                bindings={bindings.data?.bindings ?? []}
                devices={devices.data?.devices ?? []}
                onChanged={refreshProjectData}
              />
            </>
          )}
          {panel === "chat" && <ChatPage embedded />}
          {panel === "snapshots" && <SnapshotPanel
            projectId={projectId}
            bindings={bindings.data?.bindings ?? []}
            devices={devices.data?.devices ?? []}
            data={snapshots.data}
            loading={snapshots.loading}
            error={snapshots.error}
            onRequested={refreshProjectData}
          />}
          {panel === "activity" && <ActivityPanel
            projectId={projectId}
            data={activity.data}
            loading={activity.loading}
            error={activity.error}
            reload={refreshProjectData}
          />}
          {panel === "memory" && <StatusMessage tone="neutral" title="Project memory unavailable">Phase 12 memory is not automatically associated with logical projects. No memory content is read or migrated here.</StatusMessage>}
        </section>
        {detailOpen && (
          <aside className="details-pane" aria-label="Project details inspector">
            <div className="inspector-heading"><span className="eyebrow">Inspector</span><ShieldCheck size={16} /></div>
            <h2>Project context</h2>
            <dl className="detail-list">
              <dt>Identity</dt><dd>{project.data?.id ?? projectId}</dd>
              <dt>Project type</dt><dd>Logical distributed project</dd>
              <dt>Created</dt><dd>{project.data ? dateLabel(project.data.created_at) : "—"}</dd>
              <dt>Source binding</dt><dd>{bindings.data?.bindings[0]?.name ?? "Not registered"}</dd>
              <dt>Source device</dt><dd>{bindings.data?.bindings[0] ? deviceNameFor(bindings.data.bindings[0].device_id) : "Not registered"}</dd>
              <dt>Latest snapshot</dt><dd>{snapshots.data?.snapshots[0] ? dateLabel(snapshots.data.snapshots[0].created_at) : "No snapshots"}</dd>
              <dt>Snapshot state</dt><dd>{snapshots.data?.snapshots[0]?.state ?? "No snapshots"}</dd>
            </dl>
            <label className="resize-control" htmlFor="inspector-size">Inspector width</label>
            <input id="inspector-size" type="range" min={248} max={480} step={8} value={detailWidth} onChange={(event) => setDetailWidth(Number(event.target.value))} />
            <p className="small-note">Use the arrow keys to resize this panel.</p>
            {tasks.data?.execution_available === false && <p className="boundary-note">Task execution is unavailable.</p>}
          </aside>
        )}
      </div>
    </section>
  );
}

function InfoCard({ title, value, detail, loading, error }: { title: string; value: string; detail: string; loading?: boolean; error?: string | null }) {
  return <Card className="info-card"><span className="eyebrow">{title}</span><CardTitle>{loading ? "Loading…" : value}</CardTitle><p className="muted-copy">{error ? "Status is unavailable." : detail}</p></Card>;
}

function WorkspaceBindingsControl({ projectId, bindings, devices, onChanged }: {
  projectId: string;
  bindings: WorkspaceBindingListResponse["bindings"];
  devices: DeviceMetadataResponse[];
  onChanged: () => void;
}) {
  const auth = useAuth();
  const [deviceId, setDeviceId] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const authorizedDevices = devices.filter((device) => device.state === "authorized");
  const selectedDeviceId = deviceId || authorizedDevices[0]?.id || "";
  const createBinding = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!auth.csrfToken || !selectedDeviceId || !name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest(
        `/api/v1/logical-projects/${projectId}/bindings`,
        { method: "POST", body: JSON.stringify({ device_id: selectedDeviceId, name: name.trim() }) },
        auth.csrfToken,
      );
      setName("");
      onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Workspace binding could not be created.");
    } finally {
      setBusy(false);
    }
  };
  return <section className="subsection">
    <h2>Authorized workspaces</h2>
    <p className="muted-copy">A server binding associates this project with one paired device; the local directory is chosen and stored only by that Client Agent.</p>
    {authorizedDevices.length > 0 && <form className="inline-form" onSubmit={(event) => void createBinding(event)}>
      <label htmlFor="binding-device">Authorized device</label>
      <select id="binding-device" value={selectedDeviceId} onChange={(event) => setDeviceId(event.target.value)}>
        {authorizedDevices.map((device) => <option key={device.id} value={device.id}>{deviceName(device)} · {device.connection_state}</option>)}
      </select>
      <label className="sr-only" htmlFor="binding-name">Workspace alias</label>
      <input id="binding-name" value={name} onChange={(event) => setName(event.target.value)} maxLength={128} placeholder="Workspace alias" required />
      <Button disabled={busy || !auth.csrfToken}>{busy ? "Registering…" : "Create binding"}</Button>
    </form>}
    {!authorizedDevices.length && <p className="small-note">Authorize a paired device on the Devices page before creating a workspace binding.</p>}
    {error && <ErrorNotice message={error} />}
    {bindings.length > 0 && <ul className="compact-list">{bindings.map((binding) => <li key={binding.id}>
      <span className="list-main"><strong>{binding.name} · {deviceNameFor(binding.device_id)}</strong><span>Binding ID {binding.id} · {binding.status}; add the local directory with synai-client on that device.</span></span>
      <span className={`status-pill ${statusClass(binding.status)}`}>{binding.status}</span>
    </li>)}</ul>}
  </section>;
}

function SnapshotPanel({ projectId, bindings, devices, data, loading, error, onRequested }: {
  projectId: string;
  bindings: WorkspaceBindingListResponse["bindings"];
  devices: DeviceMetadataResponse[];
  data: SnapshotListResponse | null;
  loading: boolean;
  error: string | null;
  onRequested: () => void;
}) {
  return <div><span className="eyebrow">Snapshot history</span><h2>Immutable snapshots</h2>
    <p className="muted-copy">Snapshot creation is read-only. A request is sent only to an online Client Agent, which must independently show a preview and obtain local user consent. Code execution remains unavailable.</p>
    {bindings.filter((binding) => binding.status === "active").map((binding) => {
      const device = devices.find((item) => item.id === binding.device_id);
      return <SnapshotRequestControl key={binding.id} projectId={projectId} binding={binding} connected={device?.connected ?? false} onRequested={onRequested} />;
    })}
    <ResourceMessage loading={loading} error={error} />
    {data?.snapshots.length ? <ul className="compact-list">{data.snapshots.map((snapshot) => {
      const fileCount = Array.isArray(snapshot.manifest.files) ? snapshot.manifest.files.length : 0;
      return <li key={snapshot.snapshot_id}>
        <span className="list-main"><strong>{snapshot.snapshot_id.slice(0, 12)}</strong><span>
          {dateLabel(snapshot.created_at)} · Device {deviceNameFor(snapshot.source_device_id)} · Binding {snapshot.workspace_binding_id.slice(0, 8)} · {fileCount} files · {formatBytes(snapshot.total_bytes)}
        </span></span><span className={`status-pill ${statusClass(snapshot.state)}`}>{snapshot.state}</span>
      </li>;
    })}</ul> : !loading && !error ? <EmptyState title="No snapshots" detail="Snapshots require an authorized local workspace and explicit approval on the Client Agent." /> : null}
  </div>;
}

function SnapshotRequestControl({ projectId, binding, connected, onRequested }: {
  projectId: string;
  binding: WorkspaceBindingListResponse["bindings"][number];
  connected: boolean;
  onRequested: () => void;
}) {
  const auth = useAuth();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const request = async () => {
    if (!auth.csrfToken || !window.confirm(`Ask ${binding.name} to preview a new read-only snapshot? The Client Agent will require local approval before any files are sent.`)) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const result = await apiRequest<SnapshotRequestResponse>(
        `/api/v1/logical-projects/${projectId}/bindings/${binding.id}/snapshot-requests`,
        { method: "POST" },
        auth.csrfToken,
      );
      setMessage(`Request sent; waiting for local confirmation (expires ${dateLabel(result.expires_at)}).`);
      window.setTimeout(onRequested, 1500);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Snapshot request could not be sent.");
    } finally {
      setBusy(false);
    }
  };
  return <div className="subsection">
    <Button variant="secondary" disabled={!connected || busy || !auth.csrfToken} onClick={() => void request()}>
      {busy ? "Requesting…" : `Request snapshot · ${binding.name}`}
    </Button>
    {!connected && <p className="small-note">Client Agent is disconnected; no request was sent.</p>}
    {message && <p role="status" className="small-note">{message}</p>}
    {error && <ErrorNotice message={error} />}
  </div>;
}

function ActivityPanel({ projectId, data, loading, error, reload }: {
  projectId: string;
  data: ProjectActivityListResponse | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
}) {
  const [streamStatus, setStreamStatus] = useState("connecting");
  const cursor = useRef<number | null>(null);
  useEffect(() => {
    cursor.current = null;
  }, [projectId]);
  useEffect(() => {
    if (!data || data.project_id !== projectId) return;
    let active = true;
    let socket: WebSocket | null = null;
    let retry: number | undefined;
    let delay = 700;
    if (cursor.current === null) cursor.current = data.cursor;
    const connect = () => {
      if (!active) return;
      setStreamStatus(cursor.current ? "reconnecting" : "connecting");
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      socket = new WebSocket(
        `${protocol}//${window.location.host}/api/v1/events/v1/projects/${projectId}?after=${cursor.current ?? 0}`,
      );
      socket.onopen = () => {
        delay = 700;
        setStreamStatus("connected");
      };
      socket.onmessage = (message) => {
        let event: ProjectActivityEvent;
        try {
          event = JSON.parse(message.data) as ProjectActivityEvent;
        } catch {
          setStreamStatus("resynchronizing");
          reload();
          return;
        }
        if (event.schema_version !== 1 || event.project_id !== projectId) return;
        if (event.type === "project_snapshot" || event.type === "resynchronization_required") {
          cursor.current = Math.max(cursor.current ?? 0, event.event_id);
          setStreamStatus(event.type === "project_snapshot" ? "connected" : "resynchronizing");
          reload();
          return;
        }
        const previous = cursor.current ?? 0;
        if (event.event_id <= previous) return;
        cursor.current = event.event_id;
        if (event.event_id !== previous + 1) setStreamStatus("resynchronizing");
        reload();
      };
      socket.onclose = (event) => {
        if (!active) return;
        if (event.code === 4401) {
          notifySessionExpired();
          setStreamStatus("session expired");
          return;
        }
        if (event.code === 4404) {
          setStreamStatus("project unavailable");
          return;
        }
        setStreamStatus("reconnecting");
        retry = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, 10_000);
      };
      socket.onerror = () => setStreamStatus("reconnecting");
    };
    connect();
    return () => {
      active = false;
      if (retry) window.clearTimeout(retry);
      socket?.close();
    };
  }, [data?.project_id, projectId, reload]);

  const entries = data?.events ?? [];
  return <div>
    <span className="eyebrow">Project history</span><h2>Activity</h2>
    <p className="small-note" role="status" aria-live="polite">
      {loading ? "Loading persisted activity…" : error ? `Activity unavailable: ${error}` : `Live stream ${streamStatus}.`}
    </p>
    {entries.length ? <ul className="compact-list">{entries.map((entry) => (
      <li key={entry.event_id}>
        <span className="list-main">
          <strong>{activityLabel(entry.type, entry.payload)}</strong>
          <span>{dateLabel(entry.created_at)}</span>
        </span>
        <span className="status-pill status-neutral">#{entry.event_id}</span>
      </li>
    ))}</ul> : !loading && !error ? <EmptyState title="No project activity" detail="Persisted project, binding, and snapshot changes will appear here." /> : null}
  </div>;
}

type ProjectActivityEvent = ProjectActivityListResponse["events"][number];

export function ChatPage({ embedded = false }: { embedded?: boolean }) {
  const { projectId, conversationId } = useParams();
  const navigate = useNavigate();
  const auth = useAuth();
  const models = useResource<ModelListResponse>("/api/v1/models");
  const historyPath = projectId
    ? `/api/v1/chat/sessions?project_id=${encodeURIComponent(projectId)}`
    : "/api/v1/chat/sessions?limit=100";
  const history = useResource<ChatConversationListResponse>(historyPath);
  const current = useResource<ChatConversationResponse>(
    conversationId ? `/api/v1/chat/sessions/${conversationId}` : null,
  );
  const [liveSession, setLiveSession] = useState<ChatConversationResponse | null>(null);
  const [modelOverride, setModelOverride] = useState<{ scope: number; model: string } | null>(null);
  const [sending, setSending] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [eventStatus, setEventStatus] = useState<"connecting" | "connected" | "reconnecting" | "offline">("offline");
  const [draft, setDraft] = useState(() => readDraft(draftKey(conversationId, projectId)));
  const chatGeneration = useRef(draftGeneration());
  const composer = useRef<HTMLTextAreaElement>(null);
  const scrollRegion = useRef<HTMLDivElement>(null);
  const nearBottom = useRef(true);
  const cursor = useRef(0);
  const currentData = useRef(current.data);
  const routeConversation = useRef(conversationId ?? "");
  const routeKey = `${projectId ?? ""}:${conversationId ?? ""}`;
  const modelScope = useRef({ routeKey, generation: 0 });
  if (modelScope.current.routeKey !== routeKey) {
    modelScope.current = {
      routeKey,
      generation: modelScope.current.generation + 1,
    };
  }
  const currentModelScope = modelScope.current.generation;
  routeConversation.current = conversationId ?? "";
  useEffect(() => {
    currentData.current = current.data;
  }, [current.data]);
  const session = liveSession?.id === conversationId ? liveSession : current.data;
  const messages = session?.messages ?? [];
  const selectedModel = (modelOverride?.scope === currentModelScope ? modelOverride.model : null) ?? (
    (conversationId && current.data?.id === conversationId && current.data.model)
      ? current.data.model
      : models.data?.models[0]?.name ?? ""
  );
  const selectedModelRef = useRef(selectedModel);
  selectedModelRef.current = selectedModel;
  const running = (Boolean(conversationId) && session?.state === "running") || sending;

  useEffect(() => {
    setDraft(readDraft(draftKey(conversationId, projectId)));
    setLiveSession(null);
    setNotice(null);
  }, [conversationId, projectId]);

  useEffect(() => {
    if (current.data?.id === conversationId) setLiveSession(current.data);
  }, [current.data, conversationId]);

  useEffect(() => {
    if (nearBottom.current && scrollRegion.current) {
      scrollRegion.current.scrollTop = scrollRegion.current.scrollHeight;
    }
  }, [messages]);

  useEffect(() => {
    if (!conversationId) {
      setEventStatus("offline");
      return;
    }
    let active = true;
    let socket: WebSocket | null = null;
    let retry: number | undefined;
    let delay = 700;
    cursor.current = 0;
    const refresh = () => current.reload();
    const connect = () => {
      if (!active) return;
      setEventStatus(cursor.current ? "reconnecting" : "connecting");
      const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
      const after = cursor.current ? `?after=${cursor.current}` : "";
      socket = new WebSocket(`${protocol}//${window.location.host}/api/v1/events/v1/chat/${conversationId}${after}`);
      socket.onopen = () => {
        delay = 700;
        setEventStatus("connected");
      };
      socket.onmessage = (message) => {
        let event: ChatEvent;
        try {
          event = JSON.parse(message.data) as ChatEvent;
        } catch {
          setNotice("Live update was invalid. Reload the saved conversation.");
          return;
        }
        if (event.schema_version !== 1 || event.conversation_id !== conversationId) return;
        if (event.type === "resynchronization_required") {
          cursor.current = event.event_id;
          refresh();
          return;
        }
        if (event.type === "session_snapshot") {
          cursor.current = Math.max(cursor.current, event.event_id);
          refresh();
          return;
        }
        if (event.event_id <= cursor.current) return;
        if (event.event_id !== cursor.current + 1) {
          cursor.current = event.event_id;
          refresh();
          setNotice("Some live events were missed. Reloaded the saved conversation.");
          return;
        }
        cursor.current = event.event_id;
        if (event.type === "turn_started") {
          setLiveSession((existing) => {
            const base = existing?.id === conversationId ? existing : currentData.current;
            if (!base) return base;
            const updated = { ...base, state: "running" as const, messages: [...(base.messages ?? [])] };
            const last = updated.messages.at(-1);
            if (last?.role !== "assistant" || last.status !== "streaming") {
              updated.messages.push({
                role: "assistant", content: "", thinking: "", status: "streaming",
                created_at: new Date().toISOString(),
              });
            }
            return updated;
          });
          refresh();
        } else if (event.type === "content_delta" || event.type === "thinking_delta") {
          const text = typeof event.payload.text === "string" ? event.payload.text : "";
          const currentConversation = liveSession?.id === conversationId
            ? liveSession
            : currentData.current;
          if (!currentConversation || currentConversation.id !== conversationId) {
            refresh();
            return;
          }
          setLiveSession((existing) => {
            const base = existing?.id === conversationId ? existing : currentData.current;
            if (!base) return base;
            const updated = { ...base, state: "running" as const, messages: [...(base.messages ?? [])] };
            let assistantIndex = -1;
            for (let index = updated.messages.length - 1; index >= 0; index -= 1) {
              if (updated.messages[index].role === "assistant") {
                assistantIndex = index;
                break;
              }
            }
            if (assistantIndex < 0 || updated.messages.at(-1)?.role !== "assistant") {
              updated.messages.push({
                role: "assistant", content: "", thinking: "", status: "streaming",
                created_at: new Date().toISOString(),
              });
              assistantIndex = updated.messages.length - 1;
            }
            const target = updated.messages[assistantIndex];
            updated.messages[assistantIndex] = {
              ...target,
              content: event.type === "content_delta" ? target.content + text : target.content,
              thinking: event.type === "thinking_delta" ? target.thinking + text : target.thinking,
              status: "streaming",
            };
            return updated;
          });
        } else if (event.type === "provider_unavailable"
          || event.type.startsWith("turn_")) {
          refresh();
          if (event.type === "turn_completed") setNotice("Response complete.");
          if (event.type === "turn_cancelled") setNotice("Generation stopped. Partial response was saved.");
          if (event.type === "turn_interrupted") setNotice("Previous response was interrupted and saved; it will not be replayed.");
          if (event.type === "turn_failed") setNotice("The response could not be completed. Partial output was saved.");
          if (event.type === "provider_unavailable") setNotice("Ollama is unavailable. Your conversation is saved; try again when the provider is available.");
        }
      };
      socket.onclose = (event) => {
        if (!active) return;
        if (event.code === 4401) {
          notifySessionExpired();
          setEventStatus("offline");
          setNotice("Your browser session expired. Sign in again to continue.");
          return;
        }
        setEventStatus("reconnecting");
        refresh();
        retry = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, 10_000);
      };
      socket.onerror = () => setEventStatus("reconnecting");
    };
    connect();
    return () => {
      active = false;
      if (retry) window.clearTimeout(retry);
      socket?.close();
    };
  }, [conversationId, current.reload]);

  const setDraftValue = (value: string) => {
    if (chatGeneration.current !== draftGeneration()) return;
    setDraft(value);
    writeDraft(draftKey(conversationId, projectId), value, chatGeneration.current);
  };
  const routeFor = (id?: string) => embedded
    ? `/workbench/${projectId}/chat${id ? `/${id}` : ""}`
    : projectId
      ? `/projects/${projectId}/chat${id ? `/${id}` : ""}`
      : `/chat${id ? `/${id}` : ""}`;

  const send = async () => {
    if (!draft.trim()) return;
    if (running) {
      setNotice("A response is already running. Stop it before sending another message.");
      return;
    }
    if (!auth.csrfToken) {
      setNotice("Your browser session expired. Sign in again to continue.");
      return;
    }
    const model = selectedModelRef.current;
    if (!model) {
      setNotice(models.error ? "Ollama is unavailable. Your draft is preserved." : "Select an available chat model first.");
      return;
    }
    setSending(true);
    setNotice(null);
    let activeId = conversationId;
    const prompt = draft;
    const originalDraftKey = draftKey(conversationId, projectId);
    try {
      if (!activeId) {
        const created = await apiRequest<ChatConversationResponse>("/api/v1/chat/sessions", {
          method: "POST",
          body: JSON.stringify({ model, project_id: projectId ?? null }),
        }, auth.csrfToken);
        if (chatGeneration.current !== draftGeneration()) return;
        activeId = created.id;
        writeDraft(draftKey(activeId, projectId), prompt, chatGeneration.current);
        navigate(routeFor(activeId));
        history.reload();
      }
      await apiRequest(`/api/v1/chat/sessions/${activeId}/turns`, {
        method: "POST",
        body: JSON.stringify({ prompt, model }),
      }, auth.csrfToken);
      if (chatGeneration.current !== draftGeneration()) return;
      writeDraft(draftKey(activeId, projectId), "", chatGeneration.current);
      writeDraft(originalDraftKey, "", chatGeneration.current);
      if (routeConversation.current === activeId) {
        setDraft("");
        setLiveSession((existing) => {
          const base = existing?.id === activeId ? existing : currentData.current;
          if (!base || base.id !== activeId) return existing;
          const updated = { ...base, state: "running" as const, messages: [...(base.messages ?? [])] };
          const last = updated.messages.at(-1);
          if (last?.role !== "user" || last.content !== prompt) {
            updated.messages.push({
              role: "user", content: prompt, thinking: "", status: "complete",
              created_at: new Date().toISOString(),
            });
          }
          if (updated.messages.at(-1)?.role !== "assistant") {
            updated.messages.push({
              role: "assistant", content: "", thinking: "", status: "streaming",
              created_at: new Date().toISOString(),
            });
          }
          return updated;
        });
        current.reload();
        setNotice("Generating response…");
        composer.current?.focus();
      }
    } catch (cause) {
      if (chatGeneration.current !== draftGeneration()) return;
      if (activeId) writeDraft(draftKey(activeId, projectId), prompt, chatGeneration.current);
      if (routeConversation.current === (activeId ?? "")) {
        setDraft(prompt);
        setNotice(cause instanceof Error ? cause.message : "The message could not be sent. Your draft is preserved.");
      }
    } finally {
      setSending(false);
    }
  };

  const stop = async () => {
    if (!conversationId || !auth.csrfToken) return;
    setNotice("Stopping generation…");
    try {
      await apiRequest(`/api/v1/chat/sessions/${conversationId}/cancel`, { method: "POST" }, auth.csrfToken);
    } catch (cause) {
      setNotice(cause instanceof Error ? cause.message : "Generation could not be stopped.");
    }
  };

  const onComposerKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  const conversations = history.data?.conversations ?? [];
  const availableModels = models.data?.models ?? [];
  return (
    <section className={`chat-layout${embedded ? " chat-layout-embedded" : ""}`} aria-label="Browser chat">
      <aside className="chat-sidebar">
        <div className="chat-sidebar-heading"><span className="eyebrow">{projectId ? "Project conversations" : "Your conversations"}</span>
          <Button
            variant="secondary"
            onClick={() => {
              modelScope.current = {
                routeKey,
                generation: modelScope.current.generation + 1,
              };
              setModelOverride(null);
              navigate(routeFor());
            }}
          ><Plus size={16} />New chat</Button>
        </div>
        <ResourceMessage loading={history.loading} error={history.error} stale={history.stale} />
        <nav className="conversation-list" aria-label="Conversation history">
          {conversations.map((item) => (
            <Link key={item.id} to={routeFor(item.id)} className={`conversation-link ${item.id === conversationId ? "active" : ""}`}>
              <MessageSquare size={15} aria-hidden="true" />
              <span><strong>{item.title || "New conversation"}</strong><small>{item.model || "No model selected"} · {dateLabel(item.updated_at)}</small></span>
            </Link>
          ))}
          {!history.loading && !history.error && conversations.length === 0 && <p className="small-note">No saved conversations yet.</p>}
        </nav>
      </aside>
      <div className="chat-main">
        <header className="chat-toolbar">
          <div><span className="eyebrow">{projectId ? "Project context · metadata only" : "General conversation"}</span>
            <h1>{session?.title || (conversationId ? "Conversation" : "New conversation")}</h1></div>
          <label className="model-picker"><span>Model</span>
            <select
              value={selectedModel}
              onChange={(event) => {
                const model = event.target.value;
                selectedModelRef.current = model;
                setModelOverride({ scope: currentModelScope, model });
              }}
              disabled={models.loading || availableModels.length === 0}
            >
              {!availableModels.length && <option value="">{models.error ? "Ollama unavailable" : "No models available"}</option>}
              {session?.model && !availableModels.some((model) => model.name === session.model)
                && <option value={session.model}>{session.model} (unavailable)</option>}
              {availableModels.map((model) => <option value={model.name} key={model.name}>{model.name}</option>)}
            </select>
          </label>
        </header>
        <ResourceMessage loading={current.loading} error={current.error} />
        {models.error && <StatusMessage tone="warning" title="Model provider unavailable">Saved conversation history remains available; your draft will not be discarded.</StatusMessage>}
        <div
          ref={scrollRegion}
          className="message-scroll-region"
          onScroll={(event) => {
            const node = event.currentTarget;
            nearBottom.current = node.scrollHeight - node.scrollTop - node.clientHeight < 96;
          }}
          aria-label="Conversation messages"
        >
          {messages.length === 0 ? (
            <div className="chat-welcome">
              <div className="welcome-mark"><MessageSquare size={22} /></div>
              <h2>{projectId ? "Chat about your project" : "What would you like to talk about?"}</h2>
              <p>{projectId ? "The project reference is metadata only. No source files or client workspace are provided to the model." : "Start a general conversation. A project registration is not required."}</p>
            </div>
          ) : messages.map((message, index) => (
            <article className={`message-row message-${message.role}`} key={`${message.created_at}-${index}`}>
              <div className="message-avatar" aria-hidden="true">{message.role === "assistant" ? <Bot size={16} /> : <span>You</span>}</div>
              <div className="message-body">
                <div className="message-meta"><strong>{message.role === "assistant" ? "SynAI" : "You"}</strong>
                  <span>{message.status === "streaming" ? "Generating…" : message.status !== "complete" ? message.status : ""}</span>
                  <CopyMessageButton content={message.content} />
                </div>
                {message.content ? <MessageContent content={message.content} /> : message.status === "streaming" ? <span className="typing-indicator" aria-hidden="true"><i /><i /><i /></span> : null}
                {message.thinking && <details className="thinking-details"><summary>Model reasoning</summary><p>{message.thinking}</p></details>}
              </div>
            </article>
          ))}
          <div className="scroll-anchor" />
        </div>
        <div className="chat-composer-area">
          <div className="chat-live-status" role="status" aria-live="polite">{notice || (eventStatus === "reconnecting" ? "Reconnecting to live updates…" : eventStatus === "connected" && running ? "Response is streaming." : "")}</div>
          <form className="chat-composer" onSubmit={(event) => { event.preventDefault(); void send(); }}>
            <label className="sr-only" htmlFor="chat-draft">Message</label>
            <textarea
              ref={composer}
              id="chat-draft"
              value={draft}
              onChange={(event) => setDraftValue(event.target.value)}
              onKeyDown={onComposerKey}
              rows={3}
              maxLength={32_768}
              placeholder="Message SynAI…"
              aria-describedby="composer-help"
              disabled={sending}
            />
            <div className="composer-footer">
              <span id="composer-help">Enter to send · Shift+Enter for a new line</span>
              {running && conversationId
                ? <Button type="button" variant="secondary" onClick={() => void stop()}><XCircle size={16} />Stop generation</Button>
                : <Button type="submit" disabled={!draft.trim() || sending || !auth.csrfToken}><MessageSquare size={16} />{sending ? "Sending…" : "Send"}</Button>}
            </div>
          </form>
          <p className="composer-boundary">Chat has no tools, terminal, filesystem, or patch authority. Model output may be inaccurate.</p>
        </div>
      </div>
    </section>
  );
}

function CopyMessageButton({ content }: { content: string }) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      setCopied(true);
      setError(false);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setError(true);
    }
  };
  if (!content) return null;
  return <button type="button" className="copy-button message-copy" onClick={() => void copy()} aria-label="Copy message">
    {copied ? <Check size={14} /> : <Copy size={14} />}{error ? "Unavailable" : copied ? "Copied" : "Copy"}
  </button>;
}

type ChatEvent = {
  schema_version: 1;
  event_id: number;
  conversation_id: string;
  type:
    | "session_snapshot"
    | "turn_started"
    | "content_delta"
    | "thinking_delta"
    | "turn_completed"
    | "turn_cancelled"
    | "turn_interrupted"
    | "turn_failed"
    | "provider_unavailable"
    | "resynchronization_required";
  payload: Record<string, unknown>;
};

function draftKey(conversationId?: string, projectId?: string) {
  return conversationId ?? `new:${projectId ?? "general"}`;
}

async function withTaskDeadline<T>(request: (signal: AbortSignal) => Promise<T>): Promise<T> {
  const controller = new AbortController();
  let timer: number | undefined;
  try {
    return await Promise.race([
      request(controller.signal),
      new Promise<never>((_, reject) => {
        timer = window.setTimeout(() => {
          reject(new Error("Task request timed out."));
          controller.abort();
        }, 8000);
      }),
    ]);
  } finally {
    window.clearTimeout(timer);
  }
}

function taskFailureMessage(cause: unknown, fallback: string): string {
  if (cause instanceof ApiError && cause.code === "csrf_rejected") {
    return "Browser verification changed or expired. Reload this tab before deliberately retrying; no action was retried.";
  }
  return cause instanceof Error ? cause.message : fallback;
}

export function AgentTasksPage() {
  const projects = useResource<LogicalProjectListResponse>("/api/v1/logical-projects");
  const capability = useResource<ProductionTaskCapabilityResponse>("/api/v1/production-tasks/capability");
  const auth = useAuth();
  const { projectId } = useParams();
  const [selectedProject, setSelectedProject] = useState(projectId ?? "");
  const [selectedSnapshot, setSelectedSnapshot] = useState("");
  const [goal, setGoal] = useState("");
  const [targetId, setTargetId] = useState("");
  const [selectedTask, setSelectedTask] = useState("");
  const [busy, setBusy] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createNotice, setCreateNotice] = useState<string | null>(null);
  const recovery = useTaskCreationRecovery(auth.sessionBinding);
  const [uncertainCreate, setUncertainCreate] = useState<TaskCreationAttempt | null>(null);
  const [listRevision, setListRevision] = useState(0);
  const createKey = useRef<string | null>(null);
  const projectEpoch = useRef(0);
  const taskPageActive = useRef(true);
  useEffect(() => {
    taskPageActive.current = true;
    return () => { taskPageActive.current = false; };
  }, []);
  useLayoutEffect(() => { projectEpoch.current += 1; setSelectedProject(projectId ?? ""); setSelectedSnapshot(""); setSelectedTask(""); }, [projectId]);
  useEffect(() => { createKey.current = null; }, [selectedProject, selectedSnapshot, targetId, goal]);
  useEffect(() => {
    const targets = capability.data?.targets ?? [];
    if (targets.length === 1) setTargetId(targets[0].target_id);
  }, [capability.data]);
  const snapshots = useResource<SnapshotListResponse>(selectedProject ? `/api/v1/logical-projects/${selectedProject}/snapshots` : null);
  const enabled = capability.data?.admission_available === true && capability.data.execution_available === true;
  const target = capability.data?.targets?.find((item) => item.target_id === targetId);
  const pendingCreation = recovery.state?.pending;
  const creationExhausted = recovery.state?.generation === Number.MAX_SAFE_INTEGER;
  useEffect(() => {
    if (recovery.state && uncertainCreate
      && (recovery.state.pending || recovery.state.generation !== uncertainCreate.generation)) {
      setUncertainCreate(null);
      createKey.current = null;
    }
  }, [recovery.state, uncertainCreate]);
  const create = async (retry?: TaskCreationAttempt) => {
    if (!enabled || !auth.csrfToken || !auth.sessionBinding || busy || !recovery.state || recovery.error || recovery.state.pending) return;
    if (!retry && (creationExhausted || uncertainCreate || !selectedProject || !selectedSnapshot || !target || !goal.trim())) return;
    if (retry && retry.generation !== recovery.state.generation) return;
    const idempotencyKey = retry?.idempotencyKey ?? createKey.current ?? taskRequestKey();
    if (!retry) createKey.current = idempotencyKey;
    const attempt = retry ?? {
      projectId: selectedProject, snapshotId: selectedSnapshot, targetId, goal, idempotencyKey,
      generation: recovery.state.generation,
    };
    const binding = auth.sessionBinding;
    const csrfToken = auth.csrfToken;
    const generation = currentSessionGeneration();
    const epoch = projectEpoch.current;
    const superseded = (taskId?: string) => {
      const current = recovery.current();
      if (!current) return true;
      if (current.generation !== attempt.generation) return true;
      const pending = current.pending;
      return !!pending && (pending.project_id !== attempt.projectId || pending.snapshot_id !== attempt.snapshotId
        || pending.target_id !== attempt.targetId || pending.goal !== attempt.goal
        || pending.idempotency_key !== attempt.idempotencyKey || (!!taskId && pending.task_id !== taskId));
    };
    const noteSuperseded = () => {
      setUncertainCreate(null);
      setCreateNotice("A newer or different task creation was observed. Review the current server recovery record.");
    };
    setUncertainCreate(attempt);
    setBusy(true);
    setCreateError(null);
    setCreateNotice(null);
    try {
      const task = await withTaskDeadline((signal) => apiRequest<unknown>(
        `/api/v1/logical-projects/${attempt.projectId}/production-tasks`,
        { method: "POST", signal, headers: { "X-SynAI-Session-Binding": binding }, body: JSON.stringify({ snapshot_id: attempt.snapshotId, target_id: attempt.targetId, goal: attempt.goal, idempotency_key: attempt.idempotencyKey, creation_generation: attempt.generation }) },
        csrfToken,
      ));
      if (!taskPageActive.current || generation !== currentSessionGeneration()) return;
      if (!validCreatedTask(task, attempt)) throw new Error("Task response is invalid or has the wrong authority.");
      const confirmed = await withTaskDeadline((signal) => readTaskCreationRecovery(binding, signal));
      if (!taskPageActive.current || generation !== currentSessionGeneration()) return;
      const pending = confirmed.pending;
      if (confirmed.generation !== attempt.generation || !pending || pending.task_id !== task.task_id
        || pending.project_id !== attempt.projectId || pending.snapshot_id !== attempt.snapshotId
        || pending.target_id !== attempt.targetId || pending.goal !== attempt.goal
        || pending.idempotency_key !== attempt.idempotencyKey || superseded(task.task_id)) {
        noteSuperseded();
        return;
      }
      setUncertainCreate(null);
      if (epoch !== projectEpoch.current || selectedProject !== attempt.projectId) {
        setCreateNotice(`Task ${task.task_id.slice(0, 12)} was created for project ${attempt.projectId}. Select that project to inspect it.`);
        return;
      }
      if (retry && selectedSnapshot === attempt.snapshotId && targetId === attempt.targetId && goal === attempt.goal) {
        createKey.current = attempt.idempotencyKey;
      }
      setSelectedTask(task.task_id);
      setListRevision((value) => value + 1);
    } catch (cause) {
      if (!taskPageActive.current || generation !== currentSessionGeneration()) return;
      if (superseded()) {
        noteSuperseded();
        return;
      }
      const message = taskFailureMessage(cause, "Task could not be created.");
      const ambiguous = !!retry || !(cause instanceof ApiError) || cause.status >= 500 || cause.status === 408
        || cause.code === "invalid_response" || cause.code === "session_changed";
      if (ambiguous) {
        setUncertainCreate(attempt);
        setCreateError(`Creation outcome for project ${attempt.projectId} is unknown. Check the server recovery record or retry the original request. ${message}`);
      } else {
        setUncertainCreate(null);
        setCreateError(`Task creation for project ${attempt.projectId} failed: ${message}`);
      }
    } finally {
      if (taskPageActive.current && generation === currentSessionGeneration()) {
        recovery.refresh();
        setBusy(false);
      }
    }
  };
  const acknowledgeCreation = async () => {
    const pending = recovery.state?.pending;
    if (!pending || !recovery.state || recovery.error || !auth.csrfToken || !auth.sessionBinding || busy) return;
    const generation = currentSessionGeneration();
    const recoveryGeneration = recovery.state.generation;
    const binding = auth.sessionBinding;
    const csrfToken = auth.csrfToken;
    setBusy(true);
    setCreateError(null);
    try {
      await withTaskDeadline((signal) => apiRequest("/api/v1/production-task-creation/acknowledge", {
        method: "POST", signal, headers: { "X-SynAI-Session-Binding": binding },
        body: JSON.stringify({ task_id: pending.task_id, generation: recoveryGeneration }),
      }, csrfToken));
      if (!taskPageActive.current || generation !== currentSessionGeneration()) return;
      setUncertainCreate(null);
      createKey.current = null;
      setCreateNotice(`Task ${pending.task_id.slice(0, 12)} was acknowledged. It remains in its project records.`);
    } catch (cause) {
      if (!taskPageActive.current || generation !== currentSessionGeneration()) return;
      const message = taskFailureMessage(cause, "Task creation acknowledgment could not be confirmed.");
      const ambiguous = !(cause instanceof ApiError) || cause.status >= 500 || cause.status === 408 || cause.code === "invalid_response";
      setCreateError(ambiguous ? `Acknowledgment outcome is unknown. Check the server recovery record. ${message}` : message);
    } finally {
      if (taskPageActive.current && generation === currentSessionGeneration()) {
        recovery.refresh({ binding, taskId: pending.task_id, generation: recoveryGeneration });
        setBusy(false);
      }
    }
  };
  return <section className="page-stack"><PageHeading eyebrow="Supervised workflow" title="Agent Tasks">Agent Tasks are separate from Chat. This workbench does not modify the original project.</PageHeading>
    <ResourceMessage loading={capability.loading} error={capability.error} />
    {capability.data && !enabled && <StatusMessage tone="warning" title="Execution unavailable">Production Broker qualification and deployment authorization are outstanding. Task creation, planning, approval and execution are not available. Your goal below is an unsent local draft.</StatusMessage>}
    <ResourceMessage loading={projects.loading} error={projects.error} />
    <Card>
      <CardTitle>Task draft</CardTitle>
      <div className="task-draft">
        <label htmlFor="task-project">Project</label>
        <select id="task-project" value={selectedProject} onChange={(event) => { projectEpoch.current += 1; setSelectedProject(event.target.value); setSelectedSnapshot(""); setSelectedTask(""); }}>
          <option value="">Select a project</option>
          {projects.data?.projects.map((project) => <option value={project.id} key={project.id}>{project.name}</option>)}
        </select>
        <label htmlFor="task-snapshot">Immutable snapshot</label>
        <select id="task-snapshot" value={selectedSnapshot} onChange={(event) => setSelectedSnapshot(event.target.value)} disabled={!selectedProject || snapshots.loading || !!snapshots.error}>
          <option value="">Select an available snapshot</option>
          {snapshots.data?.snapshots.filter((snapshot) => snapshot.state === "available").map((snapshot) => <option key={snapshot.snapshot_id} value={snapshot.snapshot_id}>{snapshot.snapshot_id.slice(0, 12)} · {dateLabel(snapshot.created_at)}</option>)}
        </select>
        <ResourceMessage loading={snapshots.loading} error={snapshots.error} />
        <label htmlFor="task-goal">Goal</label>
        <textarea id="task-goal" value={goal} onChange={(event) => setGoal(event.target.value)} maxLength={16384} rows={4} />
        <label htmlFor="task-target">Execution target</label>
        <select id="task-target" value={targetId} onChange={(event) => setTargetId(event.target.value)} disabled={!enabled}>
          <option value="">Select a qualified target</option>
          {capability.data?.targets?.map((item) => <option key={item.target_id} value={item.target_id}>{item.target_id.slice(0, 12)} · {item.image_profile_id} · {item.resource_profile}</option>)}
        </select>
        <p className="small-note">{target ? `Image ${target.image_digest} · profile ${target.image_profile_id} · resources ${target.resource_profile}. Model routes are selected during planning.` : "Model route and execution profile are determined by the server. The draft is not submitted until task creation."}</p>
        <Button type="button" onClick={() => void create()} disabled={!enabled || !auth.csrfToken || !auth.sessionBinding || !selectedProject || !selectedSnapshot || !target || !goal.trim() || busy || !!uncertainCreate || !recovery.state || !!recovery.state.pending || !!recovery.error || creationExhausted}>
          {busy ? "Creating…" : enabled ? "Create supervised task" : "Create task — execution unavailable"}
        </Button>
        {uncertainCreate && !recovery.state?.pending && <Button type="button" variant="secondary" onClick={() => void create(uncertainCreate)}
          disabled={!enabled || !auth.csrfToken || !auth.sessionBinding || busy || !recovery.state || !!recovery.error || recovery.state.generation !== uncertainCreate.generation}>
          Retry original creation
        </Button>}
        {!recovery.state && !recovery.error && <p className="small-note" role="status">Checking server task creation recovery…</p>}
        {recovery.error && <ErrorNotice message={`Task creation is disabled: ${recovery.error}`} />}
        {creationExhausted && <p className="small-note" role="status">Task creation capacity is exhausted. Existing recovery records can still be acknowledged, but new tasks cannot be created.</p>}
        {pendingCreation && <div className="task-recovery">
          <p role="status">A created or migrated task is awaiting acknowledgment. Review its server record before creating another task.</p>
          <pre className="task-json">{JSON.stringify({
            task: pendingCreation.task_id, project: pendingCreation.project_id,
            snapshot: pendingCreation.snapshot_id, target: pendingCreation.target_id,
            goal: pendingCreation.goal,
          }, null, 2)}</pre>
          <Button type="button" variant="secondary" disabled={busy || !!recovery.error}
            onClick={() => { projectEpoch.current += 1; setSelectedProject(pendingCreation.project_id); setSelectedSnapshot(""); setSelectedTask(pendingCreation.task_id); }}>
            Inspect created task
          </Button>
          <Button type="button" variant="secondary" disabled={busy || !!recovery.error || !auth.csrfToken}
            onClick={() => void acknowledgeCreation()}>Acknowledge creation</Button>
        </div>}
        {uncertainCreate && !recovery.state?.pending && !createError && <p className="small-note" role="status">A task creation for project {uncertainCreate.projectId} may be unresolved. Check recovery or retry the original request.</p>}
        {createError && <ErrorNotice message={createError} />}
        {createNotice && <p className="small-note" role="status">{createNotice}</p>}
      </div>
    </Card>
    {selectedProject && <ProductionTaskWorkspace key={selectedProject} projectId={selectedProject} taskId={selectedTask}
      enabled={enabled} revision={listRevision} onSelect={setSelectedTask} onChange={() => setListRevision((value) => value + 1)} />}
    {!projects.loading && !projects.error && !projects.data?.projects.length && <EmptyState title="No logical projects" detail="Register a project and capture an explicitly consented snapshot before preparing a task." />}
  </section>;
}

function validCreatedTask(value: unknown, attempt: TaskCreationAttempt): value is ProductionTaskSummaryResponse {
  if (!value || typeof value !== "object") return false;
  const task = value as Partial<ProductionTaskSummaryResponse>;
  return typeof task.task_id === "string" && /^[a-f0-9]{32}$/.test(task.task_id)
    && task.project_id === attempt.projectId && task.snapshot_id === attempt.snapshotId
    && typeof task.state === "string" && Number.isSafeInteger(task.state_version) && (task.state_version ?? 0) >= 1
    && (task.failure_code === null || typeof task.failure_code === "string")
    && Number.isSafeInteger(task.created_at) && Number.isSafeInteger(task.updated_at);
}

function taskRequestKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
}

type TaskVersion = { task_id: string; state_version: number; snapshot_id?: string; created_at?: number };
type TaskVersions = {
  versions: ReadonlyMap<string, number>;
  observe: (updates: TaskVersion[]) => boolean;
  current: (taskId: string) => number;
  invalidate: () => void;
};

function ProductionTaskWorkspace({ projectId, taskId, enabled, revision, onSelect, onChange }: {
  projectId: string; taskId: string; enabled: boolean; revision: number; onSelect: (id: string) => void; onChange: () => void;
}) {
  const [versions, setVersions] = useState<ReadonlyMap<string, number>>(() => new Map());
  const [invalidated, setInvalidated] = useState(false);
  const latest = useRef<ReadonlyMap<string, number>>(versions);
  const invalid = useRef(false);
  const bindings = useRef(new Map<string, { snapshot_id?: string; created_at?: number }>());
  const observe = useCallback((updates: TaskVersion[]) => {
    if (invalid.current) return false;
    if (updates.some((item) => {
      const previous = bindings.current.get(item.task_id);
      return !Number.isSafeInteger(item.state_version) || item.state_version < 1
        || (item.snapshot_id !== undefined && previous?.snapshot_id !== undefined && item.snapshot_id !== previous.snapshot_id)
        || (item.created_at !== undefined && previous?.created_at !== undefined && item.created_at !== previous.created_at);
    })) return false;
    updates.forEach((item) => {
      if (item.state_version < (latest.current.get(item.task_id) ?? 0)) return;
      const previous = bindings.current.get(item.task_id);
      bindings.current.set(item.task_id, {
        snapshot_id: item.snapshot_id ?? previous?.snapshot_id,
        created_at: item.created_at ?? previous?.created_at,
      });
    });
    const stale = updates.some((item) => item.state_version < (latest.current.get(item.task_id) ?? 0));
    const changed = updates.some((item) => item.state_version > (latest.current.get(item.task_id) ?? 0));
    if (changed) {
      const next = new Map(latest.current);
      updates.forEach((item) => next.set(item.task_id, Math.max(item.state_version, next.get(item.task_id) ?? 0)));
      latest.current = next;
      setVersions(next);
    }
    return !stale;
  }, []);
  const current = useCallback((id: string) => invalid.current ? Infinity : latest.current.get(id) ?? 0, []);
  const invalidate = useCallback(() => {
    if (invalid.current) return;
    invalid.current = true;
    setInvalidated(true);
    notifySessionExpired();
  }, []);
  const tracker = { versions, observe, current, invalidate };
  if (invalidated) return null;
  return <>
    <ProductionTaskProject projectId={projectId} revision={revision} onSelect={onSelect} tracker={tracker} />
    {taskId && <TaskInspection key={taskId} projectId={projectId} taskId={taskId} enabled={enabled} onChange={onChange} tracker={tracker} />}
  </>;
}

function ProductionTaskProject({ projectId, revision, onSelect, tracker }: {
  projectId: string; revision: number; onSelect: (id: string) => void; tracker: TaskVersions;
}) {
  const { sessionBinding } = useAuth();
  const [tasks, setTasks] = useState<ProductionTaskListResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const lastTasks = useRef<ProductionTaskListResponse | null>(null);
  const { observe, versions, invalidate } = tracker;
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let requestTimer: number | undefined;
    let controller: AbortController | undefined;
    const poll = async () => {
      const previous = lastTasks.current;
      controller = new AbortController();
      const current = controller;
      try {
        const timeout = new Promise<never>((_, reject) => {
          requestTimer = window.setTimeout(() => {
            reject(new Error("Task status request timed out."));
            current.abort();
          }, 8000);
        });
        const result = await Promise.race([
          apiRequest<ProductionTaskListResponse>(`/api/v1/logical-projects/${projectId}/production-tasks`, {
            signal: current.signal, headers: { "X-SynAI-Session-Binding": sessionBinding ?? "" },
          }),
          timeout,
        ]);
        if (!active) return;
        if (result.tasks.length > 256) throw new Error("Task response exceeds the list limit.");
        if (result.tasks.some((task) => task.project_id !== projectId)) throw new Error("Task response belongs to another project.");
        if (new Set(result.tasks.map((task) => task.task_id)).size !== result.tasks.length) throw new Error("Task response contains duplicate identities.");
        const fresh = observe(result.tasks);
        if (previous?.tasks.some((old) => !result.tasks.some((task) => task.task_id === old.task_id))) {
          current.abort();
          invalidate();
          return;
        }
        if (previous && previous.tasks.some((old) => {
          const current = result.tasks.find((task) => task.task_id === old.task_id);
          return current && current.state_version < old.state_version;
        })) throw new Error("A stale task update was rejected.");
        if (!fresh) throw new Error("A stale task update was rejected.");
        lastTasks.current = result;
        setTasks(result);
        setError(null);
      } catch (cause) {
        if (active) setError(cause instanceof Error ? cause.message : "Task status could not be loaded.");
      } finally {
        window.clearTimeout(requestTimer);
        if (active) timer = window.setTimeout(() => void poll(), 10_000);
      }
    };
    void poll();
    return () => { active = false; controller?.abort(); window.clearTimeout(requestTimer); window.clearTimeout(timer); };
  }, [projectId, revision, observe, invalidate, sessionBinding]);
  const stale = tasks?.tasks.some((task) => task.state_version < (versions.get(task.task_id) ?? 0)) ?? false;
  return <section className="subsection"><h2>Production task records</h2>
    <p className="small-note">Only tasks created by this browser session are shown. Operator reconciliation uses the same authenticated session.</p>
    <ResourceMessage loading={!tasks && !error} error={error} stale={!!tasks} />
    {stale && <p className="resource-error" role="status">Task list is older than the latest observed version; refreshing.</p>}
    {tasks?.tasks.length ? <ul className="compact-list">{tasks.tasks.map((task) => <li key={task.task_id}>
      <span className="list-main"><button type="button" onClick={() => onSelect(task.task_id)}>{task.task_id.slice(0, 12)} · Inspect task</button><span>Snapshot {task.snapshot_id.slice(0, 12)} · version {task.state_version}{task.failure_code ? ` · ${task.failure_code}` : ""}</span>
        {task.state === "uncertain" && task.state_version >= (versions.get(task.task_id) ?? 0) && <span>Select this task to inspect operator reconciliation.</span>}
      </span><span className={`status-pill ${statusClass(task.state_version < (versions.get(task.task_id) ?? 0) ? "pending" : task.state)}`}>{task.state_version < (versions.get(task.task_id) ?? 0) ? "Updating — task status is stale" : task.state === "uncertain" ? "Uncertain — operator intervention required" : task.state}</span>
    </li>)}</ul> : tasks && !error ? <p className="small-note">No production task records for this session.</p> : null}
  </section>;
}

function taskStateLabel(state: string, failure: string | null) {
  if (state === "uncertain") return "Uncertain — operator intervention required";
  if (state === "awaiting_approval") return "Waiting for approval";
  if (state === "executing" || state === "admitted") return "Running";
  if (state === "repairing") return "Repairing";
  if (state === "timed_out") return "Timed out";
  if (state === "failed" && (failure === "verification_not_passed" || failure === "repair_attempts_exhausted")) return "Verification failed";
  return state.replaceAll("_", " ");
}

function TaskReconciliationInspection({ projectId, taskId }: { projectId: string; taskId: string }) {
  const { sessionBinding } = useAuth();
  const [result, setResult] = useState<object | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => { active.current = false; };
  }, []);
  const inspect = async () => {
    if (!sessionBinding || loading) return;
    const generation = currentSessionGeneration();
    setLoading(true);
    setError(null);
    try {
      const value = await apiRequest<unknown>(
        `/api/v1/operator/production-tasks/${taskId}/reconciliation?project_id=${projectId}`,
        { headers: { "X-SynAI-Session-Binding": sessionBinding } },
      );
      if (!active.current || generation !== currentSessionGeneration()) return;
      if (!value || typeof value !== "object" || !("task_id" in value) || value.task_id !== taskId) {
        throw new Error("Reconciliation response has the wrong task identity.");
      }
      setResult(value);
    } catch (cause) {
      if (active.current && generation === currentSessionGeneration()) {
        setError(cause instanceof Error ? cause.message : "Reconciliation inspection is unavailable.");
      }
    } finally {
      if (active.current && generation === currentSessionGeneration()) setLoading(false);
    }
  };
  return <div className="task-reconciliation">
    <Button type="button" variant="secondary" disabled={!sessionBinding || loading} onClick={() => void inspect()}>
      Inspect operator reconciliation
    </Button>
    {loading && <p role="status">Loading reconciliation evidence…</p>}
    {error && <ErrorNotice message={error} />}
    {result && <pre className="task-json">{JSON.stringify(result, null, 2)}</pre>}
  </div>;
}

function TaskInspection({ projectId, taskId, enabled, onChange, tracker }: {
  projectId: string; taskId: string; enabled: boolean; onChange: () => void; tracker: TaskVersions;
}) {
  const auth = useAuth();
  const { observe, current, versions, invalidate } = tracker;
  const [detail, setDetail] = useState<ProductionTaskDetailResponse | null>(null);
  const [eventPage, setEventPage] = useState<{ cursor: number; history: ProductionTaskEventsResponse } | null>(null);
  const [eventCursor, setEventCursor] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [uncertainAction, setUncertainAction] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const latest = useRef<ProductionTaskDetailResponse | null>(null);
  const keys = useRef<Record<string, string>>({});
  const mounted = useRef(true);
  const path = `/api/v1/logical-projects/${projectId}/production-tasks/${taskId}`;
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    let active = true;
    let timer: number | undefined;
    let requestTimer: number | undefined;
    let controller: AbortController | undefined;
    const poll = async () => {
      controller = new AbortController();
      const current = controller;
      try {
        const timeout = new Promise<never>((_, reject) => {
          requestTimer = window.setTimeout(() => { reject(new Error("Task detail request timed out.")); current.abort(); }, 8000);
        });
        const [next, history] = await Promise.race([
          Promise.all([
            apiRequest<ProductionTaskDetailResponse>(path, {
              signal: current.signal, headers: { "X-SynAI-Session-Binding": auth.sessionBinding ?? "" },
            }).then((result) => {
              if (!active || current.signal.aborted) return result;
              if (result.task_id !== taskId || result.project_id !== projectId) throw new Error("Task response has the wrong identity.");
              if (typeof result.preparation_requested !== "boolean" || typeof result.execution_reserved !== "boolean"
                || typeof result.execution_requested !== "boolean" || typeof result.execution_reservation_invalid !== "boolean") {
                throw new Error("Task command status is unavailable; actions are disabled.");
              }
              observe([result]);
              return result;
            }),
            apiRequest<ProductionTaskEventsResponse>(`${path}/events?after_version=${eventCursor}&limit=200`, {
              signal: current.signal, headers: { "X-SynAI-Session-Binding": auth.sessionBinding ?? "" },
            }).then((result) => {
              if (!active || current.signal.aborted) return result;
              if (result.task_id !== taskId || result.project_id !== projectId) throw new Error("Task response has the wrong identity.");
              const last = result.events.at(-1)?.state_version ?? eventCursor;
              if (!Number.isSafeInteger(result.state_version) || result.state_version < 1 || result.events.length > 200
                || result.events.some((event, index) => event.state_version !== eventCursor + index + 1)
                || last > result.state_version
                || (result.has_more ? result.events.length !== 200 || last >= result.state_version : last !== result.state_version)) {
                throw new Error("A stale or inconsistent task update was rejected.");
              }
              observe([result]);
              return result;
            }),
          ]),
          timeout,
        ]);
        if (!active) return;
        if (next.task_id !== taskId || next.project_id !== projectId || history.task_id !== taskId || history.project_id !== projectId) throw new Error("Task response has the wrong identity.");
        const lastVersion = history.events.at(-1)?.state_version ?? eventCursor;
        if ((latest.current && next.state_version < latest.current.state_version) || next.state_version < tracker.current(taskId) || history.state_version !== next.state_version
          || history.events.length > 200 || history.events.some((event, index) => event.state_version !== eventCursor + index + 1)
          || lastVersion > history.state_version || (history.has_more ? history.events.length !== 200 || lastVersion >= history.state_version : lastVersion !== history.state_version)) {
          throw new Error("A stale or inconsistent task update was rejected.");
        }
        if (!observe([next])) throw new Error("A stale or inconsistent task update was rejected.");
        latest.current = next;
        setDetail(next);
        setEventPage({ cursor: eventCursor, history });
        setError(null);
      } catch (cause) {
        current.abort();
        if (active && cause instanceof ApiError && cause.status === 404) invalidate();
        else if (active) setError(cause instanceof Error ? cause.message : "Task detail could not be loaded.");
      } finally {
        window.clearTimeout(requestTimer);
        if (active) timer = window.setTimeout(() => void poll(), 10_000);
      }
    };
    void poll();
    return () => { active = false; controller?.abort(); window.clearTimeout(requestTimer); window.clearTimeout(timer); };
  }, [path, projectId, taskId, revision, eventCursor, observe, current, invalidate, auth.sessionBinding]);

  const action = async (command: "prepare" | "execute" | "cancel" | "approve" | "deny") => {
    if (!detail || detail.state_version < current(taskId) || eventPage?.cursor !== eventCursor || detail.cancellation_requested || detail.failure_code === "worker_cleanup_unresolved" || error || !enabled || !auth.csrfToken || busy || (uncertainAction && command !== "cancel")) return;
    if ((command === "prepare" && detail.preparation_requested)
      || (command === "execute" && (detail.execution_reserved || detail.execution_requested))) return;
    const approval = detail.approval;
    if ((command === "approve" || command === "deny") && (!approval || approval.decision !== "pending" || detail.state !== "awaiting_approval" || !detail.plan || approval.expires_at * 1000 <= Date.now())) return;
    if (command === "approve" && (!detail.image_profile_id || approval?.image_profile_id !== detail.image_profile_id)) return;
    if (command === "execute" && (!approval || approval.decision !== "approved" || !detail.plan
      || approval.expires_at * 1000 <= Date.now() || !detail.image_profile_id
      || approval.image_profile_id !== detail.image_profile_id)) return;
    if (!window.confirm(command === "approve"
      ? `Approve the displayed plan ${approval?.plan_digest} for snapshot ${detail.snapshot_id} and target ${detail.target_id}?`
      : command === "execute" ? `Execute approved plan ${approval?.plan_digest} for snapshot ${detail.snapshot_id} and target ${detail.target_id}?`
      : `${command === "deny" ? "Deny the displayed plan" : `${command[0].toUpperCase()}${command.slice(1)} this task`}?`)) return;
    if (detail.state_version < current(taskId)
      || ((command === "approve" || command === "deny" || command === "execute") && approval && approval.expires_at * 1000 <= Date.now())) {
      setActionError("Task status or approval changed while confirming. Refresh before trying again.");
      return;
    }
    const keyName = command === "approve" || command === "deny" ? `${command}:${approval?.approval_id}` : command;
    keys.current[keyName] ??= taskRequestKey();
    const body = command === "approve" || command === "deny"
      ? { approval_id: approval?.approval_id, expected_plan_digest: approval?.plan_digest, approve: command === "approve", idempotency_key: keys.current[keyName] }
      : { idempotency_key: keys.current[keyName] };
    setBusy(true);
    setActionError(null);
    const generation = currentSessionGeneration();
    let reserving = command === "execute";
    try {
      if (command === "execute") {
        const reservationBody: ProductionTaskExecutionReservationRequest = {
          idempotency_key: keys.current[keyName], expected_state_version: detail.state_version,
        };
        const reservation = await withTaskDeadline((signal) => apiRequest<ProductionTaskCommandResponse>(
          `${path}/execute/reserve`, {
            method: "POST", signal, headers: { "X-SynAI-Session-Binding": auth.sessionBinding ?? "" },
            body: JSON.stringify(reservationBody),
          }, auth.csrfToken ?? undefined,
        ));
        if (!mounted.current || generation !== currentSessionGeneration()) return;
        if (reservation.task_id !== taskId || !Number.isSafeInteger(reservation.state_version)
          || reservation.state_version < 1 || typeof reservation.new_request !== "boolean") {
          throw new Error("Execution reservation response is invalid.");
        }
        if (!observe([reservation]) || !reservation.new_request || reservation.state !== "approved") {
          setUncertainAction(command);
          setActionError("Execution is already reserved or the task changed. Refresh status; do not retry an uncertain execution.");
          setRevision((value) => value + 1);
          return;
        }
        reserving = false;
      }
      const endpoint = command === "approve" || command === "deny" ? "decision" : command;
      const response = await withTaskDeadline((signal) => apiRequest<ProductionTaskCommandResponse | ProductionTaskDecisionResponse>(
        `${path}/${endpoint}`, { method: "POST", signal, headers: { "X-SynAI-Session-Binding": auth.sessionBinding ?? "" }, body: JSON.stringify(body) }, auth.csrfToken ?? undefined,
      ));
      if (!mounted.current || generation !== currentSessionGeneration()) return;
      if (response.task_id !== taskId) throw new Error("Task response has the wrong identity.");
      if (!Number.isSafeInteger(response.state_version) || response.state_version < 1) throw new Error("Task response has an invalid version.");
      observe([response]);
      setUncertainAction(null);
      setRevision((value) => value + 1);
      onChange();
    } catch (cause) {
      if (!mounted.current || generation !== currentSessionGeneration()) return;
      const message = taskFailureMessage(cause, "Task action could not be completed.");
      const ambiguous = !(cause instanceof ApiError) || cause.status >= 500 || cause.status === 408 || cause.code === "invalid_response";
      if (reserving && !ambiguous) {
        setUncertainAction(command);
        setActionError(`Execution could not be safely reserved. Refresh status before cancelling or starting another task. ${message}`);
        setRevision((value) => value + 1);
      } else if (ambiguous) {
        setUncertainAction(command);
        setActionError(`Task ${command} outcome is unknown. Refresh task status; do not retry an uncertain execution. ${message}`);
        setRevision((value) => value + 1);
      } else {
        setActionError(message);
      }
    } finally {
      if (mounted.current && generation === currentSessionGeneration()) setBusy(false);
    }
  };
  const decisionReady = !!detail?.approval && detail.approval.decision === "pending"
    && detail.approval.expires_at * 1000 > Date.now() && detail.state === "awaiting_approval" && !!detail.plan;
  const approvalReady = decisionReady && !!detail?.image_profile_id && detail.approval?.image_profile_id === detail.image_profile_id;
  const executionReady = !!detail?.approval && detail.approval.decision === "approved" && !!detail.plan
    && detail.approval.expires_at * 1000 > Date.now() && !!detail.image_profile_id
    && detail.approval.image_profile_id === detail.image_profile_id;
  const cancellable = !!detail && ["created", "snapshot_bound", "context_ready", "planned", "awaiting_approval", "approved", "admitted", "executing", "verifying", "repairing", "reviewing", "collecting"].includes(detail.state);
  const events = eventPage?.cursor === eventCursor ? eventPage.history : null;
  const stale = !!detail && detail.state_version < (versions.get(taskId) ?? 0);
  const unavailable = !detail || !events || stale || detail.cancellation_requested || detail.failure_code === "worker_cleanup_unresolved"
    || !!error || !enabled || !auth.csrfToken || busy;
  const pendingCancellation = !!detail?.cancellation_requested && !["cancelled", "failed", "timed_out", "completed"].includes(detail.state);
  const pendingPreparation = detail?.state === "created" && detail.preparation_requested;
  const pendingExecution = detail?.state === "approved" && (detail.execution_reserved || detail.execution_requested);
  const legacyExecution = !!detail && pendingExecution && detail.execution_requested && !detail.execution_reserved;
  const blockedExecution = !!detail && pendingExecution && detail.execution_reservation_invalid && !legacyExecution;
  const executionTitle = legacyExecution ? "Legacy execution blocked" : blockedExecution ? "Execution request blocked"
    : detail?.execution_requested ? "Execution requested" : "Execution reserved — status unknown";
  const executionMessage = legacyExecution
    ? "This request predates execution reservations and cannot be safely resumed. Cancel the task; do not retry."
    : blockedExecution ? "The recorded request no longer matches the current approval, or its history cannot be verified. Cancel this task and create a new one; do not retry."
    : detail?.execution_requested ? "Execution was already requested. Do not retry; if it does not progress, cancel and create a new task."
      : "An execution request may still be in flight. Do not retry; cancel if execution should not proceed.";
  const statusTitle = stale ? "Task status updating" : detail?.state === "uncertain" ? taskStateLabel(detail.state, detail.failure_code)
    : detail?.failure_code === "worker_cleanup_unresolved" ? "Snapshot worker cleanup unconfirmed"
      : pendingCancellation ? "Cancellation requested — cleanup unconfirmed"
        : pendingPreparation ? "Preparation requested"
          : pendingExecution ? executionTitle
        : detail ? taskStateLabel(detail.state, detail.failure_code) : "";
  return <section className="subsection"><h2>Task supervision</h2>
    <ResourceMessage loading={!detail && !error} error={error} stale={!!detail} />
    {stale && <p className="resource-error" role="status">Task detail is older than the latest observed version; refreshing.</p>}
    {detail && <>
      <StatusMessage tone={!stale && (detail.state === "uncertain" || detail.failure_code === "worker_cleanup_unresolved") ? "error" : "neutral"} title={statusTitle}>
        {stale ? "Waiting for current task details; actions are disabled." : detail.state === "uncertain" ? "The execution slot remains held. Operator reconciliation and any required worker-custody proof must resolve ownership before release. Do not retry the task." : detail.failure_code === "worker_cleanup_unresolved" ? "Worker ownership is unresolved. Do not retry without independent cleanup proof." : pendingCancellation ? "Cancellation is recorded; worker and execution cleanup have not been confirmed." : pendingPreparation ? "Preparation was already requested. Await server progress; do not retry." : pendingExecution ? executionMessage : detail.failure_code ?? `Task ${detail.task_id} · version ${detail.state_version}`}
      </StatusMessage>
      <div className="task-actions">
        <Button type="button" variant="secondary" disabled={unavailable || !!uncertainAction || detail.preparation_requested || detail.state !== "created"} onClick={() => void action("prepare")}>Prepare plan</Button>
        <Button type="button" disabled={unavailable || !!uncertainAction || !approvalReady} onClick={() => void action("approve")}>Approve plan</Button>
        <Button type="button" variant="secondary" disabled={unavailable || !!uncertainAction || !decisionReady} onClick={() => void action("deny")}>Deny plan</Button>
        <Button type="button" variant="secondary" disabled={unavailable || !!uncertainAction || !executionReady || detail.execution_reserved || detail.execution_requested || detail.state !== "approved"} onClick={() => void action("execute")}>Execute approved task</Button>
        <Button type="button" variant="secondary" disabled={unavailable || !cancellable} onClick={() => void action("cancel")}>Cancel task</Button>
      </div>
      <p className="small-note">Actions require a qualified server, an authenticated session and the corresponding task state. Approval expires; any authority change requires a new approval.</p>
      {actionError && <ErrorNotice message={actionError} />}
      <h3>Authority and model route</h3>
      <pre className="task-json">{JSON.stringify({
        project: detail.project_id, snapshot: detail.snapshot_id, manifest_digest: detail.manifest_digest,
        device: detail.device_id, binding: detail.binding_id, target: detail.target_id, image_digest: detail.image_digest,
        image_profile: detail.image_profile_id, resource_profile: detail.resource_profile,
        route_models: detail.route_models, plan_digest: detail.approval?.plan_digest ?? null,
        authority_digest: detail.approval?.authority_digest ?? null, approval_expires_at: detail.approval?.expires_at ?? null,
      }, null, 2)}</pre>
      <h3>Validated plan</h3>
      {detail.plan ? <pre className="task-json">{JSON.stringify(detail.plan, null, 2)}</pre> : <p className="small-note">No validated plan has been prepared.</p>}
      <h3>Approval scope and verification checks</h3>
      {detail.approval ? <pre className="task-json">{JSON.stringify(detail.approval.scope, null, 2)}</pre> : <p className="small-note">No approval scope is available.</p>}
      <h3>Progress, verification, repair and review</h3>
      <pre className="task-json">{JSON.stringify(detail.progress, null, 2)}</pre>
      <h3>Durable events</h3>
      {!events && <p className="small-note">{error ? "Event page unavailable." : "Loading event page…"}</p>}
      {events && <ul className="compact-list">{events.events.map((event) => <li key={event.state_version}>v{event.state_version} · {event.to_state}{event.repair_attempt ? ` · repair ${event.repair_attempt}` : ""}</li>)}</ul>}
      <div className="task-actions">
        <Button type="button" variant="secondary" disabled={eventCursor === 0} onClick={() => { setEventPage(null); setEventCursor(Math.max(0, eventCursor - 200)); }}>Previous events</Button>
        <Button type="button" variant="secondary" disabled={!events?.has_more || !!error} onClick={() => { setEventPage(null); setEventCursor(events?.events.at(-1)?.state_version ?? eventCursor); }}>Next events</Button>
      </div>
      <h3>Final result and bounded diff</h3>
      {!stale && detail.state === "completed" && detail.result
        ? <>{detail.result.diff_incomplete !== false && <StatusMessage tone="warning" title="Diff completeness unknown">The diff may not show all changes; a postimage preview is not an applicable patch.</StatusMessage>}{detail.result.diff_truncated === true && <StatusMessage tone="warning" title="Diff truncated">Only bounded output is shown.</StatusMessage>}<pre className="task-json">{JSON.stringify({ ...detail.result, diff: undefined }, null, 2)}</pre><pre className="task-json">{typeof detail.result.diff === "string" ? detail.result.diff : "Diff unavailable."}</pre></>
        : <p className="small-note">{stale ? "Result is updating." : "No completed result is available."}</p>}
      {!stale && detail.state === "uncertain" && <TaskReconciliationInspection projectId={projectId} taskId={taskId} />}
    </>}
  </section>;
}

export function DevicesPage() {
  const devices = useResource<DeviceListResponse>("/api/v1/devices");
  const projects = useResource<LogicalProjectListResponse>("/api/v1/logical-projects");
  const auth = useAuth();
  const [challenge, setChallenge] = useState<PairingChallengeResponse | null>(null);
  const [pairingError, setPairingError] = useState<string | null>(null);
  const [pairingBusy, setPairingBusy] = useState(false);
  useEffect(() => {
    const timer = window.setInterval(devices.reload, 10_000);
    return () => window.clearInterval(timer);
  }, [devices.reload]);
  const createPairing = async () => {
    if (!auth.csrfToken) return;
    setPairingBusy(true);
    setPairingError(null);
    setChallenge(null);
    try {
      const result = await apiRequest<PairingChallengeResponse>(
        "/api/v1/devices/pairing-challenges",
        { method: "POST" },
        auth.csrfToken,
      );
      setChallenge(result);
    } catch (cause) {
      setPairingError(cause instanceof Error ? cause.message : "Pairing challenge could not be created.");
    } finally {
      setPairingBusy(false);
    }
  };
  return <section className="page-stack"><PageHeading eyebrow="Distributed identity" title="Devices">Paired-device presence reflects an authenticated live Client Agent connection; recent activity alone is not shown as connected.</PageHeading>
    <Card className="device-pairing">
      <CardTitle>Pair a Linux Client Agent</CardTitle>
      <p className="muted-copy">Create a five-minute, single-use challenge. The client generates and keeps its private key locally; this browser never receives the private key or device credential.</p>
      <Button disabled={pairingBusy || !auth.csrfToken} onClick={() => void createPairing()}>{pairingBusy ? "Creating…" : "Create pairing challenge"}</Button>
      {pairingError && <ErrorNotice message={pairingError} />}
      {challenge && <div role="status" className="pairing-challenge">
        <p>On the Linux computer run <code>synai-client pair</code>, then enter the challenge ID and secret shown here. After enrollment, authorize the pending device below.</p>
        <p><strong>Challenge ID</strong> <code>{challenge.challenge_id}</code></p>
        <p><strong>One-time secret</strong> <code>{challenge.challenge_secret}</code></p>
        <p>Expires {dateLabel(challenge.expires_at)} · protocol {challenge.protocol_versions.join(", ")}</p>
        <p className="small-note">Treat this as a temporary pairing secret. Do not share it outside the intended client.</p>
      </div>}
    </Card>
    <ResourceMessage loading={devices.loading} error={devices.error} stale={devices.stale} />
    {devices.data?.devices.length ? <div className="device-list">{devices.data.devices.map((device) => <DeviceCard key={device.id} device={device} projects={projects.data?.projects ?? []} onChanged={devices.reload} />)}</div>
      : !devices.loading && !devices.error ? <EmptyState title="No registered devices" detail="Pair a Client Agent to enable locally consented snapshots. No device is online." /> : null}
    <ResourceMessage loading={projects.loading} error={projects.error} />
  </section>;
}

function DeviceCard({ device, projects, onChanged }: { device: DeviceMetadataResponse; projects: LogicalProjectResponse[]; onChanged: () => void }) {
  const auth = useAuth();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const changeState = async (action: "authorize" | "revoke") => {
    const prompt = action === "authorize"
      ? `Authorize device ${deviceName(device)}? This enables signed metadata requests but does not install a Client Agent.`
      : `Revoke device ${deviceName(device)} and its active workspace bindings?`;
    if (!window.confirm(prompt) || !auth.csrfToken) return;
    setBusy(true);
    setError(null);
    try {
      await apiRequest(
        `/api/v1/devices/${device.id}${action === "authorize" ? "/authorize" : ""}`,
        { method: action === "authorize" ? "POST" : "DELETE" },
        auth.csrfToken,
      );
      onChanged();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Device state could not be updated.");
    } finally {
      setBusy(false);
    }
  };
  const capabilities = Object.entries(device.capabilities)
    .map(([key, value]) => `${key}: ${typeof value === "string" ? value : JSON.stringify(value)}`)
    .join(" · ") || "No capabilities advertised";
  return <Card className="device-card">
    <div className="device-card-header"><span className="device-icon"><Smartphone size={19} /></span><div><CardTitle>{deviceName(device)}</CardTitle><p className="small-note">Identity {device.id} · key {device.key_fingerprint.slice(0, 16)}…</p></div><span className={`status-pill ${statusClass(device.state)}`}>{device.state}</span></div>
    <dl className="device-details">
      <dt>Authorization</dt><dd>{device.authorized_at ? `Authorized ${dateLabel(device.authorized_at)}` : device.state === "pending" ? "Awaiting operator authorization" : device.state}</dd>
      <dt>Last authenticated activity</dt><dd>{device.last_authenticated_activity_at ? `${dateLabel(device.last_authenticated_activity_at)}${device.recently_active ? " · recent" : ""}` : "No authenticated activity"}</dd>
      <dt>Live connection</dt><dd>{device.connection_state === "connected" ? "Connected now" : device.connection_state === "recently_active" ? "Disconnected · recently authenticated" : device.connection_state}</dd>
      <dt>Protocol</dt><dd>Version {device.protocol_version} · {String(device.capabilities.agent_version ?? "client version unavailable")} · credentials expire {dateLabel(device.credential_expires_at)}</dd>
      <dt>Capabilities</dt><dd>{capabilities}</dd>
      <dt>Workspace aliases</dt><dd><DeviceBindings deviceId={device.id} projects={projects} /></dd>
      <dt>Snapshot limits/history</dt><dd>Server-controlled limits apply; per-device quota and history are not exposed by this API.</dd>
    </dl>
    {error && <ErrorNotice message={error} />}
    <div className="device-actions">
      {device.state === "pending" && <Button disabled={busy} onClick={() => void changeState("authorize")}><ShieldCheck size={15} />Authorize device</Button>}
      {device.state === "authorized" && <Button variant="secondary" disabled={busy} onClick={() => void changeState("revoke")}><XCircle size={15} />Revoke</Button>}
      {busy && <span className="small-note">Updating device authorization…</span>}
    </div>
  </Card>;
}

function DeviceBindings({ deviceId, projects }: { deviceId: string; projects: LogicalProjectResponse[] }) {
  if (!projects.length) return <>No logical projects available</>;
  return <span className="binding-aliases">{projects.map((project) => (
    <ProjectBindingAlias key={project.id} project={project} deviceId={deviceId} />
  ))}</span>;
}

function ProjectBindingAlias({ project, deviceId }: { project: LogicalProjectResponse; deviceId: string }) {
  const bindings = useResource<WorkspaceBindingListResponse>(`/api/v1/logical-projects/${project.id}/bindings`);
  const matches = bindings.data?.bindings.filter((binding) => binding.device_id === deviceId) ?? [];
  if (bindings.loading) return null;
  if (bindings.error || !matches.length) return null;
  return <span>{matches.map((binding) => `${project.name} / ${binding.name} (${binding.status})`).join(" · ")}</span>;
}

export function SandboxesPage() {
  const broker = useResource<ExecutionTargetStatusResponse>("/api/v1/execution-targets");
  return <section className="page-stack"><PageHeading eyebrow="Execution boundary" title="Sandboxes">Sandbox execution remains unavailable until the isolated Broker passes security acceptance.</PageHeading>
    <ResourceMessage loading={broker.loading} error={broker.error} />
    {broker.data && <Card className="sandbox-status-card">
      <div className="service-summary"><span className={`status-dot ${broker.data.broker_available ? "status-dot-warn" : ""}`} /><div><strong>Sandbox Broker execution unavailable</strong><span>{broker.data.targets.length} execution target records · runtime acceptance is incomplete</span></div></div>
      <StatusMessage tone="neutral" title="Execution unavailable">Browser Chat has no tool dispatcher. Task execution remains disabled until the separate Broker passes isolation and security acceptance; Core has no container-runtime administration interface.</StatusMessage>
      <div className="future-panels">
        <InfoCard title="Resource status" value="Unavailable" detail="No Broker resource telemetry is configured." />
        <InfoCard title="Task runtime" value="Unavailable" detail="No task is executing in this phase." />
      </div>
    </Card>}
  </section>;
}

export function SettingsPage() {
  const models = useResource<ModelListResponse>("/api/v1/models");
  return <section className="page-stack"><PageHeading eyebrow="Application preferences" title="Settings">Server-side configuration is authoritative. This browser does not store credentials or confidential project content.</PageHeading>
    <Card><div className="settings-line"><SlidersHorizontal size={18} /><div><CardTitle>Model service</CardTitle><p className="muted-copy">{models.error ? "Ollama is currently unavailable." : models.data ? `${models.data.models.length} model(s) available.` : "Checking service…"}</p></div></div></Card>
    <Card><div className="settings-line"><ShieldCheck size={18} /><div><CardTitle>Execution policy</CardTitle><p className="muted-copy">Browser Chat is chat-only. No host tools, sandbox execution, filesystem access, or patch application are enabled.</p></div></div></Card>
    <Card><div className="settings-line"><Waypoints size={18} /><div><CardTitle>Theme</CardTitle><p className="muted-copy">Slate Dark is the fixed Phase 13D theme. No light-mode toggle is provided.</p></div></div></Card>
  </section>;
}

function SectionHeading({ icon, title, to }: { icon: ReactNode; title: string; to?: string }) {
  return <div className="section-heading"><h2>{icon}{title}</h2>{to && <Link to={to} className="text-link">View all <ArrowUpRight size={14} /></Link>}</div>;
}

function PageHeading({ eyebrow, title, children }: { eyebrow: string; title: string; children: ReactNode }) {
  return <header className="page-heading"><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p className="muted-copy">{children}</p></header>;
}

function ResourceMessage({ loading, error, stale }: { loading?: boolean; error?: string | null; stale?: boolean }) {
  if (loading) return <p className="resource-hint" role="status">Loading service data…</p>;
  if (error) return <p className="resource-error" role="alert">{stale ? "Showing saved data; refresh failed. " : ""}{error}</p>;
  return null;
}

function EmptyState({ title, detail, action }: { title: string; detail: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-icon"><FolderKanban size={18} /></div><h3>{title}</h3><p>{detail}</p>{action}</div>;
}

function StatusMessage({ tone, title, children }: { tone: "neutral" | "warning" | "error"; title: string; children: ReactNode }) {
  return <div className={`status-message tone-${tone}`} role={tone === "error" ? "alert" : "status"}><strong>{title}</strong><p>{children}</p></div>;
}

function ErrorNotice({ message }: { message: string }) {
  return <p className="error-message" role="alert">{message}</p>;
}

function ErrorPage({ title, message }: { title: string; message: string }) {
  return <section className="page-stack"><PageHeading eyebrow="Service response" title={title}>{message}</PageHeading><Button asChild variant="secondary"><Link to="/projects">Return to projects</Link></Button></section>;
}

function statusClass(state: string) {
  if (["complete", "completed", "authorized", "available", "idle"].includes(state)) return "status-good";
  if (["error", "failed", "revoked", "cancelled"].includes(state)) return "status-bad";
  if (["pending", "running", "queued", "claimed", "interrupted", "not_enabled", "uncertain"].includes(state)) return "status-warn";
  return "status-neutral";
}

function dateLabel(value: number | string | null) {
  if (value === null) return "Unavailable";
  const date = typeof value === "number" ? new Date(value * 1000) : new Date(value);
  return Number.isNaN(date.getTime()) ? "Unavailable" : date.toLocaleString();
}

function activityLabel(type: ProjectActivityEvent["type"], payload: ProjectActivityEvent["payload"]) {
  switch (type) {
    case "project_created":
      return `Project created · ${String(payload.project_name ?? "logical project")}`;
    case "workspace_binding_created":
      return `Workspace binding created · ${String(payload.name ?? "binding")}`;
    case "workspace_binding_revoked":
      return `Workspace binding revoked · ${String(payload.name ?? "binding")}`;
    case "device_revoked":
      return `Device authorization revoked · ${String(payload.device_id ?? "device")}`;
    case "device_connected":
      return `Client Agent connected · ${String(payload.device_id ?? "device")}`;
    case "device_disconnected":
      return `Client Agent disconnected · ${String(payload.device_id ?? "device")}`;
    case "snapshot_committed":
      return `Snapshot committed · ${String(payload.snapshot_id ?? "snapshot")}`;
    case "snapshot_expired":
      return `Snapshot expired · ${String(payload.snapshot_id ?? "snapshot")}`;
    case "project_snapshot":
      return "Project state synchronized";
    case "resynchronization_required":
      return "Activity gap detected · refreshing saved state";
  }
}

function formatBytes(value: number) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 ** 2).toFixed(1)} MB`;
}

function deviceName(device: DeviceMetadataResponse) {
  return `Device ${device.id.slice(0, 8)}`;
}

function deviceNameFor(deviceId: string) {
  return `Device ${deviceId.slice(0, 8)}`;
}
