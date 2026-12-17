import { useCallback, useEffect, useState } from "react";
import {
  Activity, ArrowRight, BookOpen, Check, ChevronRight, Code2, FileCode2, Folder,
  GitBranch, Layers3, ListChecks, Play, RefreshCw, ShieldCheck, Sparkles, Workflow,
} from "lucide-react";
import {
  Api, Evidence, Execution, ExecutionPreview, ExecutionSummary, MemoryEvent, MemoryVersion, Overview,
  Project, Proposal, ProviderConfig, Run, RunSummary, SharedEntry, SpecialistDraft, projectName,
} from "./api";
import "./views.css";

export type WorkspacePage = "dashboard" | "chat" | "workflows" | "architecture" | "memory" | "privacy" | "settings";
type ViewProps = { api: Api; project: Project };
type Navigate = (page: WorkspacePage, runId?: number) => void;
const base = (id: number) => "/projects/" + id;
const pretty = (value: unknown) => JSON.stringify(value, null, 2);
const date = (ns?: string) => ns ? new Date(Number(ns) / 1e6).toLocaleString() : "—";

export function usePoll<T>(api: Api, path: string | null, interval = 0) {
  const [loaded, setLoaded] = useState<{ path: string; data: T } | null>(null);
  const [failure, setFailure] = useState<{ path: string; message: string } | null>(null);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision(n => n + 1), []);
  const replace = useCallback((data: T) => { if (path) setLoaded({ path, data }); }, [path]);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function read() {
      try {
        const result = await api.request<T>(path!);
        if (!stopped) { setLoaded({ path: path!, data: result }); setFailure(null); }
      } catch (err) {
        if (!stopped) setFailure({ path: path!, message: err instanceof Error ? err.message : "Cannot load data." });
      } finally {
        if (!stopped && interval) timer = setTimeout(read, interval);
      }
    }
    if (path) void read();
    return () => { stopped = true; if (timer) clearTimeout(timer); };
  }, [api, path, interval, revision]);
  return { data: loaded?.path === path ? loaded.data : null, error: failure?.path === path ? failure.message : "", reload, replace };
}

function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function act(work: () => Promise<void>) {
    setBusy(true); setError("");
    try { await work(); } catch (err) { setError(err instanceof Error ? err.message : "Action failed."); }
    finally { setBusy(false); }
  }
  return { busy, error, act };
}

function Status({ value }: { value: string }) {
  return <span className={"view-status status-" + value.replace(/[^a-z_]/g, "")}>{value.replaceAll("_", " ")}</span>;
}
function ErrorText({ children }: { children: string }) {
  return children ? <p className="view-error" role="alert">{children}</p> : null;
}
function Heading({ kicker, title, description, children }: {
  kicker: string; title: string; description: string; children?: React.ReactNode;
}) {
  return <div className="view-heading"><div><div className="section-kicker">{kicker}</div>
    <h1>{title}</h1><p>{description}</p></div>{children}</div>;
}
function Section({ title, aside, children }: { title: string; aside?: React.ReactNode; children: React.ReactNode }) {
  return <section className="view-card"><div className="view-card-head"><h2>{title}</h2>{aside}</div>{children}</section>;
}
function Empty({ children }: { children: React.ReactNode }) { return <p className="view-empty">{children}</p>; }
function Json({ value }: { value: unknown }) { return <pre className="view-code">{pretty(value)}</pre>; }
function ArtifactSummary({ value }: { value: Record<string, unknown> }) {
  const cases = Array.isArray(value.test_cases) ? value.test_cases.filter((x): x is string => typeof x === "string") : [];
  const findings = Array.isArray(value.findings) ? value.findings.flatMap((x: unknown) => {
    if (typeof x === "string") return [x];
    if (x && typeof x === "object" && "description" in x && typeof x.description === "string") return [x.description];
    return [];
  }) : [];
  const items = [...cases, ...findings];
  return <div className="view-caption">
    {typeof value.summary === "string" && <p>{value.summary}</p>}
    {items.length > 0 && <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul>}
  </div>;
}

export function Dashboard({ api, project, navigate, addProject, refresh }: {
  api: Api; project: Project | null; navigate: Navigate; addProject: () => void; refresh: () => void;
}) {
  const id = project?.id;
  const overview = usePoll<Overview>(api, id ? base(id) + "/overview" : null);
  const runs = usePoll<RunSummary[]>(api, id ? base(id) + "/runs" : null, 8000);
  const executions = usePoll<ExecutionSummary[]>(api, id ? base(id) + "/executions" : null, 12000);
  const events = usePoll<MemoryEvent[]>(api, id ? base(id) + "/memory/events" : null, 12000);
  const proposals = usePoll<Proposal[]>(api, id ? base(id) + "/memory/proposals" : null, 12000);
  const pending = runs.data?.filter(r => r.status === "queued" || r.status === "running").length ?? 0;
  const reviews = proposals.data?.filter(p => p.status === "needs_review" || p.status === "conflict").length ?? 0;
  const activity = [
    ...(runs.data ?? []).map(r => ({ id: "run-" + r.id, label: r.request, time: r.updated_at_ns, runId: r.id })),
    ...(events.data ?? []).map(e => ({ id: "memory-" + e.id, label: e.memory_key + " · " + e.event.replaceAll("_", " "), time: e.created_at_ns, runId: undefined })),
  ].sort((a, b) => Number(b.time) - Number(a.time)).slice(0, 6);
  return <div className="view-scroll"><div className="view-container">
    <Heading kicker="WORKSPACE OVERVIEW" title="Project dashboard" description="Your local engineering activity, in one place." />
    {!project ? <Section title="Add your first project"><Empty>Register a local repository to see its activity.</Empty>
      <button className="primary" onClick={addProject}>Add project <ArrowRight size={16} /></button></Section> : <>
      <div className="dashboard-hero"><div><div className="hero-tag"><Folder size={14} /> CURRENT PROJECT</div>
        <h2>{projectName(project.root)}</h2><p>{project.root}</p>
        <div className="button-row"><button className="hero-button" onClick={() => navigate("chat")}>Open chat <ArrowRight size={15} /></button>
          <button className="hero-ghost" onClick={refresh}><RefreshCw size={15} /> Refresh index</button></div></div>
        <div className="hero-decoration" aria-hidden="true"><Code2 size={65} strokeWidth={1.1} /></div></div>
      <div className="metric-grid">
        {[
          { label: "Indexed files", value: overview.data?.file_count ?? project.file_count, icon: FileCode2 },
          { label: "Active runs", value: pending, icon: Workflow },
          { label: "Workspaces", value: executions.data?.filter(w => !w.removed).length ?? 0, icon: GitBranch },
          { label: "Pending memory reviews", value: reviews, icon: BookOpen },
        ].map(({ label, value, icon: Icon }) => <div className="metric-card" key={label}>
          <span className="metric-icon"><Icon size={18} /></span><strong>{value.toLocaleString()}</strong><small>{label}</small>
        </div>)}
      </div>
      <ErrorText>{overview.error || runs.error || executions.error || events.error || proposals.error}</ErrorText>
      <div className="dashboard-grid"><Section title="Recent workflows" aside={<button className="text-link" onClick={() => navigate("workflows")}>View all <ChevronRight size={15} /></button>}>
        {runs.data?.length ? <div className="view-list">{runs.data.slice(0, 6).map(r =>
          <button className="view-list-row" key={r.id} onClick={() => navigate("workflows", r.id)}>
            <span><strong>{r.request}</strong><small>Run #{r.id} · {date(r.updated_at_ns)}</small></span><Status value={r.status} />
          </button>)}</div> : <Empty>No workflows yet. Start an engineering run to track specialist tasks.</Empty>}
        <button className="secondary" onClick={() => navigate("workflows")}><Play size={15} /> Open workflows</button>
      </Section>
      <Section title="Recent activity" aside={<Activity size={17} />}>
        {activity.length ? <div className="view-list">{activity.map(e =>
          <button className="activity-row" key={e.id} onClick={() => e.runId === undefined ? navigate("memory") : navigate("workflows", e.runId)}>
            <span className="activity-dot" /><span><strong>{e.label}</strong><small>{date(e.time)}</small></span></button>)}</div>
          : <Empty>Workflow and memory activity will appear here.</Empty>}
        <button className="text-link" onClick={() => navigate("memory")}>Review memory <ArrowRight size={15} /></button>
      </Section></div>
      <div className="quick-links"><button onClick={() => navigate("architecture")}><Layers3 size={17} /> Architecture map <ArrowRight size={15} /></button>
        <button onClick={() => navigate("privacy")}><ShieldCheck size={17} /> Privacy controls <ArrowRight size={15} /></button></div>
    </>}
  </div></div>;
}

export function Architecture({ api, project }: ViewProps) {
  const overview = usePoll<Overview>(api, base(project.id) + "/overview");
  const data = overview.data;
  return <div className="view-scroll"><div className="view-container">
    <Heading kicker="REPOSITORY INTELLIGENCE" title="Architecture map" description="Explore indexed directory structure and file types." />
    <ErrorText>{overview.error}</ErrorText>
    <Section title="Directory structure" aside={<button className="secondary" onClick={overview.reload}><RefreshCw size={15} /> Refresh view</button>}>
      <p className="view-caption">Containment from the current index. Relationships between code modules are not inferred.</p>
      {data?.directories.length ? <div className="tree-map"><div className="tree-root"><Folder size={19} /> {projectName(data.root)} <small>{data.file_count} files</small></div>
        <div className="tree-branches">{data.directories.map((node, i) => <div className="tree-node" key={i}>
          <Folder size={17} /><strong>{node.label}</strong><small>{node.file_count} files</small></div>)}</div></div>
        : <Empty>{data?.indexed_at_ns ? "The index contains no files." : "Index the project to build its structure map."}</Empty>}
    </Section>
    <Section title="File types"><div className="type-bars">{data?.file_types.map(t => <div key={t.suffix}>
      <span>{t.suffix}</span><div className="bar-track"><i style={{ width: (100 * t.count / Math.max(data.file_count, 1)) + "%" }} /></div>
      <strong>{t.count}</strong></div>)}</div>{!data?.file_types.length && <Empty>No indexed file types.</Empty>}</Section>
  </div></div>;
}

export function MemoryView({ api, project }: ViewProps) {
  const prefix = base(project.id) + "/memory";
  const proposals = usePoll<Proposal[]>(api, prefix + "/proposals", 10000);
  const keys = usePoll<{ key: string; version: number }[]>(api, prefix + "/shared", 10000);
  const [selected, setSelected] = useState<number | null>(null);
  const [key, setKey] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [memoryKey, setMemoryKey] = useState("");
  const [value, setValue] = useState("");
  const [path, setPath] = useState("");
  const [start, setStart] = useState("1");
  const [end, setEnd] = useState("1");
  const proposal = proposals.data?.find(p => p.id === selected);
  const selectedKey = proposal?.key ?? key;
  const entry = usePoll<SharedEntry | null>(api, selectedKey ? prefix + "/shared/" + encodeURIComponent(selectedKey) : null, 15000);
  const history = usePoll<MemoryVersion[]>(api, selectedKey ? prefix + "/shared/" + encodeURIComponent(selectedKey) + "/history" : null);
  const action = useAction();
  async function propose() {
    if (!/^[A-Za-z0-9_.-]{1,120}$/.test(memoryKey) || !value.trim() || !path.trim()) {
      throw new Error("Enter a valid key, knowledge and source path.");
    }
    const current = await api.request<SharedEntry | null>(prefix + "/shared/" + encodeURIComponent(memoryKey));
    if (current && !window.confirm("Propose an update to shared version " + current.version + "?")) return;
    const evidence = await api.request<Evidence>(prefix + "/evidence", "POST", {
      path: path.trim(), start_line: Number(start), end_line: Number(end),
    });
    const result = await api.request<Proposal>(prefix + "/proposals", "POST", {
      agent: "user", idempotency_key: crypto.randomUUID(), key: memoryKey, value: value.trim(),
      evidence: [evidence], base_version: current?.version ?? 0,
    });
    setSelected(result.id); setKey(null); setCreating(false);
    setMemoryKey(""); setValue(""); setPath(""); setStart("1"); setEnd("1");
    proposals.reload(); keys.reload(); entry.reload(); history.reload();
  }
  async function review(approve: boolean) {
    if (!proposal) return;
    const current = await api.request<SharedEntry | null>(prefix + "/shared/" + encodeURIComponent(proposal!.key));
    if (!window.confirm((approve ? "Approve" : "Reject") + " this proposal against shared version " + (current?.version ?? 0) + "?")) return;
    await api.request(prefix + "/proposals/" + proposal!.id + "/review", "POST", {
      approve, expected_version: current?.version ?? 0,
    });
    proposals.reload(); keys.reload(); entry.reload(); history.reload();
  }
  return <div className="view-scroll"><div className="view-container">
    <Heading kicker="PROJECT KNOWLEDGE" title="Memory review" description="Inspect evidence, review proposals, and track accepted versions.">
      <button className="secondary" disabled={action.busy} onClick={() => setCreating(!creating)}>
        {creating ? "Cancel" : "Create proposal"}</button>
    </Heading>
    <ErrorText>{action.error || proposals.error || keys.error || entry.error || history.error}</ErrorText>
    {creating && <Section title="Create a memory proposal">
      <p className="view-caption">Use a file in the selected project as evidence. Interpretations require review.</p>
      <form onSubmit={e => { e.preventDefault(); void action.act(propose); }}>
        <label className="field-label" htmlFor="memory-key">Key</label>
        <input id="memory-key" required maxLength={120} value={memoryKey}
          placeholder="example.architecture" onChange={e => setMemoryKey(e.target.value)} />
        <label className="field-label" htmlFor="memory-value">Knowledge to remember</label>
        <textarea id="memory-value" className="view-input" required maxLength={4000} value={value}
          onChange={e => setValue(e.target.value)} />
        <label className="field-label" htmlFor="memory-path">Project-relative source path</label>
        <input id="memory-path" required value={path} placeholder="src/main.py" onChange={e => setPath(e.target.value)} />
        <label className="field-label" htmlFor="memory-start">First line</label>
        <input id="memory-start" type="number" min="1" required value={start} onChange={e => setStart(e.target.value)} />
        <label className="field-label" htmlFor="memory-end">Last line</label>
        <input id="memory-end" type="number" min={Number(start) || 1} required value={end} onChange={e => setEnd(e.target.value)} />
        <div className="button-row"><button className="primary" disabled={action.busy}>Submit proposal</button></div>
      </form>
    </Section>}
    <div className="split-view"><Section title="Proposals">
      {proposals.data?.length ? <div className="view-list">{proposals.data.map(p => <button key={p.id}
        className={"view-list-row " + (selected === p.id ? "selected-row" : "")}
        onClick={() => { setSelected(p.id); setKey(null); }}><span><strong>{p.key}</strong><small>{p.agent} · #{p.id}</small></span><Status value={p.status} /></button>)}</div>
        : <Empty>No proposals yet.</Empty>}
    </Section><Section title="Shared knowledge">
      {keys.data?.length ? <div className="view-list">{keys.data.map(k => <button key={k.key}
        className={"view-list-row " + (selectedKey === k.key ? "selected-row" : "")}
        onClick={() => { setKey(k.key); setSelected(null); }}><span><strong>{k.key}</strong><small>Version {k.version}</small></span><ChevronRight size={15} /></button>)}</div>
        : <Empty>No accepted entries.</Empty>}
    </Section></div>
    {proposal && <Section title={"Proposal #" + proposal.id} aside={<Status value={proposal.status} />}>
      <p className="view-prose">{proposal.value}</p><p className="view-caption">{proposal.reason} · Base version {proposal.base_version}</p>
      {proposal.evidence.map((e, i) => <div className="evidence-line" key={i}><FileCode2 size={15} />{e.path}:{e.start_line}–{e.end_line}</div>)}
      {["needs_review", "conflict"].includes(proposal.status) && <div className="button-row">
        <button className="primary" disabled={action.busy} onClick={() => action.act(() => review(true))}><Check size={15} /> Approve</button>
        <button className="secondary" disabled={action.busy} onClick={() => action.act(() => review(false))}>Reject</button></div>}
    </Section>}
    {selectedKey && <Section title={"Knowledge · " + selectedKey} aside={entry.data ? <Status value={entry.data.freshness} /> : undefined}>
      {entry.data ? <><p className="view-prose">{entry.data.value}</p><p className="view-caption">Current version {entry.data.version}</p>
        {entry.data.evidence.map((e, i) => <div className="evidence-line" key={i}><FileCode2 size={15} />{e.path}:{e.start_line}–{e.end_line}</div>)}</>
        : <Empty>No accepted version yet.</Empty>}
      {!!history.data?.length && <details className="view-details"><summary>Version history</summary>
        {history.data.map(v => <div className="version-row" key={v.version}><strong>Version {v.version}</strong><p>{v.value}</p></div>)}</details>}
    </Section>}
  </div></div>;
}

function ExecutionPanel({ api, project, runId }: ViewProps & { runId: number }) {
  const prefix = base(project.id) + "/executions";
  const list = usePoll<ExecutionSummary[]>(api, prefix, 10000);
  const [selected, setSelected] = useState<string | null>(null);
  const [preview, setPreview] = useState<ExecutionPreview | null>(null);
  const [template, setTemplate] = useState<"pytest" | "unittest">("pytest");
  const id = selected ?? list.data?.find(w => w.run_id === runId && !w.removed)?.id ?? null;
  const detail = usePoll<Execution>(api, id ? prefix + "/" + id : null, 8000);
  const changes = usePoll<{ changes: { path: string; status: string; approved: boolean; matches_approved: boolean }[]; matches_approved: boolean }>(
    api, id && detail.data && !detail.data.removed ? prefix + "/" + id + "/changes" : null);
  const action = useAction();
  function refresh() { list.reload(); detail.reload(); changes.reload(); setPreview(null); }
  async function create() {
    if (!window.confirm("Create a detached worktree in application data and apply the approved patches?")) return;
    const result = await api.request<Execution>(prefix, "POST", { run_id: runId, approve: true });
    setSelected(result.id); refresh();
  }
  async function inspect() {
    if (id) {
      setSelected(id);
      setPreview(await api.request<ExecutionPreview>(prefix + "/" + id + "/preview"));
    }
  }
  async function apply() {
    if (!id || !preview || preview.conflicts.length) return;
    if (!window.confirm("Approve " + preview.action + " of this recorded patch to the working tree?")) return;
    await api.request(prefix + "/" + id + "/" + preview.action, "POST", { approve: true, approval_hash: preview.approval_hash });
    refresh();
  }
  async function test() {
    if (!id || !window.confirm("Run the " + template + " template? Project code runs with your OS permissions.")) return;
    await api.request(prefix + "/" + id + "/test", "POST", { template, approve: true });
    refresh();
  }
  async function cleanup() {
    if (!id || !window.confirm("Discard this worktree and all its untracked files?")) return;
    await api.request(prefix + "/" + id + "/cleanup", "POST", { approve_discard: true }); refresh();
  }
  async function recover() {
    if (!id || !window.confirm("Confirm the previous operation has stopped before recovery.")) return;
    await api.request(prefix + "/" + id + "/recover", "POST", { confirm_stopped: true }); refresh();
  }
  const matching = list.data?.filter(w => w.run_id === runId) ?? [];
  return <Section title="Execution workspaces" aside={<GitBranch size={17} />}>
    <ErrorText>{action.error || list.error || detail.error || changes.error}</ErrorText>
    <p className="view-caption">Tests run project code with your OS permissions. Review patches before integration.</p>
    <button className="secondary" disabled={action.busy} onClick={() => action.act(create)}><GitBranch size={15} /> Create worktree</button>
    {!!matching.length && <><label className="field-label" htmlFor="execution-select">Workspace</label>
      <select id="execution-select" disabled={action.busy} value={id ?? ""} onChange={e => { setSelected(e.target.value); setPreview(null); }}>
        {matching.map(w => <option key={w.id} value={w.id}>{w.id.slice(0, 8)} · {w.status}{w.removed ? " · removed" : ""}</option>)}
      </select></>}
    {detail.data && <div className="view-subsection"><div className="view-inline"><Status value={detail.data.status} />
      {detail.data.operation && <Status value={detail.data.operation} />}</div>
      <div className="button-row">
        {!detail.data.removed && <><select aria-label="Test template" value={template} onChange={e => setTemplate(e.target.value as typeof template)}>
          <option value="pytest">pytest</option><option value="unittest">unittest</option></select>
          <button className="secondary" disabled={action.busy || !!detail.data.operation} onClick={() => action.act(test)}>Run test</button></>}
        <button className="secondary" disabled={action.busy || !!detail.data.operation} onClick={() => action.act(inspect)}>Preview patch</button>
        {!detail.data.removed && <button className="text-button" disabled={action.busy || !!detail.data.operation} onClick={() => action.act(cleanup)}>Discard worktree</button>}
        {detail.data.operation && <button className="secondary" disabled={action.busy} onClick={() => action.act(recover)}>Recover</button>}
      </div>
      {changes.data && <details className="view-details"><summary>Changed files</summary><Json value={changes.data} /></details>}
      {preview && <div className="view-subsection"><h3>Integration preview</h3>
        {!!preview.conflicts.length && <p className="view-error">Conflicts: {preview.conflicts.join(", ")}</p>}
        <pre className="view-code">{preview.patch}</pre><button className="primary" disabled={action.busy || !!preview.conflicts.length}
          onClick={() => action.act(apply)}>Approve {preview.action}</button></div>}
      {detail.data.tests.map((t, i) => <details className="view-details" key={i}><summary>{t.template} · exit {t.exit_code ?? "unknown"}{t.timed_out ? " · timed out" : ""}</summary>
        <pre className="view-code">{t.output}</pre></details>)}
    </div>}
  </Section>;
}

export function Workflows({ api, project, initialRun }: ViewProps & { initialRun?: number | null }) {
  const prefix = base(project.id) + "/runs";
  const list = usePoll<RunSummary[]>(api, prefix, 6000);
  const [selected, setSelected] = useState<number | null>(initialRun ?? null);
  const run = usePoll<Run>(api, selected ? prefix + "/" + selected : null, 5000);
  const [request, setRequest] = useState("");
  const [terms, setTerms] = useState("");
  const [draft, setDraft] = useState<SpecialistDraft | null>(null);
  const [consent, setConsent] = useState(false);
  const [notice, setNotice] = useState("");
  const action = useAction();
  function refresh() { list.reload(); run.reload(); }
  function select(id: number) { setSelected(id); setDraft(null); setConsent(false); setNotice(""); }
  async function create() {
    const result = await api.request<Run>(prefix, "POST", { request: request.trim(), workflow: "engineering" });
    setRequest(""); select(result.id); list.reload();
  }
  async function prepare() {
    if (!selected) return;
    const search = terms.split(",").map(t => t.trim()).filter(Boolean).slice(0, 16);
    setDraft(await api.request<SpecialistDraft>(prefix + "/" + selected + "/specialists/prepare", "POST",
      search.length ? { terms: search } : {})); setConsent(false); setNotice("");
  }
  async function send() {
    if (!selected || !draft || (draft.provider === "openai" && !consent)) return;
    try {
      const updated = await api.request<Run>(prefix + "/" + selected + "/specialists/send", "POST", { draft_id: draft.id, allow_external: consent });
      run.replace(updated);
    } finally { setDraft(null); setConsent(false); refresh(); }
  }
  async function discard() {
    if (selected && draft) await api.request(prefix + "/" + selected + "/specialists/drafts/" + draft.id, "DELETE");
    setDraft(null); setConsent(false);
  }
  async function decide(id: number, approve: boolean) {
    if (!selected || !window.confirm((approve ? "Approve" : "Reject") + " this specialist artifact?")) return;
    await api.request(prefix + "/" + selected + "/reviews/" + id, "POST", { approve }); refresh();
  }
  async function operation(name: string) {
    if (!selected) return;
    if (name === "recover" && !window.confirm("Check for expired worker leases?")) return;
    const updated = await api.request<Run>(prefix + "/" + selected + "/" + name, "POST");
    run.replace(updated);
    if (name === "retry") setNotice("Task requeued. Prepare the next specialist to send a fresh request.");
    refresh();
  }
  const current = run.data;
  const waiting = current?.reviews.some(r => r.status === "pending");
  return <div className="view-scroll"><div className="view-container">
    <Heading kicker="ENGINEERING WORKFLOWS" title="Task workspace" description="Plan, review and track coordinated engineering work." />
    <ErrorText>{action.error || list.error || run.error}</ErrorText>
    {notice && <p role="status" className="view-caption">{notice}</p>}
    <Section title="Start an engineering run"><form onSubmit={e => { e.preventDefault(); void action.act(create); }}>
      <label className="field-label" htmlFor="run-request">Engineering request</label>
      <textarea id="run-request" className="view-input" value={request} onChange={e => setRequest(e.target.value)}
        placeholder="Describe the change or investigation" maxLength={4000} />
      <button className="primary" disabled={!project.indexed_at_ns || !request.trim() || action.busy}><Play size={15} /> Create run</button>
      {!project.indexed_at_ns && <p className="view-caption">Index this project first.</p>}
    </form></Section>
    <div className="split-view"><Section title="Run history">
      {list.data?.length ? <div className="view-list">{list.data.map(r => <button key={r.id} disabled={action.busy}
        className={"view-list-row " + (selected === r.id ? "selected-row" : "")} onClick={() => select(r.id)}>
        <span><strong>{r.request}</strong><small>#{r.id} · {date(r.updated_at_ns)}</small></span><Status value={r.status} />
      </button>)}</div> : <Empty>No runs yet.</Empty>}
    </Section><Section title="Run details" aside={current && <Status value={current.status} />}>
      {current ? <>
        <h3 className="view-prose">{current.request}</h3>
        <div className="task-timeline">{current.tasks.map((t, i) => <div className="task-line" key={t.id}>
          <span className="task-number">{i + 1}</span><div><div className="view-inline"><strong>{t.agent}</strong><Status value={t.status} /></div>
            {t.error && <p className="view-error">{t.error}</p>}
            {Array.isArray(t.result?.quality_warnings) && <div className="review-box">
              <strong>Quality checks need attention</strong>
              <ul>{t.result.quality_warnings.filter((w): w is string => typeof w === "string")
                .map(w => <li key={w}>{w}</li>)}</ul>
            </div>}
            {t.result && <ArtifactSummary value={t.result} />}
            {!!t.failures?.length && <details className="view-details"><summary>Failure history</summary>
              {t.failures.map(f => <p className="view-caption" key={f.attempt}>Attempt {f.attempt} · {date(f.created_at_ns)}<br />{f.message}</p>)}
            </details>}
            {t.result && <details className="view-details"><summary>Artifact</summary><Json value={t.result} /></details>}</div>
        </div>)}</div>
        {current.reviews.map(r => <div className="review-box" key={r.id}><div className="view-inline"><strong>{r.reason}</strong><Status value={r.status} /></div>
          <details className="view-details"><summary>Inspect artifact</summary><Json value={r.artifact} /></details>
          {r.status === "pending" && <div className="button-row"><button className="primary" disabled={action.busy} onClick={() => action.act(() => decide(r.id, true))}>Approve</button>
            <button className="secondary" disabled={action.busy} onClick={() => action.act(() => decide(r.id, false))}>Reject</button></div>}</div>)}
        {["failed", "interrupted"].includes(current.status) && <button className="secondary" disabled={action.busy}
          onClick={() => action.act(() => operation("retry"))}>Retry task</button>}
        {current.status === "running" && <button className="secondary" disabled={action.busy} onClick={() => action.act(() => operation("recover"))}>Check recovery</button>}
        {current.workflow === "repository_brief" && current.status === "queued" && <button className="primary" disabled={action.busy}
          onClick={() => action.act(() => operation("execute"))}>Execute brief</button>}
        {current.workflow === "engineering" && current.status === "queued" && !waiting && !draft &&
          <div className="view-subsection"><label className="field-label" htmlFor="terms">Search terms (optional, comma separated)</label>
            <input id="terms" value={terms} onChange={e => setTerms(e.target.value)} placeholder="Component, function" />
            <button className="primary" disabled={action.busy} onClick={() => action.act(prepare)}>Prepare next specialist</button></div>}
        {draft && <div className="review-box"><h3>Review request · {draft.role}</h3><p className="view-caption">{draft.provider} · {draft.model}</p>
          <div className="preview-messages">{draft.messages.map((m, i) => <details key={i}><summary>{m.role}</summary><pre>{m.content}</pre></details>)}</div>
          {draft.provider === "openai" && <label className="check-row"><input type="checkbox" checked={consent}
            onChange={e => setConsent(e.target.checked)} /> I consent to sending these messages to OpenAI.</label>}
          <div className="button-row"><button className="primary" disabled={action.busy || (draft.provider === "openai" && !consent)}
            onClick={() => action.act(send)}>Send request</button><button className="secondary" disabled={action.busy} onClick={() => action.act(discard)}>Discard</button></div></div>}
      </> : <Empty>Select a run to inspect its tasks and reviews.</Empty>}
    </Section></div>
    {current?.status === "succeeded" && current.workflow === "engineering" && selected &&
      current.tasks.some(t => typeof t.result?.patch === "string" && t.result.patch.length > 0) &&
      <ExecutionPanel key={selected} api={api} project={project} runId={selected} />}
  </div></div>;
}

export function Privacy({ api, config, onSave, openSettings }: {
  api: Api; config: ProviderConfig | null; onSave: (c: ProviderConfig) => void; openSettings: () => void;
}) {
  const action = useAction();
  async function disableCloud() {
    if (!config || !window.confirm("Disable external provider requests?")) return;
    const result = await api.request<ProviderConfig>("/llm/config", "PUT", { ...config, external_network_enabled: false });
    onSave(result);
  }
  return <div className="view-scroll"><div className="view-container">
    <Heading kicker="LOCAL CONTROL" title="Privacy controls" description="Inspect provider access and local data boundaries." />
    <ErrorText>{action.error}</ErrorText>
    <Section title="Model network access" aside={<Status value={config?.external_network_enabled ? "enabled" : "disabled"} />}>
      <p className="view-prose">{config ? config.provider + " · " + config.model : "No provider configured"}</p>
      <p className="view-caption">Cloud requests require an enabled provider and consent for each prepared request. Local runtimes have their own network settings.</p>
      <div className="button-row"><button className="secondary" onClick={openSettings}>Provider settings</button>
        {config?.external_network_enabled && <button className="secondary" disabled={action.busy} onClick={() => action.act(disableCloud)}>Disable external requests</button>}</div>
    </Section>
    <Section title="Local data"><div className="policy-list">
      <p><ShieldCheck size={17} /> Indexing excludes common credential paths and generated directories.</p>
      <p><BookOpen size={17} /> Conversations, tasks and memory are stored in local SQLite without application encryption.</p>
      <p><Code2 size={17} /> Provider keys use the OS credential store. Review cloud previews before sending.</p>
      <p><GitBranch size={17} /> Test templates execute project code with your OS permissions.</p>
    </div></Section>
  </div></div>;
}
