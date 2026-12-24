"use client";

import { useEffect, useState } from "react";
import DashboardShell from "@/components/DashboardShell";
import { apiFetch } from "@/lib/api";

interface SettingsData {
  kill_switch_enabled: boolean;
  dry_run_mode: boolean;
  pause_reason: string;
  integrations: { provider: string; status: string; enabled: boolean; last_error: string }[];
  usage: { module: string; input_tokens: number; output_tokens: number; estimated_cost_usd: number }[];
}

export default function SettingsPage() {
  const [data, setData] = useState<SettingsData | null>(null);
  const [error, setError] = useState("");

  async function load() {
    try {
      const res = await apiFetch<SettingsData>("/api/v1/dashboard/settings");
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed to load settings");
    }
  }

  useEffect(() => {
    load();
  }, []);

  async function toggleKillSwitch() {
    if (!data) return;
    await apiFetch("/api/v1/dashboard/settings", {
      method: "PATCH",
      body: JSON.stringify({
        kill_switch_enabled: !data.kill_switch_enabled,
        pause_reason: !data.kill_switch_enabled ? "Paused from dashboard" : "",
      }),
    });
    load();
  }

  async function toggleDryRun() {
    if (!data) return;
    await apiFetch("/api/v1/dashboard/settings", {
      method: "PATCH",
      body: JSON.stringify({ dry_run_mode: !data.dry_run_mode }),
    });
    load();
  }

  return (
    <DashboardShell>
      <h1 className="page-title">Settings</h1>
      {error && <div className="state-box">{error}</div>}
      {!error && !data && <div className="state-box">Loading settings...</div>}
      {data && (
        <div className="list">
          <div className="card">
            <h2>Controls</h2>
            <div className="row" style={{ marginBottom: 12 }}>
              <div>
                <strong>Kill Switch</strong>
                <div className="muted">Pauses all scheduled and queued actions immediately.</div>
              </div>
              <button
                className={`btn ${data.kill_switch_enabled ? "btn-primary" : "btn-danger"}`}
                onClick={toggleKillSwitch}
              >
                {data.kill_switch_enabled ? "Resume Everything" : "Pause Everything"}
              </button>
            </div>
            <div className="row">
              <div>
                <strong>Dry-Run Mode</strong>
                <div className="muted">When ON, writes are proposed and logged only.</div>
              </div>
              <button className="btn" onClick={toggleDryRun}>
                {data.dry_run_mode ? "ON (click to disable)" : "OFF (click to enable)"}
              </button>
            </div>
          </div>

          <div className="card">
            <h2>Connections</h2>
            {data.integrations.length === 0 ? (
              <p className="muted">No integrations recorded yet.</p>
            ) : (
              <div className="list">
                {data.integrations.map((i) => (
                  <div key={i.provider} className="row">
                    <span>{i.provider}</span>
                    <span className="badge">{i.status}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <h2>Gemini Usage by Module</h2>
            {data.usage.length === 0 ? (
              <p className="muted">No Gemini usage recorded yet.</p>
            ) : (
              <div className="list">
                {data.usage.map((u) => (
                  <div key={u.module} className="row">
                    <span>{u.module}</span>
                    <span className="muted">
                      {u.input_tokens} in / {u.output_tokens} out · ${u.estimated_cost_usd.toFixed(6)}
                    </span>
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
