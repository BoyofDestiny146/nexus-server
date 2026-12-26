"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Plus, Trash2 } from "lucide-react";
import { apiDelete, apiGet, apiPost, apiPut, ApiError } from "@/lib/api";
import { parseTriggerLibraryId } from "@/lib/triggerLibraryPath";
import { formatTriggerArguments } from "@/lib/triggerCommandArgs";
import { AppShell, PageHeader } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { Modal } from "@/components/Modal";

interface TriggerItem {
  id: number;
  name: string;
  description?: string | null;
  phrases: string[];
  matchingMethod: string;
  commandName: string;
  arguments: Record<string, unknown>;
  spokenResponse?: string | null;
  priority: number;
  cooldownSeconds: number;
  enabled: boolean;
}

interface LibraryDetail {
  id: number;
  name: string;
  description?: string | null;
  enabled: boolean;
  revision: number;
  assignedAgents: Array<{ agentId: string; agentName: string; pendingReview: boolean }>;
  triggers: TriggerItem[];
  history?: Array<{ action: string; agentId?: string | null; createdAt?: string | null }>;
}

interface Meta {
  commands: string[];
  matchingMethods: string[];
}

const EMPTY = {
  name: "",
  description: "",
  phrases: "",
  matchingMethod: "exact",
  commandName: "revel_show_ashely_video",
  arguments: formatTriggerArguments("revel_show_ashely_video"),
  spokenResponse: "",
  priority: 0,
  cooldownSeconds: 0,
  enabled: true,
};

export default function TriggerLibraryClient() {
  return (
    <RequireAuth>
      <AppShell>
        <LibraryView />
      </AppShell>
    </RequireAuth>
  );
}

function LibraryView() {
  const params = useParams<{ id: string }>();
  const [id, setId] = useState<string | null>(null);
  const [library, setLibrary] = useState<LibraryDetail | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<TriggerItem | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [testUtterance, setTestUtterance] = useState("Display video zone");
  const [testAgent, setTestAgent] = useState("");
  const [testResult, setTestResult] = useState<string | null>(null);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const fromUrl = parseTriggerLibraryId(window.location.pathname, window.location.search);
    const nextId = fromUrl ?? (params?.id && params.id !== "_" ? params.id : null);
    setId(nextId);
    if (!nextId) setError("Library id is missing.");
  }, [params?.id]);

  const reload = useCallback(async () => {
    if (!id || id === "_") return;
    try {
      const [detail, info] = await Promise.all([
        apiGet<LibraryDetail>(`/trigger-libraries/${id}`),
        apiGet<Meta>("/trigger-libraries/meta"),
      ]);
      setLibrary(detail);
      setMeta(info);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load library.");
    }
  }, [id]);

  useEffect(() => { void reload(); }, [reload]);

  function openCreate() {
    const commandName = meta?.commands[0] || EMPTY.commandName;
    setEditing(null);
    setForm({ ...EMPTY, commandName, arguments: formatTriggerArguments(commandName) });
    setEditorOpen(true);
  }

  function changeCommand(commandName: string) {
    setForm({ ...form, commandName, arguments: formatTriggerArguments(commandName) });
  }

  function openEdit(item: TriggerItem) {
    setEditing(item);
    setForm({
      name: item.name,
      description: item.description || "",
      phrases: item.phrases.join("\n"),
      matchingMethod: item.matchingMethod,
      commandName: item.commandName,
      arguments: JSON.stringify(item.arguments || {}, null, 2),
      spokenResponse: item.spokenResponse || "",
      priority: item.priority,
      cooldownSeconds: item.cooldownSeconds,
      enabled: item.enabled,
    });
    setEditorOpen(true);
  }

  async function save() {
    let parsed: Record<string, unknown> = {};
    try {
      parsed = JSON.parse(form.arguments || "{}");
    } catch {
      setError("Arguments must be valid JSON.");
      return;
    }
    const body = {
      name: form.name,
      description: form.description || null,
      phrases: form.phrases.split("\n").map((p) => p.trim()).filter(Boolean),
      matchingMethod: form.matchingMethod,
      integration: "revel",
      commandName: form.commandName,
      arguments: parsed,
      spokenResponse: form.spokenResponse || null,
      priority: Number(form.priority) || 0,
      cooldownSeconds: Number(form.cooldownSeconds) || 0,
      enabled: form.enabled,
    };
    try {
      if (editing) await apiPut(`/trigger-libraries/${id}/triggers/${editing.id}`, body);
      else await apiPost(`/trigger-libraries/${id}/triggers`, body);
      setEditorOpen(false);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save trigger.");
    }
  }

  async function runTest() {
    if (!testAgent) {
      setError("Assign this library to an agent, then test against that agent.");
      return;
    }
    try {
      const result = await apiPost<{ matched: boolean; matchingMethod?: string; command?: string; apiAccepted?: boolean; playerExecuted?: boolean | null; reason?: string }>(
        `/agent/${testAgent}/triggers/test`,
        { utterance: testUtterance, agentId: testAgent, dryRun: true },
      );
      setTestResult(`Match: ${result.matched ? "yes" : "no"} · Method: ${result.matchingMethod || "—"} · Command: ${result.command || "—"} · API accepted: ${String(result.apiAccepted)} · Player executed: ${String(result.playerExecuted)} · ${result.reason || ""}`);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Test failed.");
    }
  }

  return (
    <>
      <PageHeader
        kicker="Library"
        title={library?.name || "Trigger library"}
        subtitle="Master triggers stay in this library. Assign keeps a live association. Copy makes independent agent-owned triggers."
        actions={<Link href="/triggers" className="btn-ghost text-[12px]">← Triggers</Link>}
      />
      <section className="px-8 md:px-12 py-8 space-y-6">
        {error && <div className="card p-6 border-risk-urgent/30 bg-risk-urgent/5 text-risk-urgent text-[14px]">{error}</div>}
        {!library && !error && (
          <div className="card p-8 text-[13px] text-slate-muted">Loading library…</div>
        )}
        {library && (
          <>
            <div className="card p-5">
              <div className="text-[12px] uppercase tracking-[0.12em] text-slate-muted">Assigned agents</div>
              {library.assignedAgents.length === 0 ? (
                <p className="mt-2 text-[13px] text-slate-muted">No agents use this library yet. Assign it from the agent Triggers section.</p>
              ) : (
                <ul className="mt-2 space-y-1 text-[13px]">
                  {library.assignedAgents.map((agent) => (
                    <li key={agent.agentId}>
                      {agent.agentName} {agent.pendingReview ? "· review required" : ""}
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="flex justify-between items-center">
              <div className="kicker">Triggers</div>
              <button type="button" className="btn-primary" onClick={openCreate}><Plus size={16} /> Add trigger</button>
            </div>
            <div className="card overflow-hidden">
              {library.triggers.length === 0 ? (
                <div className="px-5 py-4 text-[13px] text-slate-muted">No triggers in this library.</div>
              ) : (
                <ul className="divide-y divide-slate-line/50">
                  {library.triggers.map((item) => (
                    <li key={item.id} className="px-5 py-3 flex items-center justify-between gap-3">
                      <button type="button" className="text-left" onClick={() => openEdit(item)}>
                        <div className="text-slate-deep">{item.name}</div>
                        <div className="text-[12px] text-slate-muted">{item.phrases.join(" · ")} · {item.commandName}</div>
                      </button>
                      <button type="button" className="btn-ghost" onClick={() => void apiDelete(`/trigger-libraries/${id}/triggers/${item.id}`).then(reload)} aria-label={`Delete ${item.name}`}>
                        <Trash2 size={14} />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="card p-5 space-y-3">
              <div className="text-[12px] uppercase tracking-[0.12em] text-slate-muted">Simulated speech test</div>
              <input className="input" value={testUtterance} onChange={(e) => setTestUtterance(e.target.value)} aria-label="Simulated speech" />
              <input className="input" value={testAgent} onChange={(e) => setTestAgent(e.target.value)} placeholder="Agent id to test" />
              <button type="button" className="btn-primary" onClick={() => void runTest()}>Dry-run test</button>
              {testResult && <p className="text-[13px] text-slate-deep">{testResult}</p>}
            </div>
          </>
        )}
      </section>

      <Modal open={editorOpen} title={editing ? "Edit trigger" : "New trigger"} onClose={() => setEditorOpen(false)}>
        <div className="space-y-3">
          <input className="input" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <textarea className="input min-h-24" placeholder="One phrase per line" value={form.phrases} onChange={(e) => setForm({ ...form, phrases: e.target.value })} />
          <select className="input" value={form.matchingMethod} onChange={(e) => setForm({ ...form, matchingMethod: e.target.value })}>
            {(meta?.matchingMethods || ["exact", "keyword", "ai_intent"]).map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <select className="input" value={form.commandName} onChange={(e) => changeCommand(e.target.value)} aria-label="Command">
            {(meta?.commands || []).map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <textarea className="input min-h-20 font-mono text-[12px]" value={form.arguments} onChange={(e) => setForm({ ...form, arguments: e.target.value })} aria-label="Arguments JSON" />
          <input className="input" placeholder="Optional spoken response" value={form.spokenResponse} onChange={(e) => setForm({ ...form, spokenResponse: e.target.value })} />
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary" onClick={() => setEditorOpen(false)}>Cancel</button>
            <button type="button" className="btn-primary" onClick={() => void save()}>Save</button>
          </div>
        </div>
      </Modal>
    </>
  );
}
