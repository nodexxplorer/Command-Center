"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface EmailData {
  messages: {
    id: number;
    sender: string;
    subject: string;
    category: string;
    summary: string;
    is_replied: boolean;
  }[];
  drafts: {
    id: number;
    recipient: string;
    subject: string;
    body: string;
    status: string;
  }[];
}

export default function EmailPage() {
  const [data, setData] = useState<EmailData | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<EmailData>("/api/v1/dashboard/email")
      .then(setData)
      .catch((e) => setError(e.message));
  }, []);

  return (
    <DashboardShell>
      <h1 className="page-title">Email</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading email triage...</div>}
      {data && (
        <div className="list">
          <div className="card">
            <h2>Triage ({data.messages.length})</h2>
            {data.messages.length === 0 ? (
              <p className="muted">No synced email summaries yet.</p>
            ) : (
              <div className="list">
                {data.messages.map((m) => (
                  <div key={m.id}>
                    <div className="row">
                      <strong>{m.subject}</strong>
                      <span className="badge">{m.category}</span>
                    </div>
                    <div className="muted">{m.sender}</div>
                    {/* Plain text only — never rendered as HTML */}
                    <p>{m.summary}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
          <div className="card">
            <h2>Drafts ({data.drafts.length})</h2>
            {data.drafts.length === 0 ? (
              <p className="muted">No reply drafts waiting.</p>
            ) : (
              <div className="list">
                {data.drafts.map((d) => (
                  <div key={d.id}>
                    <div className="row">
                      <strong>{d.subject}</strong>
                      <span className="badge">{d.status}</span>
                    </div>
                    <div className="muted">To: {d.recipient}</div>
                    <pre className="plain-pre">{d.body}</pre>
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
