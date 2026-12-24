const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000";

let cachedCsrfToken = "";

export function setCsrfToken(token: string) {
  cachedCsrfToken = token;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (cachedCsrfToken && init.method && init.method !== "GET") {
    headers["X-CSRF-Token"] = cachedCsrfToken;
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    credentials: "include",
    headers,
  });

  if (res.status === 401 && typeof window !== "undefined" && !path.includes("/login")) {
    window.location.href = "/login";
    throw new Error("Authentication required");
  }
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: `Request failed (${res.status})` }));
    throw new Error(err.detail || `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}
