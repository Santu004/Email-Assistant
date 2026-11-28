"use client";

import { useState } from "react";
import { Archive, Check, Pencil, Send, ShieldAlert, X } from "lucide-react";

import type { ApprovalDecision, PendingAction } from "@/lib/types";

interface ApprovalCardProps {
  pendingAction: PendingAction;
  isSubmitting: boolean;
  onDecision: (
    decision: ApprovalDecision,
    editedArgs?: Record<string, unknown>,
    toolCallId?: string,
  ) => Promise<void>;
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function ApprovalCard({
  pendingAction,
  isSubmitting,
  onDecision,
}: ApprovalCardProps) {
  const targetCall =
    pendingAction.tool_calls.find(
      (tc) => tc.name === "send_email" || tc.name === "archive_email",
    ) ?? pendingAction.tool_calls[0];

  const args = targetCall?.args ?? {};
  const isSend = targetCall?.name === "send_email";
  const isArchive = targetCall?.name === "archive_email";

  const [isEditing, setIsEditing] = useState(false);
  const [to, setTo] = useState(asString(args.to));
  const [cc, setCc] = useState(asString(args.cc));
  const [bcc, setBcc] = useState(asString(args.bcc));
  const [subject, setSubject] = useState(asString(args.subject));
  const [body, setBody] = useState(asString(args.body));
  const [validationError, setValidationError] = useState<string | null>(null);

  if (!targetCall) {
    return null;
  }

  const handleSaveEdit = async () => {
    if (!to.trim() || !subject.trim() || !body.trim()) {
      setValidationError("Recipient (To), Subject, and Body are required.");
      return;
    }
    setValidationError(null);

    const editedArgs: Record<string, unknown> = {
      to: to.trim(),
      subject: subject.trim(),
      body,
    };
    if (cc.trim()) {
      editedArgs.cc = cc.trim();
    }
    if (bcc.trim()) {
      editedArgs.bcc = bcc.trim();
    }
    if (typeof args.thread_id === "string" && args.thread_id) {
      editedArgs.thread_id = args.thread_id;
    }
    if (typeof args.in_reply_to === "string" && args.in_reply_to) {
      editedArgs.in_reply_to = args.in_reply_to;
    }
    if (typeof args.references === "string" && args.references) {
      editedArgs.references = args.references;
    }

    await onDecision("edit", editedArgs, targetCall.id);
  };

  return (
    <div className="rounded-2xl border-2 border-amber-300 bg-amber-50/70 p-4 shadow-sm dark:border-amber-700/80 dark:bg-amber-950/30">
      <div className="mb-3 flex items-center gap-2 text-amber-900 dark:text-amber-200">
        <ShieldAlert className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
        <span className="text-sm font-semibold">
          {isSend
            ? "Approval Required: Send Email"
            : isArchive
              ? "Approval Required: Archive Email"
              : `Approval Required: ${targetCall.name}`}
        </span>
      </div>

      {isSend ? (
        isEditing ? (
          <div className="space-y-3 rounded-xl border border-amber-200 bg-white p-3.5 text-sm dark:border-zinc-700 dark:bg-zinc-900">
            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                To
              </label>
              <input
                type="text"
                value={to}
                disabled={isSubmitting}
                onChange={(e) => setTo(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm text-zinc-900 focus:border-blue-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
              />
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="mb-1 block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                  CC (optional)
                </label>
                <input
                  type="text"
                  value={cc}
                  disabled={isSubmitting}
                  onChange={(e) => setCc(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm text-zinc-900 focus:border-blue-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                  BCC (optional)
                </label>
                <input
                  type="text"
                  value={bcc}
                  disabled={isSubmitting}
                  onChange={(e) => setBcc(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm text-zinc-900 focus:border-blue-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
                />
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                Subject
              </label>
              <input
                type="text"
                value={subject}
                disabled={isSubmitting}
                onChange={(e) => setSubject(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm text-zinc-900 focus:border-blue-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-600 dark:text-zinc-400">
                Body
              </label>
              <textarea
                rows={7}
                value={body}
                disabled={isSubmitting}
                onChange={(e) => setBody(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 focus:border-blue-500 focus:outline-none dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100"
              />
            </div>

            {validationError && (
              <p className="text-xs font-medium text-red-600 dark:text-red-400">
                {validationError}
              </p>
            )}
          </div>
        ) : (
          <div className="space-y-2 rounded-xl border border-amber-200 bg-white p-3.5 text-sm dark:border-zinc-700 dark:bg-zinc-900">
            <div className="flex gap-2">
              <span className="w-16 shrink-0 text-xs font-medium text-zinc-500 dark:text-zinc-400">
                To:
              </span>
              <span className="break-all text-zinc-900 dark:text-zinc-100">
                {asString(args.to)}
              </span>
            </div>
            {asString(args.cc) && (
              <div className="flex gap-2">
                <span className="w-16 shrink-0 text-xs font-medium text-zinc-500 dark:text-zinc-400">
                  CC:
                </span>
                <span className="break-all text-zinc-900 dark:text-zinc-100">
                  {asString(args.cc)}
                </span>
              </div>
            )}
            {asString(args.bcc) && (
              <div className="flex gap-2">
                <span className="w-16 shrink-0 text-xs font-medium text-zinc-500 dark:text-zinc-400">
                  BCC:
                </span>
                <span className="break-all text-zinc-900 dark:text-zinc-100">
                  {asString(args.bcc)}
                </span>
              </div>
            )}
            <div className="flex gap-2">
              <span className="w-16 shrink-0 text-xs font-medium text-zinc-500 dark:text-zinc-400">
                Subject:
              </span>
              <span className="font-medium text-zinc-900 dark:text-zinc-100">
                {asString(args.subject)}
              </span>
            </div>
            <div className="border-t border-zinc-100 pt-2 dark:border-zinc-800">
              <span className="mb-1 block text-xs font-medium text-zinc-500 dark:text-zinc-400">
                Body:
              </span>
              <div className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words rounded-lg bg-zinc-50 p-3 text-sm text-zinc-800 dark:bg-zinc-800/60 dark:text-zinc-100">
                {asString(args.body)}
              </div>
            </div>
          </div>
        )
      ) : isArchive ? (
        <div className="flex items-center gap-2.5 rounded-xl border border-amber-200 bg-white p-3.5 text-sm dark:border-zinc-700 dark:bg-zinc-900">
          <Archive className="h-4 w-4 shrink-0 text-zinc-500" />
          <div>
            <p className="text-zinc-900 dark:text-zinc-100">
              Remove <span className="font-mono text-xs">INBOX</span> label from
              message:
            </p>
            <p className="mt-0.5 font-mono text-xs text-zinc-600 dark:text-zinc-400">
              {asString(args.msg_id)}
            </p>
          </div>
        </div>
      ) : (
        <pre className="overflow-x-auto rounded-xl border border-amber-200 bg-white p-3 text-xs text-zinc-800 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-200">
          {JSON.stringify(args, null, 2)}
        </pre>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        {isEditing ? (
          <>
            <button
              type="button"
              disabled={isSubmitting}
              onClick={handleSaveEdit}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
              <span>{isSubmitting ? "Sending..." : "Save & Send"}</span>
            </button>
            <button
              type="button"
              disabled={isSubmitting}
              onClick={() => {
                setIsEditing(false);
                setValidationError(null);
              }}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 bg-white px-3.5 py-2 text-xs font-medium text-zinc-700 transition-colors hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700"
            >
              <span>Cancel Edit</span>
            </button>
          </>
        ) : (
          <>
            <button
              type="button"
              disabled={isSubmitting}
              onClick={() => onDecision("approve", undefined, targetCall.id)}
              className="inline-flex items-center gap-1.5 rounded-xl bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition-colors hover:bg-emerald-700 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" />
              <span>
                {isSubmitting
                  ? "Submitting..."
                  : isSend
                    ? "Approve & Send"
                    : "Approve"}
              </span>
            </button>

            {isSend && (
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => setIsEditing(true)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 bg-white px-3.5 py-2 text-xs font-medium text-zinc-800 transition-colors hover:bg-zinc-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-100 dark:hover:bg-zinc-700"
              >
                <Pencil className="h-3.5 w-3.5" />
                <span>Edit</span>
              </button>
            )}
          </>
        )}

        <button
          type="button"
          disabled={isSubmitting}
          onClick={() => onDecision("reject", undefined, targetCall.id)}
          className="inline-flex items-center gap-1.5 rounded-xl border border-red-200 bg-white px-3.5 py-2 text-xs font-semibold text-red-700 transition-colors hover:bg-red-50 disabled:cursor-not-allowed disabled:opacity-50 dark:border-red-900/70 dark:bg-zinc-900 dark:text-red-300 dark:hover:bg-red-950/50"
        >
          <X className="h-3.5 w-3.5" />
          <span>Reject</span>
        </button>
      </div>
    </div>
  );
}
