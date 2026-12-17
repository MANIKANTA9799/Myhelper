import { useEffect, useRef, useState } from "react";
import {
  Activity, ArrowRight, ArrowUp, BookOpen, Check, ChevronDown, ChevronRight, Gauge, GitBranch,
  CircleHelp, Code2, FileCode2, Folder, FolderPlus, Layers3, MessageSquare,
  PanelLeft, Plus, RefreshCw, Search, Settings2, ShieldCheck, Sparkles, Terminal,
  Trash2, Workflow, X,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import {
  Api, ApiError, Conversation, ConversationSummary, Draft, IndexResult, Project,
  ProviderConfig, projectName, sourceLabel,
} from "./api";
import Settings from "./Settings";
import { Architecture, Dashboard, MemoryView, Privacy, Workflows, WorkspacePage } from "./WorkspaceViews";

type Pending = { projectId: number; conversationId: number; draft: Draft };
type Page = WorkspacePage;
const pageTitles: Record<Page, string> = {
  dashboard: "Dashboard", chat: "Chat", workflows: "Workflows", architecture: "Architecture",
  memory: "Memory", privacy: "Privacy", settings: "Model settings",
};
const navigation = [
  { page: "dashboard", icon: Gauge }, { page: "chat", icon: MessageSquare },
  { page: "workflows", icon: Workflow }, { page: "architecture", icon: Layers3 },
  { page: "memory", icon: BookOpen }, { page: "privacy", icon: ShieldCheck },
  { page: "settings", icon: Settings2 },
] as const;

function Brand() {
  return <div className="brand"><span className="brand-mark"><Code2 size={23} strokeWidth={2.5} /></span>
    <span>MyHelper<small>ENGINEERING WORKSPACE</small></span></div>;
}

function Modal({ title, children, close }: { title: string; children: React.ReactNode; close: () => void }) {
  return <div className="modal-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) close(); }}>
    <section className="modal" role="dialog" aria-modal="true" aria-label={title}>
      <div className="modal-head"><h2>{title}</h2><button className="icon-button" onClick={close} aria-label="Close"><X size={19} /></button></div>
      {children}
    </section>
  </div>;
}

export default function App() {
  const [api, setApi] = useState<Api | null>(null);
  const [token, setToken] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState<number | null>(null);
  const [config, setConfig] = useState<ProviderConfig | null>(null);
  const [page, setPage] = useState<Page>("dashboard");
  const [selectedRun, setSelectedRun] = useState<number | null>(null);
  const [summaries, setSummaries] = useState<ConversationSummary[]>([]);
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [message, setMessage] = useState("");
  const [useContext, setUseContext] = useState(true);
  const [registerOpen, setRegisterOpen] = useState(false);
  const [rootInput, setRootInput] = useState("");
  const [pending, setPending] = useState<Pending | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);
  const project = projects.find(p => p.id === projectId) ?? null;
  function navigate(next: Page, runId?: number) {
    setSelectedRun(runId ?? null); setPage(next); setSidebarOpen(false);
  }

  function report(err: unknown) {
    setError(err instanceof Error ? err.message : "Something went wrong.");
  }
  async function action(work: () => Promise<void>) {
    setBusy(true); setError(""); setNotice("");
    try { await work(); } catch (err) { report(err); } finally { setBusy(false); }
  }
  async function connect() {
    await action(async () => {
      const client = new Api(token.trim());
      await client.request("/health");
      const [list, settings] = await Promise.all([
        client.request<Project[]>("/projects"), client.request<ProviderConfig | null>("/llm/config"),
      ]);
      setProjects(list); setProjectId(list[0]?.id ?? null); setConfig(settings); setApi(client); setToken("");
    });
  }
  async function refreshProjects(client: Api) {
    const list = await client.request<Project[]>("/projects"); setProjects(list); return list;
  }
  async function refreshSummaries(client: Api, id: number) {
    setSummaries(await client.request<ConversationSummary[]>("/projects/" + id + "/conversations"));
  }
  useEffect(() => {
    let cancelled = false;
    setSummaries([]); setConversation(null); setMessage("");
    if (api && projectId !== null) {
      api.request<ConversationSummary[]>("/projects/" + projectId + "/conversations")
        .then(list => { if (!cancelled) setSummaries(list); })
        .catch(err => { if (!cancelled) report(err); });
    }
    return () => { cancelled = true; };
  }, [api, projectId]);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [conversation]);

  async function register() {
    if (!api) return;
    await action(async () => {
      const added = await api.request<Project>("/projects", "POST", { root: rootInput.trim() });
      await refreshProjects(api); setProjectId(added.id); setRegisterOpen(false); setRootInput(""); navigate("dashboard");
      const result = await api.request<IndexResult>("/projects/" + added.id + "/index", "POST");
      await refreshProjects(api); setNotice("Project indexed · " + (result.added + result.updated + result.unchanged) + " files");
    });
  }
  async function indexProject() {
    if (!api || !project) return;
    await action(async () => {
      const result = await api.request<IndexResult>("/projects/" + project.id + "/index", "POST");
      await refreshProjects(api);
      setNotice("Index refreshed · " + result.added + " added, " + result.updated + " updated");
    });
  }
  async function openConversation(id: number) {
    if (!api || projectId === null) return;
    await action(async () => {
      const result = await api.request<Conversation>("/projects/" + projectId + "/conversations/" + id);
      setConversation(result); navigate("chat"); setMessage("");
    });
  }
  function newConversation() {
    if (message.trim() && !window.confirm("Discard the unsent message and start a new chat?")) return;
    setConversation(null); setMessage(""); navigate("chat"); setError("");
  }
  async function sendDraft(item: Pending, allowExternal: boolean) {
    if (!api) return;
    const base = "/projects/" + item.projectId + "/conversations/" + item.conversationId;
    const result = await api.request<Conversation>(base + "/send", "POST", {
      draft_id: item.draft.id, allow_external: allowExternal,
    });
    setConversation(result); setMessage(""); setPending(null); setConsent(false);
    await refreshSummaries(api, item.projectId);
  }
  async function prepare() {
    if (!api || !project || !message.trim()) return;
    if (!config) { setPage("settings"); setError("Configure a model provider first."); return; }
    await action(async () => {
      let current = conversation;
      if (!current) {
        current = await api.request<Conversation>("/projects/" + project.id + "/conversations", "POST");
        setConversation(current); await refreshSummaries(api, project.id);
      }
      const draft = await api.request<Draft>("/projects/" + project.id + "/conversations/" + current.summary.id + "/prepare", "POST", {
        message: message.trim(), use_context: useContext && !!project.indexed_at_ns,
      });
      const item = { projectId: project.id, conversationId: current.summary.id, draft };
      if (draft.provider === "openai") { setPending(item); setConsent(false); }
      else {
        try { await sendDraft(item, false); }
        catch (err) { throw err; }
      }
    });
  }
  async function closePreview() {
    if (!pending || !api || busy) return;
    const item = pending; setPending(null); setConsent(false);
    try {
      await api.request("/projects/" + item.projectId + "/conversations/" + item.conversationId + "/drafts/" + item.draft.id, "DELETE");
    } catch { /* Drafts expire locally if discarded after expiry. */ }
  }
  async function confirmPreview() {
    if (!pending || !consent) return;
    const item = pending;
    await action(async () => {
      try { await sendDraft(item, true); }
      catch (err) { setPending(null); setConsent(false); throw err; }
    });
  }
  async function deleteConversation() {
    if (!api || projectId === null || !conversation || !window.confirm("Delete this conversation and its local history?")) return;
    await action(async () => {
      await api.request("/projects/" + projectId + "/conversations/" + conversation.summary.id, "DELETE");
      setConversation(null); await refreshSummaries(api, projectId); setNotice("Conversation deleted.");
    });
  }
  function disconnect() {
    setApi(null); setProjects([]); setProjectId(null); setConfig(null); navigate("dashboard");
    setError(""); setNotice(""); setPending(null); setSidebarOpen(false);
  }

  return <div className="app-shell">
    <aside className={"sidebar " + (sidebarOpen ? "sidebar-open" : "")}>
      <Brand />
      <button className="sidebar-close side-icon" onClick={() => setSidebarOpen(false)} aria-label="Close sidebar"><X size={18} /></button>
      <div className="sidebar-section">
        <div className="side-label">WORKSPACE</div>
        <div className="project-select">
          <span className="folder-icon"><Folder size={17} /></span>
          <select aria-label="Select project" value={projectId ?? ""} disabled={!api || !projects.length}
            onChange={e => { setProjectId(Number(e.target.value)); navigate("dashboard"); }}>
            {!projects.length && <option value="">Select a project</option>}
            {projects.map(p => <option key={p.id} value={p.id}>{projectName(p.root)}</option>)}
          </select><ChevronDown size={15} className="select-chevron" />
        </div>
        <button className="add-project" disabled={!api || busy} onClick={() => setRegisterOpen(true)}><Plus size={15} /> Add project</button>
      </div>
      <nav className="side-nav">
        {navigation.map(({ page: item, icon: Icon }) => <button key={item} className={page === item ? "active" : ""}
          disabled={!api && item !== "dashboard"} onClick={() => navigate(item)}>
          <Icon size={18} /> {pageTitles[item]} <ChevronRight size={15} className="nav-arrow" /></button>)}
      </nav>
      <div className="history-section">
        <div className="side-label history-label">CONVERSATIONS</div>
        <button className="new-chat-sidebar" disabled={!project || busy} onClick={newConversation}><Plus size={17} /> New chat</button>
        {summaries.length ? <div className="history-list">{summaries.map(s =>
          <button key={s.id} className={"history-item " + (conversation?.summary.id === s.id ? "chosen" : "")}
            onClick={() => openConversation(s.id)} disabled={busy}><MessageSquare size={15} /><span>{s.title}</span></button>
        )}</div> : <p className="side-empty">Your conversations will appear here.</p>}
      </div>
      <div className="sidebar-bottom">
        <span className={"status-dot " + (api ? "online" : "")} />
        <span><strong>Local companion</strong><small>{api ? "Session connected" : "Not connected"}</small></span>
        {api && <button className="side-icon" onClick={disconnect} title="Disconnect"><X size={16} /></button>}
      </div>
    </aside>
    <main className="main-area">
      <header className="topbar">
        <button className="mobile-menu icon-button" onClick={() => setSidebarOpen(!sidebarOpen)} aria-label="Toggle sidebar"><PanelLeft size={19} /></button>
        <div className="breadcrumb"><Layers3 size={16} /><span>Workspace</span><ChevronRight size={14} />
          <strong>{pageTitles[page]}</strong></div>
        <div className="top-actions">
          <span className="local-badge"><span className={"status-dot " + (api ? "online" : "")} />{api ? "Connected" : "Disconnected"}</span>
          {project && page === "chat" && <button className="secondary new-chat-action" disabled={busy} onClick={newConversation}><Plus size={16} /> New chat</button>}
          {project && (page === "dashboard" || page === "chat" || page === "architecture") && <button className="icon-button" title="Refresh project index"
            aria-label="Refresh project index" disabled={busy} onClick={indexProject}><RefreshCw size={17} /></button>}
          {api && <button className="icon-button" title="Model settings" onClick={() => setPage("settings")}><Settings2 size={18} /></button>}
        </div>
      </header>
      {error && <div className="alert error" role="alert"><span>{error}</span><button onClick={() => setError("")} aria-label="Dismiss"><X size={16} /></button></div>}
      {notice && <div className="alert success" role="status"><span><Check size={15} /> {notice}</span><button onClick={() => setNotice("")} aria-label="Dismiss"><X size={16} /></button></div>}
      {!api ? <div className="connect-view">
        <div className="connect-card">
          <div className="hero-icon"><Terminal size={25} /></div>
          <div className="section-kicker">LOCAL CONNECTION</div>
          <h1>Connect your workspace</h1>
          <p>Start the MyHelper companion and enter its session token to access your projects.</p>
          <form onSubmit={e => { e.preventDefault(); connect(); }}>
            <label className="field-label" htmlFor="token">Companion token</label>
            <input id="token" type="password" autoComplete="off" value={token} onChange={e => setToken(e.target.value)} placeholder="Paste your local API token" />
            <button className="primary connect-button" disabled={!token.trim() || busy}>Connect workspace <ArrowRight size={17} /></button>
          </form>
          <div className="connection-note"><ShieldCheck size={16} /> Token stays in this tab’s memory.</div>
        </div>
      </div> : page === "settings" ? <div className="settings-scroll"><Settings api={api} config={config} onSave={setConfig} report={report} /></div> :
        page === "dashboard" ? <Dashboard key={projectId ?? "none"} api={api} project={project} navigate={navigate}
          addProject={() => setRegisterOpen(true)} refresh={indexProject} /> :
        page === "privacy" ? <Privacy api={api} config={config} onSave={setConfig} openSettings={() => navigate("settings")} /> :
        !project && page !== "chat" ? <div className="view-scroll"><div className="view-container"><p className="view-empty">Select or add a project to continue.</p></div></div> :
        project && page === "workflows" ? <Workflows key={project.id + ":" + (selectedRun ?? "all")} api={api} project={project} initialRun={selectedRun} /> :
        project && page === "architecture" ? <Architecture key={project.id} api={api} project={project} /> :
        project && page === "memory" ? <MemoryView key={project.id} api={api} project={project} /> :
        <div className="workspace-layout">
          <section className="workspace-main">
            {conversation?.messages.length ? <div className="message-scroll">
              <div className="conversation-title"><div className="section-kicker">CONVERSATION</div>
                <div><h2>{conversation.summary.title}</h2><button className="icon-button" onClick={deleteConversation} title="Delete conversation" disabled={busy}><Trash2 size={16} /></button></div></div>
              {conversation.messages.map(m => <article key={m.id} className={"message " + m.role}>
                <div className="message-avatar">{m.role === "assistant" ? <Code2 size={17} /> : "Y"}</div>
                <div className="message-body"><div className="message-heading">{m.role === "assistant" ? "MyHelper" : "You"}
                  {m.model && <small>{m.model}</small>}</div>
                  {m.role === "assistant" ? <div className="markdown"><ReactMarkdown components={{
                    img: ({ alt }) => <span>[Image omitted{alt ? ": " + alt : ""}]</span>,
                    a: ({ href, children }) => <a href={href} target="_blank" rel="noreferrer noopener">{children}</a>,
                  }}>{m.content}</ReactMarkdown></div> : <p className="plain-message">{m.content}</p>}
                  {!!m.sources.length && <div className="source-list">{m.sources.map((s, i) => <span key={i} className="source-chip"><FileCode2 size={13} />{sourceLabel(s)}</span>)}</div>}
                </div>
              </article>)}<div ref={bottom} />
            </div> : <div className="empty-workspace">
              <div className="empty-inner">
                <div className="hero-icon"><Sparkles size={25} strokeWidth={1.8} /></div>
                <div className="section-kicker">REPOSITORY WORKSPACE</div>
                <h1>{project ? "What are we building?" : "Your workspace starts here"}</h1>
                <p>{project ? "Explore your code, investigate issues, and plan your next change with repository context." :
                  "Add a local project to index your code and start a repository-aware conversation."}</p>
                {project ? <div className="suggestions">
                  {[
                    { icon: Layers3, title: "Map the architecture", text: "Explain the main architecture and components.", tone: "mint" },
                    { icon: Search, title: "Investigate a bug", text: "Help me investigate a bug in this project.", tone: "peach" },
                    { icon: BookOpen, title: "Explain a component", text: "Explain how the main components work together.", tone: "lavender" },
                  ].map(({ icon: Icon, title, text, tone }) => <button className="suggestion" key={title}
                    onClick={() => setMessage(text)}><span className={"suggestion-icon " + tone}><Icon size={19} /></span>
                    <strong>{title}</strong><small>{text}</small><ArrowRight size={15} className="suggestion-arrow" /></button>)}
                </div> : <button className="primary" onClick={() => setRegisterOpen(true)}><FolderPlus size={17} /> Add a project</button>}
              </div>
            </div>}
            <div className="composer-wrap">
              <form className="composer" onSubmit={e => { e.preventDefault(); prepare(); }}>
                <textarea aria-label="Message" value={message} onChange={e => setMessage(e.target.value)}
                  placeholder={project ? "Ask about your repository…" : "Add a project to start a conversation"}
                  disabled={!project || busy} maxLength={16000}
                  onKeyDown={e => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); prepare(); } }} />
                <div className="composer-bar">
                  <button type="button" className={"context-toggle " + (useContext && project?.indexed_at_ns ? "enabled" : "")}
                    disabled={!project?.indexed_at_ns} onClick={() => setUseContext(!useContext)}>
                    <Code2 size={15} /> Context {useContext && project?.indexed_at_ns ? "on" : "off"}</button>
                  <span className="composer-spacer" />
                  <button className="send-button" disabled={!project || !message.trim() || busy} title="Send (Ctrl + Enter)"><ArrowUp size={19} /></button>
                </div>
              </form>
              <div className="composer-hint"><ShieldCheck size={13} /> {config?.provider === "openai" ? "Cloud requests require your review" : "Local workspace · Check runtime privacy settings"}</div>
            </div>
          </section>
          <aside className="inspector">
            <div className="inspector-heading"><span>Workspace details</span><CircleHelp size={15} /></div>
            <div className="inspector-card">
              <div className="inspector-icon"><Folder size={19} /></div>
              <h3>{project ? projectName(project.root) : "No project selected"}</h3>
              <p className="path-text">{project?.root ?? "Choose a local repository to get started."}</p>
              <div className="detail-divider" />
              <div className="detail-row"><span>Index status</span><strong className={project?.indexed_at_ns ? "green-text" : ""}>
                {project?.indexed_at_ns ? "Ready" : "Not indexed"}</strong></div>
              <div className="detail-row"><span>Indexed files</span><strong>{project?.file_count.toLocaleString() ?? "—"}</strong></div>
              <button className="secondary full" disabled={!project || busy} onClick={indexProject}><RefreshCw size={15} /> {project?.indexed_at_ns ? "Refresh index" : "Index project"}</button>
            </div>
            <div className="inspector-card provider-card">
              <div className="detail-row"><span>Model provider</span><Activity size={16} /></div>
              <h3>{config ? (config.provider === "ollama" ? "Ollama" : "OpenAI") : "Not configured"}</h3>
              <p className="path-text">{config?.model ?? "Select a model to enable chat."}</p>
              <button className="text-link" onClick={() => setPage("settings")}>Configure provider <ArrowRight size={14} /></button>
            </div>
            <div className="privacy-note"><ShieldCheck size={18} /><span><strong>Privacy controls</strong><small>Cloud requests are reviewed before sending.</small></span></div>
          </aside>
        </div>}
    </main>
    {registerOpen && <Modal title="Add a local project" close={() => { if (!busy) setRegisterOpen(false); }}>
      <p className="muted">Enter the absolute path to a repository on this computer. MyHelper will index its files locally.</p>
      <form onSubmit={e => { e.preventDefault(); register(); }}>
        <label className="field-label" htmlFor="project-directory">Project directory</label>
        <input id="project-directory" autoFocus value={rootInput} onChange={e => setRootInput(e.target.value)} placeholder="C:\Projects\my-project" />
        <div className="button-row"><button className="primary" disabled={!rootInput.trim() || busy}><FolderPlus size={16} /> Add and index</button>
          <button type="button" className="secondary" onClick={() => setRegisterOpen(false)} disabled={busy}>Cancel</button></div>
      </form>
    </Modal>}
    {pending && <Modal title="Review cloud request" close={closePreview}>
      <p className="muted">This sends the messages and repository context shown below to <strong>OpenAI · {pending.draft.model}</strong>.</p>
      {(pending.draft.context_truncated || pending.draft.history_truncated) && <p className="field-hint">Some context or older history was omitted to fit the budget.</p>}
      <div className="preview-messages">{pending.draft.messages.map((m, i) =>
        <details key={i} open={i === pending.draft.messages.length - 1}><summary>{m.role}</summary><pre>{m.content}</pre></details>)}</div>
      <label className="check-row"><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
        <span>I consent to send these messages to OpenAI.</span></label>
      <div className="button-row"><button className="primary" disabled={!consent || busy} onClick={confirmPreview}>Send to OpenAI <ArrowRight size={16} /></button>
        <button className="secondary" disabled={busy} onClick={closePreview}>Cancel</button></div>
    </Modal>}
  </div>;
}
