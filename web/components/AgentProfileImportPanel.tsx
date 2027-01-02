"use client";

import { useCallback, useEffect, useState } from "react";
import { apiGet, ApiError, getCurrentUser } from "@/lib/api";

interface AssociationView {
  nexusClientId?: string;
  companionId?: string;
  accountId?: string;
  clientId?: string;
  verifiedAt?: string | null;
}

interface ProfileImportView {
  clientAssociation: AssociationView | null;
  associationStatus?: string;
  importStatus: string;
  importedRevision: number | null;
  lastSynchronization: string | null;
  firstEncounterStatus: string;
}

function labelStatus(value: string | null | undefined): string {
  const raw = (value || "").replace(/_/g, " ").trim();
  if (!raw) return "Unknown";
  return raw.replace(/\b\w/g, (char) => char.toUpperCase());
}

export function AgentProfileImportPanel({
  kind,
  deviceId,
  agentId,
}: {
  kind: "solid" | "virtual";
  deviceId?: string;
  agentId?: string;
}) {
  const [isAdmin, setIsAdmin] = useState(false);
  const [data, setData] = useState<ProfileImportView | null>(null);
  const [error, setError] = useState<string | null>(null);

  const path = kind === "solid"
    ? `/device/${deviceId}/profile-import-status`
    : `/agent/${agentId}/profile-import-status`;

  useEffect(() => {
    const role = getCurrentUser()?.role;
    setIsAdmin(role === "admin" || role === "root");
  }, []);

  const reload = useCallback(async () => {
    const payload = await apiGet<ProfileImportView>(path);
    setData(payload);
    setError(null);
  }, [path]);

  useEffect(() => {
    if (!isAdmin) return;
    if (kind === "solid" && !deviceId) return;
    if (kind === "virtual" && !agentId) return;
    void reload().catch((e) => {
      setError(e instanceof ApiError ? e.message : "Could not load profile import status.");
    });
  }, [agentId, deviceId, isAdmin, kind, reload]);

  if (!isAdmin) return null;

  const association = data?.clientAssociation;
  const associationText = association
    ? `${association.companionId || "companion"} · client ${association.nexusClientId || ""}`.trim()
    : data?.associationStatus === "unassigned"
      ? "Unassigned"
      : "No verified BridgingCare association";

  return (
    <div className="space-y-3" data-testid={`${kind}-profile-import-status`}>
      <div className="text-[10px] uppercase tracking-[0.12em] text-slate-muted font-medium">
        Profile Import & First Encounter
      </div>
      {error && <p className="text-[12px] text-risk-urgent">{error}</p>}
      <dl className="grid grid-cols-1 gap-2 text-[12px]">
        <div>
          <dt className="text-slate-muted">Client association</dt>
          <dd className="text-slate-deep">{associationText}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Profile import status</dt>
          <dd className="text-slate-deep">{labelStatus(data?.importStatus)}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Imported revision</dt>
          <dd className="text-slate-deep">{data?.importedRevision ?? "None"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">Last synchronization</dt>
          <dd className="text-slate-deep">{data?.lastSynchronization || "None"}</dd>
        </div>
        <div>
          <dt className="text-slate-muted">First Encounter status</dt>
          <dd className="text-slate-deep">{labelStatus(data?.firstEncounterStatus || "pending")}</dd>
        </div>
      </dl>
    </div>
  );
}
