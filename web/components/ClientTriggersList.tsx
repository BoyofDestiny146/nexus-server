"use client";

import { useEffect, useState } from "react";
import { apiGet } from "@/lib/api";

interface AgentTriggers {
  assigned: Array<{
    libraryId: number;
    name: string;
  }>;
}

export function ClientTriggersList({ agentId }: { agentId: string }) {
  const [libraries, setLibraries] = useState<Array<{ libraryId: number; name: string }> | null>(null);

  useEffect(() => {
    let cancelled = false;
    apiGet<AgentTriggers>(`/agent/${agentId}/triggers`)
      .then((section) => {
        if (cancelled) return;
        setLibraries(
          (section.assigned || [])
            .filter((row) => row.name)
            .map((row) => ({ libraryId: row.libraryId, name: row.name })),
        );
      })
      .catch(() => {
        if (!cancelled) setLibraries([]);
      });
    return () => {
      cancelled = true;
    };
  }, [agentId]);

  if (!libraries || libraries.length === 0) return null;

  return (
    <ul className="space-y-1">
      {libraries.map((library) => (
        <li key={library.libraryId} className="text-[13px] text-slate-deep">{library.name}</li>
      ))}
    </ul>
  );
}
