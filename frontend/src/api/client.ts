/**
 * Typed client for the FastAPI backend.
 *
 * Auth model: the browser holds only an HttpOnly session cookie (sent
 * automatically; JavaScript can't read it). State-changing requests also
 * send the CSRF token from `/api/me` in the `X-CSRF-Token` header.
 */

import { SSEParser } from "./sse";

export interface Me {
  email: string;
  csrf_token: string;
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export type ChatEvent =
  | { kind: "tool_start"; name: string }
  | { kind: "tool_end"; name: string; ok: boolean }
  | { kind: "reply"; text: string }
  | { kind: "error"; message: string };

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

const FRIENDLY_ERRORS: Record<number, string> = {
  401: "You've been signed out. Please sign in again.",
  403: "Your session is out of date. Please reload the page.",
  409: "Still working on your previous message.",
  422: "That message couldn't be sent (it may be too long).",
  429: "You're sending messages too quickly. Please wait a minute.",
};

async function call(path: string, init: RequestInit = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, { credentials: "same-origin", ...init });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection.");
  }
  if (!response.ok) {
    throw new ApiError(
      response.status,
      FRIENDLY_ERRORS[response.status] ?? "Something went wrong. Please try again.",
    );
  }
  return response;
}

function csrfHeaders(csrf: string, extra: Record<string, string> = {}) {
  return { "X-CSRF-Token": csrf, ...extra };
}

/** The signed-in user, or `null` if not signed in. */
export async function getMe(): Promise<Me | null> {
  try {
    return (await (await call("/api/me")).json()) as Me;
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}

export async function getConversation(): Promise<ChatMessage[]> {
  const body = (await (await call("/api/conversation")).json()) as { messages: ChatMessage[] };
  return body.messages;
}

export async function clearConversation(csrf: string): Promise<void> {
  await call("/api/conversation", { method: "DELETE", headers: csrfHeaders(csrf) });
}

export async function logout(csrf: string): Promise<void> {
  await call("/auth/logout", { method: "POST", headers: csrfHeaders(csrf) });
}

/**
 * Send one message and stream back progress and the reply.
 * `onEvent` is called for every event as it arrives.
 */
export async function sendMessage(
  message: string,
  csrf: string,
  onEvent: (event: ChatEvent) => void,
): Promise<void> {
  const response = await call("/api/chat", {
    method: "POST",
    headers: csrfHeaders(csrf, { "Content-Type": "application/json" }),
    body: JSON.stringify({ message }),
  });
  if (!response.body) throw new ApiError(0, "The server sent an empty response.");

  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  const parser = new SSEParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    for (const { event, data } of parser.feed(value)) {
      const d = (data ?? {}) as Record<string, unknown>;
      if (event === "tool_start") onEvent({ kind: "tool_start", name: String(d.name) });
      else if (event === "tool_end") onEvent({ kind: "tool_end", name: String(d.name), ok: Boolean(d.ok) });
      else if (event === "reply") onEvent({ kind: "reply", text: String(d.text ?? "") });
      else if (event === "error") onEvent({ kind: "error", message: String(d.message ?? "Something went wrong.") });
    }
  }
}
