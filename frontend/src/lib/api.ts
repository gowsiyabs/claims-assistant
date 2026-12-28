// Every call from the browser to the FastAPI backend goes through this file.

// Baked in when `next build` runs (Render sets NEXT_PUBLIC_API_URL).
// Locally it falls back to the backend started with `uvicorn`.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

export type Role = "user" | "assistant";

export interface ChatMessage {
  role: Role;
  content: string;
}

export interface PolicySummary {
  policy_number: string;
  property_address: string;
  form_code: string;
  form_name: string;
  status: string;
}

/** GET /me: the signed-in account. */
export interface Me {
  username: string;
  role: string;
  policyholder_id: string | null;
  first_name: string;
  last_name: string;
  policies: PolicySummary[];
}

export interface SecurityQuestion {
  id: string;
  text: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface RegisterBody {
  policy_number: string;
  last_name: string;
  date_of_birth: string; // YYYY-MM-DD
  zip_code: string;
  username: string;
  password: string;
  security_question_1: string;
  security_answer_1: string;
  security_question_2: string;
  security_answer_2: string;
}

export interface ResetPasswordBody {
  username: string;
  last_name: string;
  date_of_birth: string;
  security_answer_1: string;
  security_answer_2: string;
  new_password: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

// Called when the API says a token is no longer valid (expired, or the
// password was reset), so the app can sign out. Set by AuthProvider.
let onUnauthorized: (() => void) | null = null;
export function setUnauthorizedHandler(handler: (() => void) | null) {
  onUnauthorized = handler;
}

// FastAPI sends a string for our own errors and a list for form validation.
function errorDetail(body: unknown, fallback: string): string {
  if (!body || typeof body !== "object" || !("detail" in body)) return fallback;
  const detail = (body as { detail: unknown }).detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = String(first.loc?.at(-1) ?? "").replace(/_/g, " ");
    return field ? `${field}: ${first.msg}` : (first.msg ?? fallback);
  }
  return fallback;
}

async function request<T>(path: string, init: RequestInit & { token?: string } = {}): Promise<T> {
  const { token, ...rest } = init;
  const res = await fetch(`${API_URL}${path}`, {
    ...rest,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...rest.headers,
    },
  });
  if (!res.ok) {
    let body: unknown = null;
    try {
      body = await res.json();
    } catch {
      // Response had no JSON body; keep the status text.
    }
    if (res.status === 401 && token) onUnauthorized?.();
    throw new ApiError(errorDetail(body, res.statusText), res.status);
  }
  return res.json() as Promise<T>;
}

const post = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });

// --- Sign in -------------------------------------------------------------

export const getSecurityQuestions = () => request<SecurityQuestion[]>("/auth/security-questions");

export const register = (body: RegisterBody) => request<TokenResponse>("/auth/register", post(body));

export const login = (username: string, password: string) =>
  request<TokenResponse>("/auth/login", post({ username, password }));

/** The two security questions this username chose at sign-up. */
export const getResetQuestions = (username: string) =>
  request<SecurityQuestion[]>("/auth/forgot-password/questions", post({ username }));

export const resetPassword = (body: ResetPasswordBody) =>
  request<{ message: string }>("/auth/reset-password", post(body));

export const getMe = (token: string) => request<Me>("/me", { token });

// --- Chat ----------------------------------------------------------------

/** POST /chat: send one message. Leave threadId null to start a new conversation. */
export function sendMessage(token: string, message: string, threadId: string | null) {
  return request<{ thread_id: string; reply: string }>("/chat", {
    token,
    ...post({ message, thread_id: threadId }),
  });
}

/** GET /chat/{threadId}: the messages saved so far (from the backend's Postgres checkpointer). */
export function getHistory(token: string, threadId: string) {
  return request<{ thread_id: string; messages: ChatMessage[] }>(`/chat/${encodeURIComponent(threadId)}`, { token });
}

/** GET /health: is the backend up, and is it connected to the database? */
export async function getHealth(): Promise<{ status: string; database: boolean }> {
  const res = await fetch(`${API_URL}/health`);
  if (!res.ok) throw new ApiError(res.statusText, res.status);
  return res.json();
}
