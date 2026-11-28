"use client";

import { useEffect, useRef, useState } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import {
  AlertCircle,
  CheckCircle2,
  Loader2,
  Mail,
  RotateCcw,
  Send,
  Wrench,
  X,
} from "lucide-react";

import { ApprovalCard } from "@/components/ApprovalCard";
import type {
  ApprovalDecision,
  ChatMessage,
  PendingAction,
} from "@/lib/types";

export interface ActiveToolIndicator {
  id: string;
  name: string;
  status: "running" | "done";
}

interface ChatPanelProps {
  messages: ChatMessage[];
  isStreaming: boolean;
  activeTools: ActiveToolIndicator[];
  pendingAction: PendingAction | null;
  isResuming: boolean;
  errorBanner: string | null;
  onSendMessage: (message: string) => Promise<void>;
  onRetryMessage: (failedMsgId: string, text: string) => Promise<void>;
  onDismissFailedMessage: (failedMsgId: string) => void;
  onApprovalDecision: (
    decision: ApprovalDecision,
    editedArgs?: Record<string, unknown>,
    toolCallId?: string,
  ) => Promise<void>;
  onDismissError: () => void;
}

const TOOL_LABELS: Record<string, { running: string; done: string }> = {
  search_emails: {
    running: "Searching inbox…",
    done: "Searched inbox",
  },
  read_email: {
    running: "Reading email…",
    done: "Read email",
  },
  read_thread: {
    running: "Reading email thread…",
    done: "Read email thread",
  },
  create_draft: {
    running: "Creating draft…",
    done: "Created draft",
  },
  send_email: {
    running: "Sending email…",
    done: "Sent email",
  },
  archive_email: {
    running: "Archiving email…",
    done: "Archived email",
  },
};

function toolLabel(name: string, status: "running" | "done"): string {
  const mapped = TOOL_LABELS[name];
  if (mapped) {
    return mapped[status];
  }
  return status === "running" ? `Running ${name}…` : `Completed ${name}`;
}

const markdownComponents: Components = {
  p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
  ul: ({ children }) => (
    <ul className="mb-2 list-disc space-y-1 pl-5 last:mb-0">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="mb-2 list-decimal space-y-1 pl-5 last:mb-0">{children}</ol>
  ),
  li: ({ children }) => <li className="leading-relaxed">{children}</li>,
  strong: ({ children }) => (
    <strong className="font-semibold text-zinc-900 dark:text-zinc-50">
      {children}
    </strong>
  ),
  code: ({ children }) => (
    <code className="rounded bg-zinc-200/70 px-1.5 py-0.5 font-mono text-xs dark:bg-zinc-800">
      {children}
    </code>
  ),
  pre: ({ children }) => (
    <pre className="my-2 overflow-x-auto whitespace-pre-wrap break-words rounded-lg border border-zinc-800 bg-zinc-900 p-3 text-xs text-zinc-100 [color-scheme:dark] [&_code]:bg-transparent [&_code]:p-0 [&_code]:text-inherit">
      {children}
    </pre>
  ),
  blockquote: ({ children }) => (
    <blockquote className="my-2 border-l-2 border-zinc-300 pl-3 text-zinc-600 dark:border-zinc-700 dark:text-zinc-400">
      {children}
    </blockquote>
  ),
  a: ({ href, children }) => {
    const isSafe =
      typeof href === "string" &&
      (href.startsWith("https://") ||
        href.startsWith("http://") ||
        href.startsWith("mailto:"));
    if (!isSafe) {
      return <span>{children}</span>;
    }
    return (
      <a
        href={href}
        target="_blank"
        rel="noopener noreferrer"
        className="text-blue-600 underline hover:text-blue-700 dark:text-blue-400"
      >
        {children}
      </a>
    );
  },
};

export function ChatPanel({
  messages,
  isStreaming,
  activeTools,
  pendingAction,
  isResuming,
  errorBanner,
  onSendMessage,
  onRetryMessage,
  onDismissFailedMessage,
  onApprovalDecision,
  onDismissError,
}: ChatPanelProps) {
  const [input, setInput] = useState("");
  const bottomRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, activeTools, pendingAction, isStreaming]);

  const inputDisabled = isStreaming || isResuming || pendingAction !== null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = input.trim();
    if (!trimmed || inputDisabled) {
      return;
    }
    setInput("");
    await onSendMessage(trimmed);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void handleSubmit(e);
    }
  };

  const approvalKey = pendingAction
    ? pendingAction.tool_calls.map((tc) => tc.id).join(",")
    : "none";

  return (
    <div className="flex flex-1 flex-col overflow-hidden bg-white dark:bg-zinc-950">
      {errorBanner && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 border-b border-red-200 bg-red-50 px-4 py-2.5 text-sm text-red-800 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-200"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" />
            <span>{errorBanner}</span>
          </div>
          <button
            type="button"
            aria-label="Dismiss error"
            onClick={onDismissError}
            className="rounded p-1 hover:bg-red-100 dark:hover:bg-red-900/50"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      <div className="flex-1 overflow-y-auto px-4 py-6">
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-5">
          {messages.length === 0 && !isStreaming && !pendingAction && (
            <div className="my-12 rounded-2xl border border-dashed border-zinc-200 bg-zinc-50/70 p-8 text-center dark:border-zinc-800 dark:bg-zinc-900/40">
              <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-blue-600/10 text-blue-600 dark:bg-blue-500/20 dark:text-blue-400">
                <Mail className="h-5 w-5" />
              </div>
              <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-50">
                How can I help with your inbox?
              </h2>
              <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
                Try asking: &ldquo;Summarize my unread emails from the last 2
                days&rdquo; or &ldquo;Draft a reply to Alice.&rdquo;
              </p>
            </div>
          )}

          {messages.map((msg) => {
            const isUser = msg.role === "user";
            if (isUser) {
              return (
                <div
                  key={msg.id}
                  className="flex flex-col items-end gap-1.5"
                >
                  <div
                    className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed whitespace-pre-wrap ${
                      msg.error
                        ? "border-2 border-red-400/80 bg-blue-600/85 text-white dark:border-red-500/70"
                        : "bg-blue-600 text-white"
                    }`}
                  >
                    {msg.content}
                  </div>
                  {msg.error && (
                    <div className="flex max-w-[85%] flex-wrap items-center justify-end gap-2 text-xs text-red-600 dark:text-red-400">
                      <span className="inline-flex items-center gap-1">
                        <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                        <span>{msg.error}</span>
                      </span>
                      <button
                        type="button"
                        disabled={isStreaming || isResuming}
                        onClick={() =>
                          void onRetryMessage(msg.id, msg.content)
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-red-300 bg-white px-2 py-0.5 font-medium text-red-700 transition-colors hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-red-800 dark:bg-zinc-900 dark:text-red-300 dark:hover:bg-red-950/60"
                      >
                        <RotateCcw className="h-3 w-3" />
                        <span>Retry</span>
                      </button>
                      <button
                        type="button"
                        disabled={isStreaming || isResuming}
                        onClick={() => onDismissFailedMessage(msg.id)}
                        className="rounded-md px-1.5 py-0.5 font-medium text-zinc-500 transition-colors hover:text-zinc-800 disabled:cursor-not-allowed disabled:opacity-50 dark:text-zinc-400 dark:hover:text-zinc-200"
                      >
                        Dismiss
                      </button>
                    </div>
                  )}
                </div>
              );
            }

            return (
              <div key={msg.id} className="flex justify-start">
                <div className="max-w-[85%] rounded-2xl border border-zinc-200 bg-zinc-50 px-4 py-3 text-sm leading-relaxed text-zinc-900 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-100">
                  {msg.tool_calls.length > 0 && (
                    <div className="mb-2 flex flex-wrap gap-1.5">
                      {msg.tool_calls.map((tc, idx) => (
                        <span
                          key={`${msg.id}-tool-${idx}`}
                          className="inline-flex items-center gap-1 rounded-full border border-zinc-200 bg-white px-2.5 py-0.5 text-[11px] font-medium text-zinc-600 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-300"
                        >
                          <Wrench className="h-3 w-3 text-zinc-400" />
                          <span>{toolLabel(tc.name, "done")}</span>
                        </span>
                      ))}
                    </div>
                  )}

                  {msg.content ? (
                    <div className="text-sm leading-relaxed">
                      <ReactMarkdown components={markdownComponents}>
                        {msg.content}
                      </ReactMarkdown>
                    </div>
                  ) : (
                    <span className="text-xs italic text-zinc-500">
                      (Waiting for approval)
                    </span>
                  )}
                </div>
              </div>
            );
          })}

          {activeTools.length > 0 && (
            <div className="flex flex-col gap-1.5 self-start">
              {activeTools.map((tool) => (
                <div
                  key={tool.id}
                  className="inline-flex items-center gap-2 rounded-full border border-zinc-200 bg-zinc-50 px-3 py-1.5 text-xs font-medium text-zinc-700 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300"
                >
                  {tool.status === "running" ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-600" />
                  ) : (
                    <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                  )}
                  <span>{toolLabel(tool.name, tool.status)}</span>
                </div>
              ))}
            </div>
          )}

          {(isStreaming || isResuming) && activeTools.length === 0 && (
            <div className="inline-flex items-center gap-2 self-start rounded-full border border-zinc-200 bg-zinc-50 px-3 py-1.5 text-xs text-zinc-600 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin text-blue-600" />
              <span>Thinking…</span>
            </div>
          )}

          {pendingAction && (
            <ApprovalCard
              key={approvalKey}
              pendingAction={pendingAction}
              isSubmitting={isResuming}
              onDecision={onApprovalDecision}
            />
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      <div className="border-t border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-950">
        <form
          onSubmit={handleSubmit}
          className="mx-auto flex w-full max-w-3xl items-end gap-2"
        >
          <textarea
            rows={1}
            value={input}
            disabled={inputDisabled}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              pendingAction
                ? "Respond to the approval request above first"
                : "Ask about your emails…"
            }
            className="max-h-36 min-h-[44px] flex-1 resize-none rounded-xl border border-zinc-300 bg-white px-3.5 py-2.5 text-sm text-zinc-900 placeholder:text-zinc-400 focus:border-blue-500 focus:outline-none disabled:cursor-not-allowed disabled:bg-zinc-100 disabled:text-zinc-500 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100 dark:placeholder:text-zinc-500 dark:disabled:bg-zinc-800/70"
          />
          <button
            type="submit"
            disabled={inputDisabled || !input.trim()}
            aria-label="Send message"
            className="flex h-[44px] w-[44px] shrink-0 items-center justify-center rounded-xl bg-blue-600 text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <Send className="h-4 w-4" />
          </button>
        </form>
        {pendingAction && (
          <p className="mx-auto mt-1.5 max-w-3xl text-xs text-amber-700 dark:text-amber-400">
            Respond to the approval request above first before sending another
            message.
          </p>
        )}
      </div>
    </div>
  );
}
