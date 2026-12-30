"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPut, ApiError, getCurrentUser } from "@/lib/api";

interface PortalConfiguration {
  agentId: string;
  authorization: { enabled: boolean; authorizedAt: string | null };
  verifiedAssociation: {
    companionId: string;
    accountId: string;
    clientId: string;
    source: string;
    verifiedAt: string | null;
  } | null;
  mappingReason: string | null;
  temporaryAssociation: { companionId: string; expiresAt: string | null } | null;
  assignedPortalLibraries: Array<{ libraryId: number; name: string; enabled: boolean; triggerCount: number }>;
  integration: {
    globalExecuteEnabled: boolean;
    individualAuthorizationEnabled: boolean;
    urlConfigured: boolean;
    portalInformationUrl: string | null;
    secretConfigured: boolean;
    stagingUrl: boolean;
    livePostReady: boolean;
  };
}

export function AgentPortalPanel({ agentId }: { agentId: string }) {
  const [data, setData] = useState<PortalConfiguration | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [isRoot, setIsRoot] = useState(false);

  useEffect(() => {
    setIsRoot(getCurrentUser()?.role === "root");
  }, []);

  const reload = useCallback(async () => {
    try {
      const payload = await apiGet<PortalConfiguration>(`/agent/${agentId}/portal-configuration`);
      setData(payload);
      setError(null);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not load Portal configuration.");
    }
  }, [agentId]);

  useEffect(() => { if (isRoot) void reload(); }, [isRoot, reload]);

  async function setAuthorized(enabled: boolean) {
    setBusy(true);
    try {
      await apiPut(`/agent/${agentId}/portal-authorization`, { enabled });
      await reload();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not update Portal authorization.");
    } finally {
      setBusy(false);
    }
  }

  if (!isRoot) {
    return (
      <p className="text-[12px] text-slate-muted">
        Portal information authorization is restricted to the root administrator.
      </p>
    );
  }

  return (
    <div className="space-y-3">
      {error && <p className="text-[12px] text-risk-urgent">{error}</p>}
      <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
        Portal information
      </div>
      <p className="text-[12px] text-slate-muted">
        Normal operation uses the verified BridgingCare association. Binding a Trigger Library does not authorize retrieval. Temporary synthetic associations are not saved as resident maps.
      </p>
      <dl className="grid grid-cols-1 gap-2 text-[12px]">
        <div>
          <dt className="text-slate-muted">Authorization</dt>
          <dd className="text-slate-deep">{data?.authorization.enabled ? "Authorized" : "Not authorized"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Verified association</dt>
          <dd className="text-slate-deep">
            {data?.verifiedAssociation
              ? `${data.verifiedAssociation.companionId} · account ${data.verifiedAssociation.accountId} · client ${data.verifiedAssociation.clientId}`
              : data?.mappingReason || "No verified association"}
          </dd>
        </div>
        <div>
          <dt className="text-slate-muted">Global live execution</dt>
          <dd className="text-slate-deep">{data?.integration.globalExecuteEnabled ? "On" : "Off"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Portal URL</dt>
          <dd className="text-slate-deep">{data?.integration.urlConfigured ? data.integration.portalInformationUrl : "Not configured"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Portal secret</dt>
          <dd className="text-slate-deep">{data?.integration.secretConfigured ? "Configured" : "Not configured"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Live POST ready</dt>
          <dd className="text-slate-deep">{data?.integration.livePostReady ? "Yes" : "No"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Assigned Portal libraries</dt>
          <dd className="text-slate-deep">
            {data?.assignedPortalLibraries.length
              ? data.assignedPortalLibraries.map((row) => `${row.name}${row.enabled ? "" : " (disabled)"}`).join(", ")
              : "None"}
          </dd>
        </div>
        {data?.temporaryAssociation && (
          <div>
            <dt className="text-slate-muted">Temporary association</dt>
            <dd className="text-slate-deep">
              {data.temporaryAssociation.companionId} is temporary and is not the resident map.
            </dd>
          </div>
        )}
      </dl>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="btn-primary text-[12px]"
          disabled={busy || Boolean(data?.authorization.enabled)}
          onClick={() => void setAuthorized(true)}
        >
          Authorize Portal information retrieval
        </button>
        <button
          type="button"
          className="btn-secondary text-[12px]"
          disabled={busy || !data?.authorization.enabled}
          onClick={() => void setAuthorized(false)}
        >
          Revoke Portal information authorization
        </button>
      </div>
    </div>
  );
}
