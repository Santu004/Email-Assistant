import type {
  ChatRequest,
  ConversationDetail,
  ConversationListResponse,
  ResumeRequest,
  SSEEvent,
  UserMe,
} from "./types";

export const API_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

async function extractErrorDetail(res: Response): Promise<string> {
  let detail = res.statusText || `HTTP ${res.status}`;
  try {
    const data = (await res.json()) as { detail?: unknown };
    if (typeof data?.detail === "string" && data.detail.trim()) {
      detail = data.detail;
    }
  } catch {
    // Ignore non-JSON error responses
  }
  return detail;
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_URL}${path}`, {
    credentials: "include",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...init?.headers,
    },
  });

  if (!res.ok) {
    throw new ApiError(res.status, await extractErrorDetail(res));
  }

  return (await res.json()) as T;
}

export function getMe(): Promise<UserMe> {
  return requestJson<UserMe>("/auth/me", { method: "GET" });
}

export function logout(): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>("/auth/logout", { method: "POST" });
}

export function deleteAccount(): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>("/auth/account", { method: "DELETE" });
}

export function listConversations(): Promise<ConversationListResponse> {
  return requestJson<ConversationListResponse>("/conversations", {
    method: "GET",
  });
}

export function getConversation(id: string): Promise<ConversationDetail> {
  return requestJson<ConversationDetail>(
    `/conversations/${encodeURIComponent(id)}`,
    { method: "GET" },
  );
}

export function deleteConversation(id: string): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>(
    `/conversations/${encodeURIComponent(id)}`,
    { method: "DELETE" },
  );
}

function parseSseFrame(rawFrame: string): SSEEvent | null {
  if (!rawFrame.trim()) {
    return null;
  }

  let eventName = "";
  const dataLines: string[] = [];

  for (const line of rawFrame.split("\n")) {
    if (line.startsWith(":")) {
      continue;
    }
    if (line.startsWith("event:")) {
      eventName = line.slice(6).trim();
    } else if (line.startsWith("data:")) {
      dataLines.push(line.slice(5).trimStart());
    }
  }

  if (!eventName || dataLines.length === 0) {
    return null;
  }

  const data = JSON.parse(dataLines.join("\n")) as unknown;
  return { event: eventName, data } as SSEEvent;
}

async function streamPostSse(
  path: string,
  payload: unknown,
  onEvent: (event: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
    signal,
  });

  if (!res.ok) {
    throw new ApiError(res.status, await extractErrorDetail(res));
  }

  if (!res.body) {
    throw new ApiError(500, "Empty SSE stream from server");
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (value) {
        buffer = (buffer + decoder.decode(value, { stream: true })).replace(
          /\r\n/g,
          "\n",
        );

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const parsed = parseSseFrame(frame);
          if (parsed) {
            onEvent(parsed);
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
      if (done) {
        break;
      }
    }

    buffer = (buffer + decoder.decode()).replace(/\r\n/g, "\n");
    if (buffer.trim()) {
      for (const frame of buffer.split("\n\n")) {
        const parsed = parseSseFrame(frame);
        if (parsed) {
          onEvent(parsed);
        }
      }
    }
  } finally {
    reader.releaseLock();
  }
}

export function streamChat(
  req: ChatRequest,
  onEvent: (event: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return streamPostSse("/chat", req, onEvent, signal);
}

export function streamResume(
  req: ResumeRequest,
  onEvent: (event: SSEEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  return streamPostSse("/chat/resume", req, onEvent, signal);
}
