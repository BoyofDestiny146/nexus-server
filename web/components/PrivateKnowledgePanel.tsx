"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { apiDelete, apiGet, apiPatch, apiPost, apiPut, ApiError, getCurrentUser } from "@/lib/api";
import { classNames } from "@/lib/format";
import { Modal } from "@/components/Modal";

const CATEGORIES = [
  "Biography & Family",
  "Interests & Hobbies",
  "Personal Preferences",
  "Daily Routines",
  "Care & Wellness History",
  "Personal Milestones",
  "Caregiver Instructions",
] as const;

interface Library {
  clientId: string;
  organizationId: string | null;
  enabled: boolean;
  compilationEnabled: boolean;
  awaitingReview: number;
}

interface RecordRow {
  knowledgeId: string;
  category: string;
  title: string;
  content: string;
  sourceType: string;
  sourceRef: string;
  observedAt: string | null;
  reviewStatus: string;
  visibility: string;
  status: string;
  companionAvailable: boolean;
}

interface LibraryPayload {
  library: Library;
  records?: RecordRow[];
  categories: string[];
}

const emptyDraft = {
  category: "Interests & Hobbies",
  title: "",
  content: "",
  sourceType: "administrator_confirmed",
  reviewStatus: "approved",
  visibility: "staff_only",
};

export function PrivateKnowledgePanel({ clientId }: { clientId: string }) {
  const [isAdmin, setIsAdmin] = useState(false);
  const [library, setLibrary] = useState<Library | null>(null);
  const [records, setRecords] = useState<RecordRow[]>([]);
  const [category, setCategory] = useState("");
  const [query, setQuery] = useState("");
  const [companionOnly, setCompanionOnly] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<RecordRow | null>(null);
  const [draft, setDraft] = useState(emptyDraft);

  useEffect(() => {
    const role = getCurrentUser()?.role;
    setIsAdmin(role === "admin" || role === "root");
  }, []);

  const reload = useCallback(async () => {
    const params = new URLSearchParams();
    if (category) params.set("category", category);
    if (query.trim()) params.set("q", query.trim());
    if (companionOnly) params.set("companionOnly", "true");
    const suffix = params.toString() ? `?${params.toString()}` : "";
    const payload = await apiGet<LibraryPayload>(`/agent/${clientId}/private-knowledge/records${suffix}`);
    setLibrary(payload.library);
    setRecords(payload.records ?? []);
    setError(null);
  }, [category, clientId, companionOnly, query]);

  useEffect(() => {
    if (!isAdmin) return;
    void reload().catch((e) => {
      setError(e instanceof ApiError ? e.message : "Could not load private knowledge.");
    });
  }, [isAdmin, reload]);

  const awaiting = library?.awaitingReview ?? 0;
  const categories = useMemo(() => CATEGORIES, []);

  async function setFlags(patch: { enabled?: boolean; compilationEnabled?: boolean }) {
    setBusy(true);
    try {
      const payload = await apiPut<LibraryPayload>(`/agent/${clientId}/private-knowledge`, patch);
      setLibrary(payload.library);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update the private library.");
    } finally {
      setBusy(false);
    }
  }

  function openCreate() {
    setEditing(null);
    setDraft(emptyDraft);
    setEditorOpen(true);
  }

  function openEdit(row: RecordRow) {
    setEditing(row);
    setDraft({
      category: row.category,
      title: row.title,
      content: row.content,
      sourceType: row.sourceType,
      reviewStatus: row.reviewStatus,
      visibility: row.visibility,
    });
    setEditorOpen(true);
  }

  async function saveDraft() {
    setBusy(true);
    try {
      if (editing) {
        await apiPatch(`/agent/${clientId}/private-knowledge/records/${editing.knowledgeId}`, {
          category: draft.category,
          title: draft.title,
          content: draft.content,
          reviewStatus: draft.reviewStatus,
          visibility: draft.visibility,
        });
      } else {
        await apiPost(`/agent/${clientId}/private-knowledge/records`, draft);
      }
      setEditorOpen(false);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save knowledge.");
    } finally {
      setBusy(false);
    }
  }

  async function review(row: RecordRow, patch: Record<string, string>) {
    setBusy(true);
    try {
      await apiPatch(`/agent/${clientId}/private-knowledge/records/${row.knowledgeId}`, patch);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update knowledge.");
    } finally {
      setBusy(false);
    }
  }

  async function remove(row: RecordRow) {
    setBusy(true);
    try {
      await apiDelete(`/agent/${clientId}/private-knowledge/records/${row.knowledgeId}`);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not delete knowledge.");
    } finally {
      setBusy(false);
    }
  }

  if (!isAdmin) return null;

  return (
    <section className="card p-5 mb-4" data-testid="private-knowledge-panel">
      <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
        <div>
          <div className="kicker">PRIVATE KNOWLEDGE</div>
          <p className="mt-1 text-[13px] text-slate-muted leading-relaxed">
            This library belongs to the client. Agents can use it only after the library and the Agent are both enabled.
          </p>
        </div>
        <div className="text-[12px] text-slate-deep">
          {awaiting} awaiting review
        </div>
      </div>

      {error && <p className="mb-3 text-[12px] text-risk-urgent">{error}</p>}

      <div className="flex flex-wrap gap-2 mb-4">
        <button
          type="button"
          className={classNames("text-[12px]", library?.enabled ? "btn-secondary" : "btn-primary")}
          disabled={busy}
          onClick={() => void setFlags({ enabled: !library?.enabled })}
        >
          Private Client Knowledge: {library?.enabled ? "On" : "Off"}
        </button>
        <button
          type="button"
          className={classNames("text-[12px]", library?.compilationEnabled ? "btn-secondary" : "btn-primary")}
          disabled={busy}
          onClick={() => void setFlags({ compilationEnabled: !library?.compilationEnabled })}
        >
          Automatic assessment compilation: {library?.compilationEnabled ? "On" : "Off"}
        </button>
        <button type="button" className="btn-primary text-[12px]" onClick={openCreate}>
          Add knowledge
        </button>
      </div>

      <div className="flex flex-wrap gap-2 mb-3">
        <select
          className="bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px]"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
          aria-label="Knowledge category"
        >
          <option value="">All categories</option>
          {categories.map((item) => (
            <option key={item} value={item}>{item}</option>
          ))}
        </select>
        <input
          className="bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] min-w-[12rem]"
          placeholder="Search knowledge"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <label className="flex items-center gap-1.5 text-[12px] text-slate-deep">
          <input
            type="checkbox"
            checked={companionOnly}
            onChange={(e) => setCompanionOnly(e.target.checked)}
          />
          Show only what Agents can use
        </label>
      </div>

      <ul className="space-y-2">
        {records.length === 0 ? (
          <li className="text-[12px] text-slate-muted">No private knowledge entries yet.</li>
        ) : records.map((row) => (
          <li key={row.knowledgeId} className="rounded-card border border-slate-line/70 bg-white/80 px-3 py-2.5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <div className="text-[13px] text-slate-deep">{row.title}</div>
                <div className="mt-0.5 text-[12px] text-slate-muted">{row.content}</div>
              </div>
              <div className="text-[11px] uppercase tracking-[0.12em] text-slate-muted">{row.category}</div>
            </div>
            <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-muted">
              <span>Source {row.sourceType}</span>
              <span>Observed {row.observedAt ? row.observedAt.slice(0, 10) : "—"}</span>
              <span>Review {row.reviewStatus}</span>
              <span>Visibility {row.visibility}</span>
              <span>Status {row.status}</span>
              <span>{row.companionAvailable ? "Available to Agents" : "Not available to Agents"}</span>
            </div>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" className="btn-secondary text-[12px]" onClick={() => openEdit(row)}>Edit</button>
              <button type="button" className="btn-secondary text-[12px]" disabled={busy} onClick={() => void review(row, { reviewStatus: "approved", visibility: "companion" })}>Approve</button>
              <button type="button" className="btn-secondary text-[12px]" disabled={busy} onClick={() => void review(row, { reviewStatus: "restricted", visibility: "staff_only" })}>Restrict</button>
              <button type="button" className="btn-secondary text-[12px]" disabled={busy} onClick={() => void review(row, { status: "archived" })}>Archive</button>
              <button type="button" className="btn-secondary text-[12px]" disabled={busy} onClick={() => void remove(row)}>Delete</button>
            </div>
          </li>
        ))}
      </ul>

      <Modal
        open={editorOpen}
        onClose={() => setEditorOpen(false)}
        title={editing ? "Edit knowledge" : "Add knowledge"}
        size="lg"
        centered
      >
        <div className="space-y-3" data-testid="private-knowledge-editor">
          <label className="block text-[12px] text-slate-muted">
            Category
            <select
              className="mt-1 w-full bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep"
              value={draft.category}
              onChange={(e) => setDraft({ ...draft, category: e.target.value })}
            >
              {categories.map((item) => (
                <option key={item} value={item}>{item}</option>
              ))}
            </select>
          </label>
          <label className="block text-[12px] text-slate-muted">
            Title
            <input
              className="mt-1 w-full bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep"
              value={draft.title}
              onChange={(e) => setDraft({ ...draft, title: e.target.value })}
            />
          </label>
          <label className="block text-[12px] text-slate-muted">
            Knowledge
            <textarea
              className="mt-1 w-full bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep min-h-[6rem]"
              value={draft.content}
              onChange={(e) => setDraft({ ...draft, content: e.target.value })}
            />
          </label>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <label className="block text-[12px] text-slate-muted">
              Review status
              <select
                className="mt-1 w-full bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep"
                value={draft.reviewStatus}
                onChange={(e) => setDraft({ ...draft, reviewStatus: e.target.value })}
              >
                <option value="unverified">Unverified</option>
                <option value="approved">Approved</option>
                <option value="restricted">Restricted</option>
              </select>
            </label>
            <label className="block text-[12px] text-slate-muted">
              Visibility
              <select
                className="mt-1 w-full bg-white border border-slate-line/80 rounded-card px-2.5 py-1.5 text-[13px] text-slate-deep"
                value={draft.visibility}
                onChange={(e) => setDraft({ ...draft, visibility: e.target.value })}
              >
                <option value="staff_only">Staff only</option>
                <option value="companion">Companion accessible</option>
              </select>
            </label>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <button type="button" className="btn-secondary text-[12px]" onClick={() => setEditorOpen(false)}>Cancel</button>
            <button type="button" className="btn-primary text-[12px]" disabled={busy} onClick={() => void saveDraft()}>
              Save knowledge
            </button>
          </div>
        </div>
      </Modal>
    </section>
  );
}
