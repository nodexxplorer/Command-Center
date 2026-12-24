"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface ProjectsData {
  projects: { id: number; name: string; status: string; priority: string; progress_pct: number }[];
  milestones: { id: number; project_id: number; title: string; status: string; target_date: string | null }[];
  open_tasks: { id: number; project_id: number | null; title: string; priority: string }[];
}

export default function ProjectsPage() {
  const [data, setData] = useState<ProjectsData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<ProjectsData>("/api/v1/dashboard/projects")
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <DashboardShell>
      <h1 className="page-title">Projects</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading projects...</div>}
      {data && data.projects.length === 0 && (
        <div className="state-box">No projects synced yet. Run /sync in Telegram.</div>
      )}
      {data && data.projects.length > 0 && (
        <div className="grid">
          {data.projects.map((p) => (
            <div className="card" key={p.id}>
              <div className="row">
                <h3>{p.name}</h3>
                <span className="badge">{p.progress_pct.toFixed(0)}%</span>
              </div>
              <p className="muted">Priority: {p.priority} · Status: {p.status}</p>
            </div>
          ))}
        </div>
      )}
      {data && (
        <div className="card">
          <h2>Open Tasks ({data.open_tasks.length})</h2>
          {data.open_tasks.length === 0 ? (
            <p className="muted">No open tasks.</p>
          ) : (
            <div className="list">
              {data.open_tasks.map((t) => (
                <div key={t.id} className="row">
                  <span>#{t.id} {t.title}</span>
                  <span className="badge">{t.priority}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </DashboardShell>
  );
}
