"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { RequireAuth } from "@/components/RequireAuth";

export default function CommandTriggersRedirect() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/triggers");
  }, [router]);
  return (
    <RequireAuth>
      <AppShell>
        <div className="px-8 py-8 text-[14px] text-slate-muted">Trigger libraries moved to Triggers.</div>
      </AppShell>
    </RequireAuth>
  );
}
