"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface ActivityData {
  approvals: {
    id: number;
    action: string;
    summary: string;
    exact_inputs: Record<string, unknown>;
    status: string;
    expires_at: string;
  }[];
  logs: {
    id: number;
    action: string;
    actor: string;
    decision: string;
    status: string;
    reason: string;
    dry_run: boolean;
    created_at: string;
  }[];
}

export default function ActivityPage() {
  const [data, setData] = useState<ActivityData | null>(null);
  const [error, setError] = useState("");

  async function load() {
    try {
      const res = await apiFetch<ActivityData>("/api/v1/dashboard/activity");
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load activity");
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function resolve(id: number, decision: "approve" | "reject") {
    await apiFetch(`/api/v1/dashboard/approvals/${id}/${decision}`, { method: "POST" });
    load();
  }

  return (
    <DashboardShell>
      <h1 className="page-title">Activity & Approvals</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading activity...</div>}
      {data && (
        <div className="list">
          <div className="card">
            <h2>Approvals ({data.approvals.length})</h2>
            {data.approvals.length === 0 ? (
              <p className="muted">No approval requests.</p>
            ) : (
              <div className="list">
                {data.approvals.map((a) => (
                  <div key={a.id} className="card">
                    <div className="row">
                      <strong>#{a.id} {a.action}</strong>
                      <span className="badge">{a.status}</span>
                    </div>
                    <p>{a.summary}</p>
                    <pre className="plain-pre">{JSON.stringify(a.exact_inputs, null, 2)}</pre>
                    {a.status === "pending" && (
                      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
                        <button className="btn btn-primary" onClick={() => resolve(a.id, "approve")}>
                          Approve
                        </button>
                        <button className="btn btn-danger" onClick={() => resolve(a.id, "reject")}>
                          Reject
                        </button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="card">
            <h2>Action Log ({data.logs.length})</h2>
            {data.logs.length === 0 ? (
              <p className="muted">No logged actions yet.</p>
            ) : (
              <div className="list">
                {data.logs.map((log) => (
                  <div key={log.id} className="row">
                    <div>
                      <strong>{log.action}</strong> <span className="muted">({log.actor})</span>
                      <div className="muted">{log.reason}</div>
                    </div>
                    <span className="badge">{log.decision}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </DashboardShell>
  );
}
