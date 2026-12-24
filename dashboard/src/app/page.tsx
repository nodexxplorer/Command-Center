"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface OverviewData {
  system: { kill_switch_enabled: boolean; dry_run_mode: boolean; pause_reason: string };
  overdue_count: number;
  due_today_count: number;
  due_today: { id: number; title: string; priority: string }[];
  overdue: { id: number; title: string; priority: string }[];
  pending_approvals_count: number;
  failures: { provider: string; error: string }[];
}

export default function OverviewPage() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<OverviewData>("/api/v1/dashboard/overview")
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <DashboardShell>
      <h1 className="page-title">Overview</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading overview...</div>}
      {data && (
        <>
          <div className="grid">
            <div className="card">
              <h3>Status</h3>
              <span className={`badge ${data.system.kill_switch_enabled ? "badge-danger" : "badge-success"}`}>
                {data.system.kill_switch_enabled ? "PAUSED" : "ACTIVE"}
              </span>
              <p className="muted" style={{ marginTop: 8 }}>
                Dry-run mode: {data.system.dry_run_mode ? "ON" : "OFF"}
              </p>
            </div>
            <div className="card">
              <h3>Due Today</h3>
              <div style={{ fontSize: 28, fontWeight: 700 }}>{data.due_today_count}</div>
            </div>
            <div className="card">
              <h3>Overdue</h3>
              <div style={{ fontSize: 28, fontWeight: 700 }}>{data.overdue_count}</div>
            </div>
            <div className="card">
              <h3>Pending Approvals</h3>
              <div style={{ fontSize: 28, fontWeight: 700 }}>{data.pending_approvals_count}</div>
            </div>
          </div>

          <div className="card" style={{ marginBottom: 16 }}>
            <h2>Failures</h2>
            {data.failures.length === 0 ? (
              <p className="muted">No integration errors.</p>
            ) : (
              <div className="list">
                {data.failures.map((f) => (
                  <div key={f.provider}>
                    <span className="badge badge-danger">{f.provider}</span> {f.error}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <h2>Today & Overdue</h2>
            {data.overdue.length === 0 && data.due_today.length === 0 ? (
              <p className="muted">Nothing due right now.</p>
            ) : (
              <div className="list">
                {data.overdue.map((t) => (
                  <div key={`o-${t.id}`} className="row">
                    <span>#{t.id} {t.title}</span>
                    <span className="badge badge-danger">overdue</span>
                  </div>
                ))}
                {data.due_today.map((t) => (
                  <div key={`d-${t.id}`} className="row">
                    <span>#{t.id} {t.title}</span>
                    <span className="badge badge-warning">today</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}
    </DashboardShell>
  );
}
