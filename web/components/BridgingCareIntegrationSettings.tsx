"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPut, ApiError, getCurrentUser } from "@/lib/api";

interface BridgingCareIntegration {
  administratorEnabled: boolean;
  environmentInterlockEnabled: boolean;
  runtimeEnabled: boolean;
  connectionStatus: string;
  urlConfigured: boolean;
  portalInformationUrl: string | null;
  credentialConfigured: boolean;
  livePostReady: boolean;
  authorizedAgentCount: number;
  updatedAt: string | null;
  updatedBy: string | null;
}

export function BridgingCareIntegrationSettings() {
  const [data, setData] = useState<BridgingCareIntegration | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [isRoot, setIsRoot] = useState(false);

  useEffect(() => {
    setIsRoot(getCurrentUser()?.role === "root");
  }, []);

  const reload = useCallback(async () => {
    try {
      const payload = await apiGet<BridgingCareIntegration>("/settings/bridgingcare-portal-execution");
      setData(payload);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load BridgingCare integration.");
    }
  }, []);

  useEffect(() => { if (isRoot) void reload(); }, [isRoot, reload]);

  async function setEnabled(enabled: boolean) {
    setBusy(true);
    try {
      const payload = await apiPut<BridgingCareIntegration>(
        "/settings/bridgingcare-portal-execution",
        { enabled },
      );
      setData(payload);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update Portal execution.");
    } finally {
      setBusy(false);
    }
  }

  if (!isRoot) {
    return (
      <div className="card p-7 md:col-span-2">
        <h2 className="display-3 text-slate-deep">BridgingCare Integration</h2>
        <p className="mt-2 text-[13.5px] text-slate-muted leading-relaxed">
          Global Portal execution is restricted to the root administrator.
        </p>
      </div>
    );
  }

  return (
    <div className="card p-7 md:col-span-2">
      <h2 className="display-3 text-slate-deep">BridgingCare Integration</h2>
      <p className="mt-2 text-[13.5px] text-slate-muted leading-relaxed">
        Portal Information Execution is the administrator runtime control. The deployment environment setting remains a safety interlock. Enabling this control does not authorize any Agent.
      </p>
      {error && <p className="mt-3 text-[12px] text-risk-urgent">{error}</p>}
      <dl className="mt-6 grid grid-cols-1 sm:grid-cols-2 gap-y-5 text-[13px]">
        <Field label="Portal Information Execution" value={data?.administratorEnabled ? "On" : "Off"} />
        <Field label="Runtime execution" value={data?.runtimeEnabled ? "On" : "Off"} />
        <Field label="Deployment interlock" value={data?.environmentInterlockEnabled ? "On" : "Off"} />
        <Field label="BridgingCare connection" value={data?.connectionStatus || "Incomplete"} />
        <Field label="API credential" value={data?.credentialConfigured ? "Configured" : "Not configured"} />
        <Field label="Live POST ready" value={data?.livePostReady ? "Yes" : "No"} />
        <Field label="Authorized Agents" value={String(data?.authorizedAgentCount ?? 0)} />
        <Field label="Last modified" value={data?.updatedAt || "Never"} />
        <Field label="Administrator" value={data?.updatedBy || "None"} />
      </dl>
      <div className="mt-6 flex flex-wrap gap-2">
        <button
          type="button"
          className="btn-primary text-[12px]"
          disabled={busy || !!data?.administratorEnabled}
          onClick={() => void setEnabled(true)}
        >
          Turn Portal Information Execution On
        </button>
        <button
          type="button"
          className="btn-secondary text-[12px]"
          disabled={busy || !data?.administratorEnabled}
          onClick={() => void setEnabled(false)}
        >
          Turn Portal Information Execution Off
        </button>
      </div>
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[10px] uppercase tracking-[0.14em] text-slate-muted mb-1">{label}</dt>
      <dd className="text-slate-deep font-mono text-[12px]">{value}</dd>
    </div>
  );
}
