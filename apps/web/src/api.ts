export type Project = { id: number; root: string; indexed_at_ns: string | null; file_count: number };
export type ProviderConfig = {
  provider: "ollama" | "openai"; model: string; local_url: string; external_network_enabled: boolean;
};
export type Source = { path: string; start_line: number; end_line: number };
export type Message = {
  id: number; role: "user" | "assistant"; content: string; sources: Source[];
  provider: string | null; model: string | null; created_at_ns: string;
};
export type ConversationSummary = {
  id: number; project_id: number; title: string; revision: number; updated_at_ns: string;
};
export type Conversation = { summary: ConversationSummary; messages: Message[] };
export type Draft = {
  id: string; provider: string; model: string; messages: { role: string; content: string }[];
  sources: Source[]; context_truncated: boolean; history_truncated: boolean;
};
export type IndexResult = { added: number; updated: number; unchanged: number; removed: number };
export type Overview = {
  root: string; project_id: number; indexed_at_ns: string | null; file_count: number;
  directories: { path: string | null; label: string; file_count: number }[];
  file_types: { suffix: string; count: number }[];
};
export type RunSummary = { id: number; request: string; status: string; workflow: string; updated_at_ns: string };
export type Artifact = Record<string, unknown>;
export type Run = RunSummary & {
  tasks: { id: number; agent: string; status: string; attempt: number; result: Artifact | null; error: string | null;
    failures?: { attempt: number; message: string; created_at_ns: string }[] }[];
  reviews: { id: number; task_id: number; status: string; reason: string; artifact: Artifact }[];
  events: { event: string; created_at_ns: string }[];
};
export type SpecialistDraft = {
  id: string; role: string; provider: string; model: string; messages: { role: string; content: string }[];
};
export type Evidence = { path: string; start_line: number; end_line: number; sha256: string };
export type Proposal = {
  id: number; key: string; value: string; agent: string; status: string; reason: string;
  base_version: number; evidence: Evidence[];
};
export type SharedEntry = { key: string; value: string; version: number; freshness: string; evidence: Evidence[] };
export type MemoryVersion = { version: number; value: string; proposal_id: number };
export type MemoryEvent = { id: number; memory_key: string; event: string; created_at_ns: string };
export type ExecutionSummary = { id: string; run_id: number; status: string; operation: string | null; removed: number };
export type Execution = ExecutionSummary & {
  path: string; tests: { template: string; exit_code: number | null; output: string; truncated: boolean; timed_out: boolean }[];
  events: { event: string }[];
};
export type ExecutionPreview = { action: "integrate" | "rollback"; patch: string; approval_hash: string; conflicts: string[] };

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export class Api {
  constructor(private token: string) {}
  async request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
    let response: Response;
    try {
      response = await fetch("/api" + path, {
        method, headers: { Authorization: "Bearer " + this.token, ...(body !== undefined ? { "Content-Type": "application/json" } : {}) },
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      });
    } catch {
      throw new ApiError(0, "Cannot reach the local companion.");
    }
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new ApiError(response.status, typeof data?.detail === "string" ? data.detail : "Request failed.");
    }
    return response.status === 204 ? undefined as T : await response.json() as T;
  }
}

export const projectName = (root: string) => root.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || root;
export const sourceLabel = (source: Source) => source.path + ":" + source.start_line +
  (source.end_line !== source.start_line ? "–" + source.end_line : "");
