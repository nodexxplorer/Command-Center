"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { apiFetch, setCsrfToken } from "@/lib/api";

const NAV_ITEMS = [
  { href: "/", label: "Overview" },
  { href: "/projects", label: "Projects" },
  { href: "/secretary", label: "Secretary" },
  { href: "/brain", label: "Second Brain" },
  { href: "/email", label: "Email" },
  { href: "/activity", label: "Activity" },
  { href: "/settings", label: "Settings" },
];

export default function DashboardShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    apiFetch<{ csrf_token: string }>("/api/v1/dashboard/me")
      .then((data) => {
        setCsrfToken(data.csrf_token);
        setReady(true);
      })
      .catch(() => {
        router.replace("/login");
      });
  }, [router]);

  async function handleLogout() {
    await apiFetch("/api/v1/dashboard/logout", { method: "POST" }).catch(() => {});
    router.replace("/login");
  }

  if (!ready) {
    return (
      <div className="login-wrap">
        <div className="muted">Checking session...</div>
      </div>
    );
  }

  return (
    <div className="shell">
      <nav className="nav">
        <div className="nav-brand">Command Center</div>
        {NAV_ITEMS.map((item) => (
          <Link
            key={item.href}
            href={item.href}
            className={`nav-link ${pathname === item.href ? "active" : ""}`}
          >
            {item.label}
          </Link>
        ))}
        <button className="btn" onClick={handleLogout} style={{ marginTop: "auto" }}>
          Sign out
        </button>
      </nav>
      <main className="main">{children}</main>
    </div>
  );
}
