"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Plus, Search, Trash2, Zap } from "lucide-react";
import { apiDelete, apiGet, apiPost, apiPut, ApiError } from "@/lib/api";
import { classNames } from "@/lib/format";
import { AppShell, PageHeader } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";
import { RequireRoot } from "@/components/RequireRoot";
import { EmptyState } from "@/components/EmptyState";
import { Modal } from "@/components/Modal";

interface Trigger {
  id: number;
  name: string;
  description?: string | null;
  phrases: string[];
  matchingMethod: string;
  integration: string;
  commandName: string;
  arguments: Record<string, unknown>;
  agentId: string;
  deviceMac?: string | null;
  targetDisplay?: string | null;
  spokenResponse?: string | null;
  priority: number;
  cooldownSeconds: number;
  enabled: boolean;
}

interface TriggerList {
  list: Trigger[];
  total: number;
}

interface Meta {
  integrations: string[];
  matchingMethods: string[];
  commands: string[];
}

interface HistoryItem {
  id: number;
  createdAt?: string | null;
  triggerName?: string | null;
  source: string;
  target?: string | null;
  command?: string | null;
  matchingMethod?: string | null;
  result?: Record<string, unknown>;
  durationMs?: number | null;
}

interface TestResult {
  matched: boolean;
  matchingMethod?: string | null;
  target?: string | null;
  command?: string | null;
  arguments?: Record<string, unknown> | null;
  apiAccepted?: boolean;
  playerExecuted?: boolean | null;
  reason?: string | null;
  dryRun?: boolean;
  result?: Record<string, unknown> | null;
}

const EMPTY_FORM = {
  name: "",
  description: "",
  phrases: "",
  matchingMethod: "exact",
  integration: "revel",
  commandName: "revel_show_ashely_video",
  arguments: "{}",
  agentId: "",
  deviceMac: "",
  targetDisplay: "",
  spokenResponse: "",
  priority: 0,
  cooldownSeconds: 0,
  enabled: true,
};

function CommandTriggersView() {
  const [data, setData] = useState<TriggerList | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [integration, setIntegration] = useState("");
  const [agentId, setAgentId] = useState("");
  const [deviceMac, setDeviceMac] = useState("");
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<Trigger | null>(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [testUtterance, setTestUtterance] = useState("Display video zone");
  const [testDryRun, setTestDryRun] = useState(true);
  const [testResult, setTestResult] = useState<TestResult | null>(null);

  const reload = useCallback(async () => {
    const params = new URLSearchParams();
    if (query.trim()) params.set("q", query.trim());
    if (integration) params.set("integration", integration);
    if (agentId.trim()) params.set("agentId", agentId.trim());
    if (deviceMac.trim()) params.set("deviceMac", deviceMac.trim());
    const suffix = params.toString() ? `?${params.toString()}` : "";
    try {
      const [list, info, hist] = await Promise.all([
        apiGet<TriggerList>(`/admin/command-triggers${suffix}`),
        apiGet<Meta>("/admin/command-triggers/meta"),
        apiGet<{ list: HistoryItem[] }>("/admin/command-triggers/history?limit=20"),
      ]);
      setData(list);
      setMeta(info);
      setHistory(hist.list || []);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Failed to load command triggers.");
    } finally {
      setLoading(false);
    }
  }, [query, integration, agentId, deviceMac]);

  useEffect(() => {
    const t = setTimeout(() => { void reload(); }, 150);
    return () => clearTimeout(t);
  }, [reload]);

  function openCreate() {
    setEditing(null);
    setForm({ ...EMPTY_FORM, commandName: meta?.commands[0] || EMPTY_FORM.commandName });
    setEditorOpen(true);
  }

  function openEdit(trigger: Trigger) {
    setEditing(trigger);
    setForm({
      name: trigger.name,
      description: trigger.description || "",
      phrases: trigger.phrases.join("\n"),
      matchingMethod: trigger.matchingMethod,
      integration: trigger.integration,
      commandName: trigger.commandName,
      arguments: JSON.stringify(trigger.arguments || {}, null, 2),
      agentId: trigger.agentId,
      deviceMac: trigger.deviceMac || "",
      targetDisplay: trigger.targetDisplay || "",
      spokenResponse: trigger.spokenResponse || "",
      priority: trigger.priority,
      cooldownSeconds: trigger.cooldownSeconds,
      enabled: trigger.enabled,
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
      integration: form.integration,
      commandName: form.commandName,
      arguments: parsed,
      agentId: form.agentId,
      deviceMac: form.deviceMac || null,
      targetDisplay: form.targetDisplay || null,
      spokenResponse: form.spokenResponse || null,
      priority: Number(form.priority) || 0,
      cooldownSeconds: Number(form.cooldownSeconds) || 0,
      enabled: form.enabled,
    };
    try {
      if (editing) await apiPut(`/admin/command-triggers/${editing.id}`, body);
      else await apiPost("/admin/command-triggers", body);
      setEditorOpen(false);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not save trigger.");
    }
  }

  async function toggleEnabled(trigger: Trigger) {
    try {
      await apiPut(`/admin/command-triggers/${trigger.id}`, { enabled: !trigger.enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update status.");
    }
  }

  async function remove(trigger: Trigger) {
    try {
      await apiDelete(`/admin/command-triggers/${trigger.id}`);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not delete trigger.");
    }
  }

  async function runTest(trigger?: Trigger) {
    try {
      const result = await apiPost<TestResult>("/admin/command-triggers/test", {
        utterance: testUtterance,
        agentId: trigger?.agentId || agentId || data?.list[0]?.agentId,
        deviceMac: trigger?.deviceMac || deviceMac || null,
        dryRun: testDryRun,
        triggerId: trigger?.id,
      });
      setTestResult(result);
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Test failed.");
    }
  }

  const commands = useMemo(() => meta?.commands || [], [meta]);

  return (
    <>
      <PageHeader
        kicker="Administration"
        title="Command Triggers"
        subtitle="Map spoken phrases to approved Revel commands. Exact and keyword matches run before the normal Ashley conversation."
        actions={
          <button type="button" className="btn-primary" onClick={openCreate}>
            <Plus size={16} /> New Trigger
          </button>
        }
      />

      <section className="px-8 md:px-12 py-8 space-y-6">
        <div className="grid gap-3 md:grid-cols-4">
          <div className="relative">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-muted" />
            <input className="input pl-9" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search name or phrase" aria-label="Search triggers" />
          </div>
          <select className="input" value={integration} onChange={(e) => setIntegration(e.target.value)} aria-label="Filter by integration">
            <option value="">All integrations</option>
            {(meta?.integrations || ["revel"]).map((item) => (
              <option key={item} value={item}>{item}</option>
            ))}
          </select>
          <input className="input" value={agentId} onChange={(e) => setAgentId(e.target.value)} placeholder="Filter by agent id" aria-label="Filter by agent" />
          <input className="input" value={deviceMac} onChange={(e) => setDeviceMac(e.target.value)} placeholder="Filter by device MAC" aria-label="Filter by device" />
        </div>

        {error && (
          <div className="card p-6 border-risk-urgent/30 bg-risk-urgent/5 text-risk-urgent text-[14px]">{error}</div>
        )}

        <div className="card p-5 space-y-3">
          <div className="text-[12px] uppercase tracking-[0.12em] text-slate-muted">Simulated speech test</div>
          <div className="flex flex-col md:flex-row gap-3">
            <input className="input flex-1" value={testUtterance} onChange={(e) => setTestUtterance(e.target.value)} aria-label="Simulated speech" />
            <label className="flex items-center gap-2 text-[13px] text-slate">
              <input type="checkbox" checked={testDryRun} onChange={(e) => setTestDryRun(e.target.checked)} />
              Dry-run
            </label>
            <button type="button" className="btn-primary" onClick={() => void runTest()}>Test</button>
          </div>
          {testResult && (
            <div className="text-[13px] text-slate-deep space-y-1">
              <div>Match: {testResult.matched ? "yes" : "no"} · Method: {testResult.matchingMethod || "—"} · Target: {testResult.target || "—"}</div>
              <div>Command: {testResult.command || "—"} · Args: {JSON.stringify(testResult.arguments || {})}</div>
              <div>API accepted: {String(testResult.apiAccepted)} · Player executed: {String(testResult.playerExecuted)} · Reason: {testResult.reason || "—"}</div>
            </div>
          )}
        </div>

        {loading && !data && <div className="card p-8 skeleton h-72" />}

        {data && data.list.length === 0 && !loading && (
          <EmptyState icon={Zap} title="No command triggers yet" body="Create a trigger with phrases, an approved Revel command, and the assigned agent." />
        )}

        {data && data.list.length > 0 && (
          <div className="card overflow-hidden">
            <table className="hidden md:table w-full text-[14px]">
              <thead>
                <tr className="text-[11px] uppercase tracking-[0.12em] text-slate-muted bg-bone-soft border-b border-slate-line/70">
                  <th className="text-left font-medium px-5 py-3">Name</th>
                  <th className="text-left font-medium px-5 py-3">Method</th>
                  <th className="text-left font-medium px-5 py-3">Command</th>
                  <th className="text-left font-medium px-5 py-3">Agent</th>
                  <th className="text-left font-medium px-5 py-3">Status</th>
                  <th className="text-left font-medium px-5 py-3">Actions</th>
                </tr>
              </thead>
              <tbody>
                {data.list.map((trigger) => (
                  <tr key={trigger.id} className="border-b border-slate-line/50 last:border-b-0">
                    <td className="px-5 py-4">
                      <button type="button" className="text-left" onClick={() => openEdit(trigger)}>
                        <div className="text-slate-deep">{trigger.name}</div>
                        <div className="text-[12px] text-slate-muted">{trigger.phrases.join(" · ")}</div>
                      </button>
                    </td>
                    <td className="px-5 py-4">{trigger.matchingMethod}</td>
                    <td className="px-5 py-4 font-mono text-[12px]">{trigger.commandName}</td>
                    <td className="px-5 py-4 font-mono text-[12px]">{trigger.agentId}</td>
                    <td className="px-5 py-4">
                      <button
                        type="button"
                        onClick={() => void toggleEnabled(trigger)}
                        className={classNames(
                          "text-[11px] uppercase tracking-[0.12em] px-2 py-0.5 rounded-chip border",
                          trigger.enabled ? "bg-teal-tint border-teal/20 text-teal-deep" : "bg-bone-soft border-slate-line/70 text-slate-muted",
                        )}
                      >
                        {trigger.enabled ? "Enabled" : "Disabled"}
                      </button>
                    </td>
                    <td className="px-5 py-4">
                      <div className="flex gap-2">
                        <button type="button" className="btn-secondary" onClick={() => void runTest(trigger)}>Test</button>
                        <button type="button" className="btn-secondary" onClick={() => void remove(trigger)} aria-label={`Delete ${trigger.name}`}>
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="card overflow-hidden">
          <div className="px-5 py-3 text-[12px] uppercase tracking-[0.12em] text-slate-muted border-b border-slate-line/70">History</div>
          {history.length === 0 ? (
            <div className="px-5 py-4 text-[13px] text-slate-muted">No trigger history yet.</div>
          ) : (
            <ul className="divide-y divide-slate-line/50">
              {history.map((item) => (
                <li key={item.id} className="px-5 py-3 text-[13px] text-slate-deep">
                  {item.createdAt || "—"} · {item.triggerName || "—"} · {item.source} · {item.target || "—"} · {item.command || "—"} · {item.durationMs ?? "—"} ms
                  <div className="text-[12px] text-slate-muted">
                    API accepted: {String(item.result?.apiAccepted)} · Player executed: {String(item.result?.playerExecuted)} · {String(item.result?.reason || "")}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>

      <Modal open={editorOpen} title={editing ? "Edit trigger" : "New trigger"} onClose={() => setEditorOpen(false)}>
        <div className="space-y-3">
          <input className="input" placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <input className="input" placeholder="Description" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <textarea className="input min-h-24" placeholder="One phrase per line" value={form.phrases} onChange={(e) => setForm({ ...form, phrases: e.target.value })} />
          <select className="input" value={form.matchingMethod} onChange={(e) => setForm({ ...form, matchingMethod: e.target.value })}>
            {(meta?.matchingMethods || ["exact", "keyword", "ai_intent"]).map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <select className="input" value={form.integration} onChange={(e) => setForm({ ...form, integration: e.target.value })}>
            {(meta?.integrations || ["revel"]).map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <select className="input" value={form.commandName} onChange={(e) => setForm({ ...form, commandName: e.target.value })}>
            {commands.map((item) => <option key={item} value={item}>{item}</option>)}
          </select>
          <textarea className="input min-h-20 font-mono text-[12px]" value={form.arguments} onChange={(e) => setForm({ ...form, arguments: e.target.value })} />
          <input className="input" placeholder="Assigned agent id" value={form.agentId} onChange={(e) => setForm({ ...form, agentId: e.target.value })} />
          <input className="input" placeholder="Optional device MAC" value={form.deviceMac} onChange={(e) => setForm({ ...form, deviceMac: e.target.value })} />
          <input className="input" placeholder="Target display" value={form.targetDisplay} onChange={(e) => setForm({ ...form, targetDisplay: e.target.value })} />
          <input className="input" placeholder="Optional spoken response" value={form.spokenResponse} onChange={(e) => setForm({ ...form, spokenResponse: e.target.value })} />
          <div className="grid grid-cols-2 gap-3">
            <input className="input" type="number" value={form.priority} onChange={(e) => setForm({ ...form, priority: Number(e.target.value) })} />
            <input className="input" type="number" value={form.cooldownSeconds} onChange={(e) => setForm({ ...form, cooldownSeconds: Number(e.target.value) })} />
          </div>
          <label className="flex items-center gap-2 text-[13px]">
            <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
            Enabled
          </label>
          <div className="flex justify-end gap-2">
            <button type="button" className="btn-secondary" onClick={() => setEditorOpen(false)}>Cancel</button>
            <button type="button" className="btn-primary" onClick={() => void save()}>Save</button>
          </div>
        </div>
      </Modal>
    </>
  );
}

export default function CommandTriggersPage() {
  return (
    <RequireAuth>
      <RequireRoot>
        <AppShell>
          <CommandTriggersView />
        </AppShell>
      </RequireRoot>
    </RequireAuth>
  );
}
