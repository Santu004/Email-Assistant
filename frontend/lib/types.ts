export interface UserMe {
  email: string;
  name: string;
  needs_reauth: boolean;
}

export interface ConversationSummary {
  id: string;
  title: string;
  created_at: string | null;
}

export interface ConversationListResponse {
  conversations: ConversationSummary[];
}

export interface ToolLogEntry {
  name: string;
  result: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  tool_calls: ToolLogEntry[];
  created_at: string | null;
  error?: string;
}

export interface PendingToolCall {
  id: string;
  name: string;
  args: Record<string, unknown>;
}

export interface PendingAction {
  tool_calls: PendingToolCall[];
}

export interface ConversationDetail {
  id: string;
  title: string;
  created_at: string | null;
  messages: ChatMessage[];
  pending_action: PendingAction | null;
}

export type ApprovalDecision = "approve" | "edit" | "reject";

export interface ChatRequest {
  conversation_id: string | null;
  message: string;
}

export interface ResumeRequest {
  conversation_id: string;
  decision: ApprovalDecision;
  edited_args?: Record<string, unknown> | null;
  tool_call_id?: string | null;
}

export type SSEEvent =
  | { event: "conversation"; data: { id: string; title: string } }
  | {
      event: "tool_call";
      data: { id: string; name: string; args: Record<string, unknown> };
    }
  | { event: "tool_result"; data: { name: string } }
  | { event: "message"; data: { text: string } }
  | { event: "pending_action"; data: { tool_calls: PendingToolCall[] } }
  | { event: "error"; data: { message: string } }
  | { event: "done"; data: Record<string, never> };
