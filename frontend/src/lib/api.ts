import type { Conversation, ChatRequest, ResumeRequest, InterruptData, ChatMessage } from "./types";
import { clearToken, getToken } from "./auth";

export const BASE_URL = (process.env.NEXT_PUBLIC_API_BASE_URL || "/api").replace(/\/$/, "");

async function request(path: string, init: RequestInit = {}, token = getToken()) {
  const headers = new Headers(init.headers);
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(BASE_URL + path, {
    ...init, headers, cache: "no-store", redirect: "error",
  });
  if (response.ok) return response;
  if (response.status === 401 && token && getToken() === token) {
    clearToken();
    window.dispatchEvent(new Event("session-expired"));
  }
  const data = await response.json().catch(() => null);
  const detail = typeof data?.detail === "string" ? data.detail : "服务暂时不可用";
  const trace = response.headers.get("X-Request-Id");
  throw new Error(detail + (trace ? `（请求编号 ${trace}）` : ""));
}

export async function verifyToken(token: string) {
  return (await request("/auth/me", {}, token)).json();
}

async function stream(path: string, body: unknown, onChunk: (v: string) => void, signal?: AbortSignal) {
  const response = await request(path, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body), signal,
  });
  if (!response.body) throw new Error("未收到对话数据");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      onChunk(decoder.decode(value, { stream: true }));
    }
    onChunk(decoder.decode());
  } finally {
    reader.releaseLock();
  }
}

export function streamChat(body: ChatRequest, onChunk: (chunk: string) => void, signal?: AbortSignal) {
  return stream("/chat/stream", body, onChunk, signal);
}

export function resumeChat(body: ResumeRequest, onChunk: (chunk: string) => void, signal?: AbortSignal) {
  const { thread_id, ...decision } = body;
  return stream(`/chat/${encodeURIComponent(thread_id)}/resume`, decision, onChunk, signal);
}

export async function getChatState(id: string): Promise<{interrupt: InterruptData | null}> {
  return (await request(`/chat/${encodeURIComponent(id)}/state`)).json();
}

export async function getConversations(): Promise<Conversation[]> {
  return (await (await request("/history")).json()).conversations ?? [];
}

export async function getMessages(id: string): Promise<ChatMessage[]> {
  const data = await (await request(`/history/${encodeURIComponent(id)}/messages`)).json();
  return data.messages.map((msg: ChatMessage, i: number) => ({
    ...msg, id: msg.id || `msg-${i}`, timestamp: new Date(msg.timestamp).getTime(),
  }));
}

export async function deleteConversation(id: string) {
  await request(`/history/${encodeURIComponent(id)}`, { method: "DELETE" });
}

// Markdown 只能指定文件名，鉴权头始终发往配置的 API。
export function downloadName(url?: string) {
  const match = url?.match(/^(?:https?:\/\/(?:127\.0\.0\.1|localhost):8000)?\/api\/download\/([^/?#]+)$/);
  if (!match) return null;
  try {
    const name = decodeURIComponent(match[1]);
    return /^[\p{L}\p{N}_-][\p{L}\p{N}_ .-]{0,127}$/u.test(name) ? name : null;
  } catch {
    return null;
  }
}

export async function download(name: string, signal?: AbortSignal) {
  return (await request(`/download/${encodeURIComponent(name)}`, { signal })).blob();
}


export interface ApprovalRecord {
  created_at: string;
  trace_id: string;
  actions: { tool: string; order: string | number; decision: string; execution?: string }[];
}

export async function getApprovals(id: string, signal: AbortSignal): Promise<ApprovalRecord[]> {
  const response = await request("/history/" + encodeURIComponent(id) + "/approvals", { signal });
  return (await response.json()).records;
}


export interface ReviewTask {
  _id: string;
  owner: string;
  next_role: string;
  created_at: string;
  actions: NonNullable<InterruptData["actions"]>;
}

export async function getReviews(): Promise<ReviewTask[]> {
  return (await request("/reviews")).json();
}

export async function voteReview(task: ReviewTask, decision: "approve" | "reject") {
  await request("/reviews/" + encodeURIComponent(task._id), {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ role: task.next_role, decision }),
  });
}
