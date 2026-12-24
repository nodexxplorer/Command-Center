"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface MemoryItem {
  id: number;
  title: string;
  source: string;
  source_type: string;
  created_at: string;
}

export default function BrainPage() {
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const [error, setError] = useState("");

  async function load() {
    try {
      const res = await apiFetch<{ memories: MemoryItem[] }>("/api/v1/dashboard/brain");
      setItems(res.memories);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load memories");
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function handleDelete(id: number) {
    await apiFetch(`/api/v1/dashboard/brain/${id}`, { method: "DELETE" });
    load();
  }

  return (
    <DashboardShell>
      <h1 className="page-title">Second Brain</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !items && <div className="state-box">Loading memories...</div>}
      {items && items.length === 0 && (
        <div className="state-box">No memories saved yet. Use /remember in Telegram.</div>
      )}
      {items && items.length > 0 && (
        <div className="list">
          {items.map((m) => (
            <div key={m.id} className="card row">
              <div>
                <div>{m.title}</div>
                <div className="muted">{m.source} · {m.source_type} · {m.created_at.slice(0, 10)}</div>
              </div>
              <button className="btn btn-danger" onClick={() => handleDelete(m.id)}>
                Delete
              </button>
            </div>
          ))}
        </div>
      )}
    </DashboardShell>
  );
}
