"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Copy, Plus, Search, Trash2, Zap } from "lucide-react";
import { apiDelete, apiGet, apiPost, apiPut, ApiError } from "@/lib/api";
import { AppShell, PageHeader } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { EmptyState } from "@/components/EmptyState";
import { Modal } from "@/components/Modal";
import { classNames } from "@/lib/format";
import { triggerLibraryHref } from "@/lib/triggerLibraryPath";

interface AssignedAgent {
  agentId: string;
  agentName: string;
  pendingReview: boolean;
}

interface Library {
  id: number;
  name: string;
  description?: string | null;
  enabled: boolean;
  revision: number;
  assignedAgents: AssignedAgent[];
  assignedCount: number;
  libraryType?: string;
  triggers?: Array<{ id: number; name: string }>;
}

export default function TriggersPage() {
  return (
    <RequireAuth>
      <AppShell>
        <TriggersView />
      </AppShell>
    </RequireAuth>
  );
}

function TriggersView() {
  const [rows, setRows] = useState<Library[] | null>(null);
  const [query, setQuery] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [libraryType, setLibraryType] = useState("device_interaction");
  const [deleteTarget, setDeleteTarget] = useState<Library | null>(null);

  const reload = useCallback(async () => {
    try {
      const data = await apiGet<{ list: Library[] }>(
        "/trigger-libraries" + (query.trim() ? `?q=${encodeURIComponent(query.trim())}` : ""),
      );
      setRows(data.list || []);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load trigger libraries.");
    }
  }, [query]);

  useEffect(() => {
    const t = setTimeout(() => { void reload(); }, query ? 200 : 0);
    return () => clearTimeout(t);
  }, [reload, query]);

  async function create() {
    try {
      await apiPost("/trigger-libraries", { name, description: description || null, libraryType });
      setCreating(false);
      setName("");
      setDescription("");
      setLibraryType("device_interaction");
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not create library.");
    }
  }

  async function duplicate(row: Library) {
    try {
      await apiPost(`/trigger-libraries/${row.id}/duplicate`, {});
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not duplicate.");
    }
  }

  async function toggle(row: Library) {
    try {
      await apiPut(`/trigger-libraries/${row.id}`, { enabled: !row.enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update status.");
    }
  }

  async function remove(row: Library) {
    try {
      await apiDelete(`/trigger-libraries/${row.id}`);
      setDeleteTarget(null);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not delete. Remove assignments first.");
    }
  }

  return (
    <>
      <PageHeader
        kicker="Library"
        title="Triggers"
        subtitle="Reusable trigger libraries. Assign or copy a library to a Virtual Agent or Solid Agent. Libraries do not execute on their own."
        actions={
          <button type="button" className="btn-primary" onClick={() => setCreating(true)}>
            <Plus size={16} /> New Library
          </button>
        }
      />
      <section className="px-8 md:px-12 py-8 space-y-6">
        <div className="relative max-w-sm">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-muted" />
          <input className="input pl-9" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search libraries" aria-label="Search trigger libraries" />
        </div>
        {error && <div className="card p-6 border-risk-urgent/30 bg-risk-urgent/5 text-risk-urgent text-[14px]">{error}</div>}
        {!rows && !error && <div className="card p-8 skeleton h-48" />}
        {rows && rows.length === 0 && (
          <EmptyState icon={Zap} title="No trigger libraries yet" body="Create a library, add triggers, then assign or copy it to an agent." />
        )}
        {rows && rows.length > 0 && (
          <ul className="grid grid-cols-1 md:grid-cols-2 gap-4">
            {rows.map((row) => (
              <li key={row.id} className="card p-5">
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <Link href={triggerLibraryHref(row.id)} className="display-3 text-slate-deep hover:underline">{row.name}</Link>
                    <p className="mt-1 text-[13px] text-slate-muted">{row.description || "—"}</p>
                    <div className="mt-2 text-[11px] uppercase tracking-[0.12em] text-slate-muted">
                      {row.libraryType === "care_wellness" ? "Care & Wellness" : "Device Interaction"} · {row.enabled ? "Enabled" : "Disabled"} · revision {row.revision} · {row.assignedCount} assigned
                    </div>
                    {row.assignedAgents?.length > 0 && (
                      <p className="mt-2 text-[12px] text-slate">
                        Used by {row.assignedAgents.map((agent) => agent.agentName).join(", ")}
                      </p>
                    )}
                  </div>
                  <Zap size={16} className="text-teal shrink-0 mt-1" />
                </div>
                <div className="mt-4 flex flex-wrap gap-2">
                  <Link href={triggerLibraryHref(row.id)} className="btn-secondary text-[12px]">Open</Link>
                  <button type="button" className="btn-secondary text-[12px]" onClick={() => void duplicate(row)}>
                    <Copy size={12} /> Duplicate
                  </button>
                  <button type="button" className={classNames("btn-ghost text-[12px]", row.enabled ? "text-teal-deep" : "")} onClick={() => void toggle(row)}>
                    {row.enabled ? "Disable" : "Enable"}
                  </button>
                  <button type="button" className="btn-ghost text-[12px] text-risk-urgent" onClick={() => setDeleteTarget(row)}>
                    <Trash2 size={12} /> Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <Modal open={creating} title="New trigger library" onClose={() => setCreating(false)}>
        <div className="space-y-3">
          <input className="input" placeholder="Name" value={name} onChange={(e) => setName(e.target.value)} />
          <input className="input" placeholder="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
          <label className="block text-[12px] text-slate-muted">
            Library type
            <select className="input mt-1" value={libraryType} onChange={(e) => setLibraryType(e.target.value)} aria-label="Library type">
              <option value="device_interaction">Device Interaction</option>
              <option value="care_wellness">Care & Wellness</option>
            </select>
          </label>
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary" onClick={() => setCreating(false)}>Cancel</button>
            <button type="button" className="btn-primary" onClick={() => void create()}>Save</button>
          </div>
        </div>
      </Modal>

      <Modal open={!!deleteTarget} title="Delete library" onClose={() => setDeleteTarget(null)}>
        {deleteTarget && (
          <div className="space-y-3 text-[14px] text-slate-deep">
            <p>Delete {deleteTarget.name}? Libraries that are assigned cannot be deleted.</p>
            {deleteTarget.assignedAgents?.length > 0 ? (
              <p>Affected agents: {deleteTarget.assignedAgents.map((agent) => agent.agentName).join(", ")}</p>
            ) : (
              <p>No agents currently use this library.</p>
            )}
            <div className="flex justify-end gap-2">
              <button type="button" className="btn-secondary" onClick={() => setDeleteTarget(null)}>Cancel</button>
              <button type="button" className="btn-primary" onClick={() => void remove(deleteTarget)}>Delete</button>
            </div>
          </div>
        )}
      </Modal>
    </>
  );
}
