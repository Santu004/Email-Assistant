"use client";

import Link from "next/link";
import { LogOut, Mail, MessageSquare, Plus, Trash2, UserX } from "lucide-react";

import type { ConversationSummary, UserMe } from "@/lib/types";

interface SidebarProps {
  user: UserMe;
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  deletingId: string | null;
  isDeletingAccount?: boolean;
  isBusy: boolean;
  onNewChat: () => void;
  onSelectConversation: (id: string) => void;
  onDeleteConversation: (id: string) => void;
  onLogout: () => void;
  onDeleteAccount: () => void;
}

export function Sidebar({
  user,
  conversations,
  activeConversationId,
  deletingId,
  isDeletingAccount = false,
  isBusy,
  onNewChat,
  onSelectConversation,
  onDeleteConversation,
  onLogout,
  onDeleteAccount,
}: SidebarProps) {
  return (
    <aside className="flex h-full w-72 shrink-0 flex-col border-r border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="flex items-center gap-2.5 border-b border-zinc-200 px-4 py-4 dark:border-zinc-800">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-blue-600 text-white">
          <Mail className="h-4 w-4" />
        </div>
        <div className="min-w-0">
          <h1 className="truncate text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            Email AI Agent
          </h1>
          <p className="truncate text-xs text-zinc-500 dark:text-zinc-400">
            Gmail Assistant
          </p>
        </div>
      </div>

      <div className="p-3">
        <button
          type="button"
          onClick={onNewChat}
          disabled={isBusy}
          className="flex w-full items-center justify-center gap-2 rounded-xl bg-blue-600 px-3 py-2.5 text-sm font-medium text-white transition-colors hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <Plus className="h-4 w-4" />
          <span>New Chat</span>
        </button>
      </div>

      <div className="flex-1 overflow-y-auto px-2 py-1">
        {conversations.length === 0 ? (
          <p className="px-3 py-6 text-center text-xs text-zinc-400 dark:text-zinc-500">
            No conversations yet. Ask about your inbox to begin.
          </p>
        ) : (
          <ul className="space-y-1">
            {conversations.map((conv) => {
              const isActive = conv.id === activeConversationId;
              const isDeleting = deletingId === conv.id;
              return (
                <li key={conv.id} className="group relative flex items-center">
                  <button
                    type="button"
                    onClick={() => onSelectConversation(conv.id)}
                    disabled={isBusy && !isActive}
                    className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 pr-9 text-left text-sm transition-colors ${
                      isActive
                        ? "bg-zinc-200/80 font-medium text-zinc-900 dark:bg-zinc-800 dark:text-zinc-50"
                        : "text-zinc-700 hover:bg-zinc-200/50 dark:text-zinc-300 dark:hover:bg-zinc-800/60"
                    }`}
                  >
                    <MessageSquare className="h-4 w-4 shrink-0 text-zinc-400" />
                    <span className="truncate">{conv.title || "New chat"}</span>
                  </button>

                  <button
                    type="button"
                    aria-label={`Delete conversation ${conv.title || "New chat"}`}
                    disabled={isDeleting || isBusy}
                    onClick={(e) => {
                      e.stopPropagation();
                      onDeleteConversation(conv.id);
                    }}
                    className="absolute right-2 rounded-lg p-1.5 text-zinc-400 opacity-0 transition-opacity hover:bg-zinc-300/60 hover:text-red-600 focus:opacity-100 group-hover:opacity-100 disabled:opacity-40 dark:hover:bg-zinc-700 dark:hover:text-red-400"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

      <div className="border-t border-zinc-200 p-3 dark:border-zinc-800">
        <div className="mb-2.5 px-1">
          <p className="truncate text-xs font-medium text-zinc-900 dark:text-zinc-100">
            {user.name || "Signed in"}
          </p>
          <p className="truncate text-xs text-zinc-500 dark:text-zinc-400">
            {user.email}
          </p>
        </div>
        <button
          type="button"
          onClick={onLogout}
          disabled={isDeletingAccount}
          className="flex w-full items-center justify-center gap-2 rounded-xl border border-zinc-200 bg-white px-3 py-2 text-xs font-medium text-zinc-700 transition-colors hover:bg-zinc-100 disabled:opacity-50 dark:border-zinc-700 dark:bg-zinc-800 dark:text-zinc-200 dark:hover:bg-zinc-700"
        >
          <LogOut className="h-3.5 w-3.5" />
          <span>Sign Out</span>
        </button>

        <div className="mt-2 flex items-center justify-between px-1 text-[11px] text-zinc-500 dark:text-zinc-400">
          <Link href="/privacy" className="hover:underline">
            Privacy Policy
          </Link>
          <button
            type="button"
            disabled={isDeletingAccount || isBusy}
            onClick={onDeleteAccount}
            className="inline-flex items-center gap-1 text-red-600 transition-colors hover:text-red-700 disabled:cursor-not-allowed disabled:opacity-50 dark:text-red-400 dark:hover:text-red-300"
          >
            <UserX className="h-3 w-3" />
            <span>{isDeletingAccount ? "Deleting…" : "Delete Account"}</span>
          </button>
        </div>
      </div>
    </aside>
  );
}
