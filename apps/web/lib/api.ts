// Empty means same-origin: the app and the API are served from one domain
// through the gateway, so requests use a relative "/api/..." path. Set
// NEXT_PUBLIC_API_URL only when the API lives on a different origin (e.g. running
// the frontend on its own during local development).
const API_URL = process.env.NEXT_PUBLIC_API_URL || "";

export class ApiError extends Error {
  status: number;
  retryAfter?: number;
  constructor(message: string, status: number, retryAfter?: number) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const isForm = options.body instanceof FormData;
  const response = await fetch(`${API_URL}/api${path}`, {
    ...options,
    credentials: "include",
    headers: {
      ...(isForm ? {} : { "Content-Type": "application/json" }),
      ...options.headers,
    },
  });
  // A deployment can gate a request by returning this header (e.g. a lapsed
  // subscription); follow it instead of surfacing the error to the caller.
  const redirectTo = response.headers.get("X-Redirect-To");
  if (redirectTo && typeof window !== "undefined" && window.location.pathname !== redirectTo) {
    window.location.assign(redirectTo);
    return new Promise<T>(() => {}); // never resolves; the page is navigating away
  }
  if (!response.ok) {
    let message = "No se pudo completar la solicitud. Revisa los datos e inténtalo nuevamente.";
    try {
      const data = await response.json();
      if (typeof data.detail === "string") {
        message = data.detail;
      } else if (data.detail && typeof data.detail === "object" && !Array.isArray(data.detail) && typeof data.detail.message === "string") {
        message = data.detail.message;
      } else if (Array.isArray(data.detail) && typeof data.detail[0]?.msg === "string") {
        message = `Revisa los campos del formulario: ${data.detail[0].msg}`;
      } else if (typeof data.message === "string") {
        message = data.message;
      }
    } catch {}
    throw new ApiError(message, response.status, Number(response.headers.get("Retry-After")) || undefined);
  }
  if (response.status === 204) return undefined as T;
  return response.json();
}

export function messageFrom(error: unknown): string {
  return error instanceof Error && error.message
    ? error.message
    : "No se pudo completar la solicitud. Inténtalo nuevamente.";
}
