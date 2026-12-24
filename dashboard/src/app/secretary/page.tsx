"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface SecretaryData {
  reminders: { id: number; title: string; due_at: string; recurrence: string; status: string }[];
  events: { id: number; summary: string; start_at: string; end_at: string; status: string }[];
}

export default function SecretaryPage() {
  const [data, setData] = useState<SecretaryData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<SecretaryData>("/api/v1/dashboard/secretary")
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <DashboardShell>
      <h1 className="page-title">Secretary</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading schedule...</div>}
      {data && (
        <div className="list">
          <div className="card">
            <h2>Reminders ({data.reminders.length})</h2>
            {data.reminders.length === 0 ? (
              <p className="muted">No reminders yet.</p>
            ) : (
              <div className="list">
                {data.reminders.map((r) => (
                  <div key={r.id} className="row">
                    <div>
                      <div>{r.title}</div>
                      <div className="muted">{r.due_at} · {r.recurrence}</div>
                    </div>
                    <span className="badge">{r.status}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="card">
            <h2>Calendar Events ({data.events.length})</h2>
            {data.events.length === 0 ? (
              <p className="muted">No events created by the assistant yet.</p>
            ) : (
              <div className="list">
                {data.events.map((ev) => (
                  <div key={ev.id} className="row">
                    <div>
                      <div>{ev.summary}</div>
                      <div className="muted">{ev.start_at}</div>
                    </div>
                    <span className="badge">{ev.status}</span>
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
