/** API client. The access token lives in memory only; the refresh token is an HttpOnly cookie scripts cannot read. */

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
  }
}

const BASE = "/api/v1";
let accessToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onSessionEnd: () => void = () => {};

export const setAccessToken = (token: string | null) => {
  accessToken = token;
};
export const setSessionEndHandler = (handler: () => void) => {
  onSessionEnd = handler;
};

async function send(method: string, path: string, body: unknown, signal?: AbortSignal): Promise<Response> {
  const headers: Record<string, string> = {};
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  const file = body instanceof FormData; // the browser sets the content type of uploads itself
  if (body !== undefined && !file) headers["Content-Type"] = "application/json";
  try {
    return await fetch(BASE + path, {
      method,
      headers,
      body: file ? body : body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new ApiError(0, "network", "Cannot reach the server. Check that it is running.");
  }
}

async function toError(r: Response): Promise<ApiError> {
  const error = (await r.json().catch(() => null))?.error;
  // Vite's proxy answers 5xx with no JSON body when the backend is down
  const fallback = r.status >= 500 ? "The server is not responding. Try again shortly." : "The request failed.";
  return new ApiError(r.status, error?.code ?? "unknown", error?.message ?? fallback, error?.fields);
}

/** Ask for a new access token. Calls made at the same time share one request, because a refresh token works once. */
export function refreshSession(): Promise<boolean> {
  refreshing ??= (async () => {
    const r = await send("POST", "/auth/refresh", undefined);
    if (r.status === 401) return false;
    if (!r.ok) throw await toError(r);
    accessToken = (await r.json()).access_token;
    return true;
  })().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

export async function api<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const usedToken = accessToken;
  let r = await send(method, path, body, signal);
  if (r.status === 401 && usedToken) {
    const renewed = accessToken !== usedToken || (await refreshSession());
    if (renewed) r = await send(method, path, body, signal);
    if (r.status === 401) {
      accessToken = null;
      onSessionEnd();
    }
  }
  if (!r.ok) throw await toError(r);
  return (r.status === 204 ? undefined : await r.json()) as T;
}
