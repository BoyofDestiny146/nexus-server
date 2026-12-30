"use client";

import { useCallback, useEffect, useState } from "react";
import { apiDelete, apiGet, apiPost, apiPut, ApiError } from "@/lib/api";

interface Library {
  id: number;
  name: string;
}

interface AgentTriggers {
  assigned: Array<{
    libraryId: number;
    name: string;
    enabled: boolean;
    pendingReview: boolean;
    source: string;
    triggers?: Array<{
      id: number;
      name: string;
      enabled: boolean;
      phrases?: string[];
    }>;
  }>;
  owned: Array<{
    id: number;
    name: string;
    source: string;
    sourceLibraryId?: number | null;
    enabled: boolean;
    phrases: string[];
    commandName: string;
  }>;
}

export function AgentTriggersPanel({ agentId }: { agentId: string }) {
  const [data, setData] = useState<AgentTriggers | null>(null);
  const [libraries, setLibraries] = useState<Library[]>([]);
  const [libraryId, setLibraryId] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [utterance, setUtterance] = useState("Display video zone");
  const [result, setResult] = useState<string | null>(null);
  const [ownName, setOwnName] = useState("");
  const [ownPhrase, setOwnPhrase] = useState("");

  const reload = useCallback(async () => {
    try {
      const [section, catalog] = await Promise.all([
        apiGet<AgentTriggers>(`/agent/${agentId}/triggers`),
        apiGet<{ list: Library[] }>("/trigger-libraries"),
      ]);
      setData(section);
      setLibraries(catalog.list || []);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load triggers.");
    }
  }, [agentId]);

  useEffect(() => { void reload(); }, [reload]);

  async function assign() {
    if (!libraryId) return;
    try {
      await apiPost(`/trigger-libraries/${libraryId}/assign`, { agentId });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not bind library.");
    }
  }

  async function unbindSelected() {
    if (!libraryId) return;
    try {
      await apiPost(`/trigger-libraries/${libraryId}/unassign`, { agentId });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not unbind library.");
    }
  }

  async function copy() {
    if (!libraryId) return;
    try {
      await apiPost(`/trigger-libraries/${libraryId}/copy`, { agentId });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not copy library.");
    }
  }

  async function remove(id: number) {
    try {
      await apiPost(`/trigger-libraries/${id}/unassign`, { agentId });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not unbind library.");
    }
  }

  async function review(id: number) {
    try {
      await apiPost(`/trigger-libraries/${id}/review`, { agentId });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not mark review complete.");
    }
  }

  async function createOwn() {
    try {
      await apiPost(`/agent/${agentId}/triggers`, {
        name: ownName,
        phrases: [ownPhrase],
        matchingMethod: "exact",
        integration: "revel",
        commandName: "revel_show_ashely_video",
        arguments: {},
      });
      setOwnName("");
      setOwnPhrase("");
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not create trigger.");
    }
  }

  async function toggleOwned(id: number, enabled: boolean) {
    try {
      await apiPut(`/agent/${agentId}/triggers/${id}`, { enabled: !enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update trigger.");
    }
  }

  async function toggleAssignment(libraryId: number, enabled: boolean) {
    try {
      await apiPut(`/trigger-libraries/${libraryId}/assignments/${agentId}`, { enabled: !enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update library assignment.");
    }
  }

  async function toggleAssignedTrigger(libraryId: number, itemId: number, enabled: boolean) {
    try {
      await apiPut(`/agent/${agentId}/triggers/libraries/${libraryId}/items/${itemId}`, { enabled: !enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update assigned trigger.");
    }
  }

  async function test() {
    try {
      const payload = await apiPost<{ matched: boolean; command?: string; reason?: string; apiAccepted?: boolean; playerExecuted?: boolean | null }>(
        `/agent/${agentId}/triggers/test`,
        { utterance, agentId, dryRun: true },
      );
      setResult(`Match: ${payload.matched ? "yes" : "no"} · Command: ${payload.command || "—"} · API accepted: ${String(payload.apiAccepted)} · Player executed: ${String(payload.playerExecuted)} · ${payload.reason || ""}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Test failed.");
    }
  }

  return (
    <div className="space-y-3">
      {error && <p className="text-[12px] text-risk-urgent">{error}</p>}
      <div className="flex flex-col gap-2">
        <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">Trigger library</div>
        <select className="input" value={libraryId} onChange={(e) => setLibraryId(e.target.value)} aria-label="Trigger library">
          <option value="">Choose a master library</option>
          {libraries.map((library) => (
            <option key={library.id} value={library.id}>{library.name}</option>
          ))}
        </select>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-primary text-[12px]" onClick={() => void assign()} aria-label="Bind trigger library">Bind</button>
          <button type="button" className="btn-secondary text-[12px]" onClick={() => void unbindSelected()} aria-label="Unbind trigger library">Unbind</button>
          <button type="button" className="btn-secondary text-[12px]" onClick={() => void assign()}>Assign</button>
          <button type="button" className="btn-secondary text-[12px]" onClick={() => void copy()}>Copy</button>
        </div>
        <p className="text-[11px] text-slate-muted">
          Bind keeps a live association with the master library. Copy makes independent triggers for this agent.
        </p>
      </div>
      {data?.assigned.map((row) => (
        <div key={row.libraryId} className="rounded-card border border-slate-line/70 px-2.5 py-2">
          <div className="text-[13px] text-slate-deep">{row.name}</div>
          <div className="text-[11px] uppercase tracking-[0.12em] text-slate-muted">
            Assigned{row.enabled ? "" : " · disabled"}{row.pendingReview ? " · review required" : ""}
          </div>
          <div className="mt-1 flex gap-2">
            {row.pendingReview && <button type="button" className="btn-ghost text-[12px]" onClick={() => void review(row.libraryId)}>Review</button>}
            <button type="button" className="btn-ghost text-[12px]" onClick={() => void toggleAssignment(row.libraryId, row.enabled)}>{row.enabled ? "Disable library" : "Enable library"}</button>
            <button type="button" className="btn-ghost text-[12px]" onClick={() => void remove(row.libraryId)}>Unbind</button>
          </div>
          {(row.triggers || []).map((item) => (
            <div key={item.id} className="mt-2 flex items-center justify-between gap-2 border-t border-slate-line/50 pt-2">
              <div>
                <div className="text-[12px] text-slate-deep">{item.name}</div>
                <div className="text-[11px] text-slate-muted">{item.enabled ? "Enabled" : "Disabled"}</div>
              </div>
              <button
                type="button"
                className="btn-ghost text-[12px]"
                onClick={() => void toggleAssignedTrigger(row.libraryId, item.id, item.enabled)}
              >
                {item.enabled ? "Disable" : "Enable"}
              </button>
            </div>
          ))}
        </div>
      ))}
      {data?.owned.map((row) => (
        <div key={row.id} className="rounded-card border border-slate-line/70 px-2.5 py-2">
          <div className="text-[13px] text-slate-deep">{row.name}</div>
          <div className="text-[11px] uppercase tracking-[0.12em] text-slate-muted">
            {row.source === "copied" ? `Copied${row.sourceLibraryId ? ` from library ${row.sourceLibraryId}` : ""}` : "Agent-specific"}
          </div>
          <div className="mt-1 flex gap-2">
            <button type="button" className="btn-ghost text-[12px]" onClick={() => void toggleOwned(row.id, row.enabled)}>{row.enabled ? "Disable" : "Enable"}</button>
            <button type="button" className="btn-ghost text-[12px]" onClick={() => void apiDelete(`/agent/${agentId}/triggers/${row.id}`).then(reload)}>Delete</button>
          </div>
        </div>
      ))}
      <div className="space-y-2">
        <input className="input" placeholder="Agent-specific name" value={ownName} onChange={(e) => setOwnName(e.target.value)} />
        <input className="input" placeholder="Phrase" value={ownPhrase} onChange={(e) => setOwnPhrase(e.target.value)} />
        <button type="button" className="btn-secondary text-[12px]" onClick={() => void createOwn()}>Create agent trigger</button>
      </div>
      <div className="space-y-2">
        <input className="input" value={utterance} onChange={(e) => setUtterance(e.target.value)} aria-label="Simulated speech" />
        <button type="button" className="btn-secondary text-[12px]" onClick={() => void test()}>Dry-run test</button>
        {result && <p className="text-[12px] text-slate">{result}</p>}
      </div>
    </div>
  );
}
