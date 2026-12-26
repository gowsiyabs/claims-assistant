// Every call from the browser to the FastAPI backend goes through this file.

// Baked in when `next build` runs (Render sets NEXT_PUBLIC_API_URL).
// Locally it falls back to the backend started with `uvicorn`.
export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000").replace(/\/+$/, "");

export type Role = "user" | "assistant";

export interface ChatMessage {
  role: Role;
  content: string;
}

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function request<T>(path: string, policyholderId: string, init: RequestInit = {}): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      // Demo stand-in for real login: tells the backend who is signed in.
      "X-Policyholder-Id": policyholderId,
      ...init.headers,
    },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") detail = body.detail;
    } catch {
      // Response had no JSON body; keep the status text.
    }
    throw new ApiError(detail, res.status);
  }
  return res.json() as Promise<T>;
}

/** POST /chat: send one message. Leave threadId null to start a new conversation. */
export function sendMessage(policyholderId: string, message: string, threadId: string | null) {
  return request<{ thread_id: string; reply: string }>("/chat", policyholderId, {
    method: "POST",
    body: JSON.stringify({ message, thread_id: threadId }),
  });
}

/** GET /chat/{threadId}: the messages saved so far (from the backend's Postgres checkpointer). */
export function getHistory(policyholderId: string, threadId: string) {
  return request<{ thread_id: string; messages: ChatMessage[] }>(
    `/chat/${encodeURIComponent(threadId)}`,
    policyholderId,
  );
}

/** GET /health: is the backend up, and is it connected to the database? */
export async function getHealth(): Promise<{ status: string; database: boolean }> {
  const res = await fetch(`${API_URL}/health`);
  if (!res.ok) throw new ApiError(res.statusText, res.status);
  return res.json();
}
