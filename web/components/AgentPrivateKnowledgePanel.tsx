"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPut, ApiError, getCurrentUser } from "@/lib/api";

interface AuthorizationView {
  agentKey: string;
  agentKind: string;
  assigned: boolean;
  clientId: string | null;
  enabled: boolean;
  companionAvailableCount: number;
  library: {
    clientId: string;
    enabled: boolean;
    compilationEnabled: boolean;
    awaitingReview: number;
  } | null;
}

export function AgentPrivateKnowledgePanel({
  kind,
  deviceId,
  agentId,
}: {
  kind: "solid" | "virtual";
  deviceId?: string;
  agentId?: string;
}) {
  const [isAdmin, setIsAdmin] = useState(false);
  const [data, setData] = useState<AuthorizationView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const path = kind === "solid"
    ? `/device/${deviceId}/private-knowledge-authorization`
    : `/agent/${agentId}/private-knowledge-authorization`;

  useEffect(() => {
    const role = getCurrentUser()?.role;
    setIsAdmin(role === "admin" || role === "root");
  }, []);

  const reload = useCallback(async () => {
    const payload = await apiGet<AuthorizationView>(path);
    setData(payload);
    setError(null);
  }, [path]);

  useEffect(() => {
    if (!isAdmin) return;
    if (kind === "solid" && !deviceId) return;
    if (kind === "virtual" && !agentId) return;
    void reload().catch((e) => {
      setError(e instanceof ApiError ? e.message : "Could not load private knowledge authorization.");
    });
  }, [agentId, deviceId, isAdmin, kind, reload]);

  async function setEnabled(enabled: boolean) {
    setBusy(true);
    try {
      await apiPut(path, { enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update private knowledge authorization.");
    } finally {
      setBusy(false);
    }
  }

  if (!isAdmin) return null;

  return (
    <div className="space-y-3" data-testid={`${kind}-private-knowledge-authorization`}>
      <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
        Private Client Knowledge
      </div>
      {error && <p className="text-[12px] text-risk-urgent">{error}</p>}
      <p className="text-[12px] text-slate-muted">
        Use Private Client Knowledge: {data?.enabled ? "On" : "Off"}
      </p>
      <dl className="grid grid-cols-1 gap-2 text-[12px]">
        <div>
          <dt className="text-slate-muted">Assigned client library</dt>
          <dd className="text-slate-deep">
            {data?.assigned && data.clientId
              ? `${data.clientId}${data.library?.enabled ? "" : " (library off)"}`
              : "Unassigned Agents cannot use private client knowledge"}
          </dd>
        </div>
        <div>
          <dt className="text-slate-muted">Companion-visible entries</dt>
          <dd className="text-slate-deep">{data?.companionAvailableCount ?? 0}</dd>
        </div>
      </dl>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="btn-primary text-[12px]"
          disabled={busy || !data?.assigned || Boolean(data?.enabled)}
          onClick={() => void setEnabled(true)}
        >
          On
        </button>
        <button
          type="button"
          className="btn-secondary text-[12px]"
          disabled={busy || !data?.enabled}
          onClick={() => void setEnabled(false)}
        >
          Off
        </button>
      </div>
    </div>
  );
}
