"use client";

import { Suspense, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { Menu, X } from "lucide-react";

import { ChatPanel, type ActiveToolIndicator } from "@/components/ChatPanel";
import { ReconnectBanner } from "@/components/ReconnectBanner";
import { Sidebar } from "@/components/Sidebar";
import {
  ApiError,
  deleteAccount,
  deleteConversation,
  getConversation,
  getMe,
  listConversations,
  logout,
  streamChat,
  streamResume,
} from "@/lib/api";
import type {
  ApprovalDecision,
  ChatMessage,
  ConversationSummary,
  PendingAction,
  UserMe,
} from "@/lib/types";

function DashboardContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const initialConvRef = useRef(searchParams.get("c"));

  const [loading, setLoading] = useState(true);
  const [user, setUser] = useState<UserMe | null>(null);
  const [needsReauthOverride, setNeedsReauthOverride] = useState(false);

  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<
    string | null
  >(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [pendingAction, setPendingAction] = useState<PendingAction | null>(
    null,
  );
  const [activeTools, setActiveTools] = useState<ActiveToolIndicator[]>([]);

  const [isStreaming, setIsStreaming] = useState(false);
  const [isResuming, setIsResuming] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [isDeletingAccount, setIsDeletingAccount] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);

  useEffect(() => {
    let cancelled = false;

    async function bootstrap() {
      try {
        const [me, listRes] = await Promise.all([
          getMe(),
          listConversations(),
        ]);
        if (cancelled) return;

        setUser(me);
        setConversations(listRes.conversations);

        const initialConvId = initialConvRef.current;
        if (initialConvId) {
          try {
            const detail = await getConversation(initialConvId);
            if (cancelled) return;
            setActiveConversationId(detail.id);
            setMessages(detail.messages);
            setPendingAction(detail.pending_action);
          } catch (err) {
            if (cancelled) return;
            if (err instanceof ApiError && err.status === 404) {
              router.replace("/dashboard", { scroll: false });
            } else if (err instanceof ApiError) {
              setErrorBanner(err.detail);
            }
          }
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setErrorBanner(
          err instanceof Error
            ? err.message
            : "Failed to load your dashboard.",
        );
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    void bootstrap();

    return () => {
      cancelled = true;
    };
  }, [router]);

  const handleSelectConversation = async (id: string) => {
    setErrorBanner(null);
    setActiveTools([]);
    setSidebarOpen(false);
    try {
      const detail = await getConversation(id);
      setActiveConversationId(detail.id);
      setMessages(detail.messages);
      setPendingAction(detail.pending_action);
      router.replace(`/dashboard?c=${encodeURIComponent(detail.id)}`, {
        scroll: false,
      });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setErrorBanner(
        err instanceof ApiError ? err.detail : "Failed to load conversation.",
      );
    }
  };

  const handleNewChat = () => {
    setActiveConversationId(null);
    setMessages([]);
    setPendingAction(null);
    setActiveTools([]);
    setErrorBanner(null);
    setSidebarOpen(false);
    router.replace("/dashboard", { scroll: false });
  };

  const handleDeleteConversation = async (id: string) => {
    setDeletingId(id);
    setErrorBanner(null);
    try {
      await deleteConversation(id);
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeConversationId === id) {
        setActiveConversationId(null);
        setMessages([]);
        setPendingAction(null);
        setActiveTools([]);
        router.replace("/dashboard", { scroll: false });
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setErrorBanner(
        err instanceof ApiError ? err.detail : "Failed to delete conversation.",
      );
    } finally {
      setDeletingId(null);
    }
  };

  const handleLogout = async () => {
    try {
      await logout();
    } finally {
      router.replace("/login");
    }
  };

  const handleDeleteAccount = async () => {
    const confirmed = window.confirm(
      "Permanently delete your account, revoke Google access, and erase all conversations and audit logs? This cannot be undone.",
    );
    if (!confirmed) {
      return;
    }
    setIsDeletingAccount(true);
    setErrorBanner(null);
    try {
      await deleteAccount();
      router.replace("/login");
    } catch (err) {
      setErrorBanner(
        err instanceof ApiError
          ? err.detail
          : "Failed to delete account. Please try again.",
      );
    } finally {
      setIsDeletingAccount(false);
    }
  };

  const handleSendMessage = async (text: string) => {
    setErrorBanner(null);
    setActiveTools([]);
    setIsStreaming(true);

    const optimisticMsgId = `user-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const optimisticUserMsg: ChatMessage = {
      id: optimisticMsgId,
      role: "user",
      content: text,
      tool_calls: [],
      created_at: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUserMsg]);

    let completedToolsForMsg: { name: string; result: string }[] = [];
    let resolvedConvId = activeConversationId;
    let receivedAssistantOutput = false;
    let streamErrorMessage: string | null = null;

    const attachErrorToUserMsg = (errMsg: string) => {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === optimisticMsgId ? { ...m, error: errMsg } : m,
        ),
      );
    };

    try {
      await streamChat(
        {
          conversation_id: activeConversationId,
          message: text,
        },
        (evt) => {
          switch (evt.event) {
            case "conversation": {
              resolvedConvId = evt.data.id;
              setActiveConversationId(evt.data.id);
              setConversations((prev) => {
                const exists = prev.some((c) => c.id === evt.data.id);
                if (exists) {
                  return prev;
                }
                return [
                  {
                    id: evt.data.id,
                    title: evt.data.title,
                    created_at: new Date().toISOString(),
                  },
                  ...prev,
                ];
              });
              router.replace(
                `/dashboard?c=${encodeURIComponent(evt.data.id)}`,
                { scroll: false },
              );
              break;
            }
            case "tool_call": {
              setActiveTools((prev) => [
                ...prev,
                {
                  id: evt.data.id || `${evt.data.name}-${prev.length}`,
                  name: evt.data.name,
                  status: "running",
                },
              ]);
              break;
            }
            case "tool_result": {
              completedToolsForMsg = [
                ...completedToolsForMsg,
                { name: evt.data.name, result: "" },
              ];
              setActiveTools((prev) => {
                let updated = false;
                return prev.map((item) => {
                  if (
                    !updated &&
                    item.name === evt.data.name &&
                    item.status === "running"
                  ) {
                    updated = true;
                    return { ...item, status: "done" };
                  }
                  return item;
                });
              });
              break;
            }
            case "message": {
              receivedAssistantOutput = true;
              const toolsSnapshot = completedToolsForMsg;
              completedToolsForMsg = [];
              setMessages((prev) => [
                ...prev,
                {
                  id: `assistant-${Date.now()}-${prev.length}`,
                  role: "assistant",
                  content: evt.data.text,
                  tool_calls: toolsSnapshot,
                  created_at: new Date().toISOString(),
                },
              ]);
              break;
            }
            case "pending_action": {
              receivedAssistantOutput = true;
              setPendingAction({ tool_calls: evt.data.tool_calls });
              break;
            }
            case "error": {
              streamErrorMessage = evt.data.message;
              if (receivedAssistantOutput) {
                setErrorBanner(evt.data.message);
              }
              break;
            }
            case "done": {
              setActiveTools([]);
              break;
            }
          }
        },
      );

      if (streamErrorMessage && !receivedAssistantOutput) {
        attachErrorToUserMsg(streamErrorMessage);
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          if (err.detail === "reconnect_google") {
            setNeedsReauthOverride(true);
            const msg =
              "Your Google access has expired. Click Reconnect Google above, then retry.";
            if (!receivedAssistantOutput) {
              attachErrorToUserMsg(msg);
            } else {
              setErrorBanner(msg);
            }
          } else {
            router.replace("/login");
            return;
          }
        } else if (err.status === 409) {
          setMessages((prev) => prev.filter((m) => m.id !== optimisticMsgId));
          setErrorBanner(
            "Please respond to the pending approval request above before sending another message.",
          );
          if (resolvedConvId) {
            try {
              const detail = await getConversation(resolvedConvId);
              setMessages(detail.messages);
              setPendingAction(detail.pending_action);
            } catch {
              // Ignore reload fallback errors
            }
          }
        } else if (err.status === 429) {
          const msg =
            "Rate limit reached. Please wait a moment before trying again.";
          if (!receivedAssistantOutput) {
            attachErrorToUserMsg(msg);
          } else {
            setErrorBanner(msg);
          }
        } else if (!receivedAssistantOutput) {
          attachErrorToUserMsg(err.detail);
        } else {
          setErrorBanner(err.detail);
        }
      } else {
        const msg =
          err instanceof Error
            ? err.message
            : "Connection failed while sending message.";
        if (!receivedAssistantOutput) {
          attachErrorToUserMsg(msg);
        } else {
          setErrorBanner(msg);
        }
      }
    } finally {
      setIsStreaming(false);
      setActiveTools([]);
    }
  };

  const handleRetryMessage = async (failedMsgId: string, text: string) => {
    setMessages((prev) => prev.filter((m) => m.id !== failedMsgId));
    await handleSendMessage(text);
  };

  const handleDismissFailedMessage = (failedMsgId: string) => {
    setMessages((prev) => prev.filter((m) => m.id !== failedMsgId));
  };

  const handleApprovalDecision = async (
    decision: ApprovalDecision,
    editedArgs?: Record<string, unknown>,
    toolCallId?: string,
  ) => {
    if (!activeConversationId) {
      return;
    }

    setIsResuming(true);
    setErrorBanner(null);

    let receivedNewPendingAction = false;
    let receivedStreamError = false;
    let resumeTools: { name: string; result: string }[] = [];

    try {
      await streamResume(
        {
          conversation_id: activeConversationId,
          decision,
          edited_args: editedArgs ?? null,
          tool_call_id: toolCallId ?? null,
        },
        (evt) => {
          switch (evt.event) {
            case "tool_result": {
              resumeTools = [
                ...resumeTools,
                { name: evt.data.name, result: "" },
              ];
              setActiveTools((prev) => [
                ...prev,
                {
                  id: `resume-${evt.data.name}-${prev.length}`,
                  name: evt.data.name,
                  status: "done",
                },
              ]);
              break;
            }
            case "message": {
              const toolsSnapshot = resumeTools;
              resumeTools = [];
              setMessages((prev) => [
                ...prev,
                {
                  id: `assistant-resume-${Date.now()}-${prev.length}`,
                  role: "assistant",
                  content: evt.data.text,
                  tool_calls: toolsSnapshot,
                  created_at: new Date().toISOString(),
                },
              ]);
              break;
            }
            case "pending_action": {
              receivedNewPendingAction = true;
              setPendingAction({ tool_calls: evt.data.tool_calls });
              break;
            }
            case "error": {
              receivedStreamError = true;
              setErrorBanner(evt.data.message);
              break;
            }
            case "done": {
              if (!receivedNewPendingAction && !receivedStreamError) {
                setPendingAction(null);
              }
              setActiveTools([]);
              break;
            }
          }
        },
      );

      if (receivedStreamError) {
        try {
          const detail = await getConversation(activeConversationId);
          setMessages(detail.messages);
          setPendingAction(detail.pending_action);
        } catch {
          // Ignore refresh error
        }
      }
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          if (err.detail === "reconnect_google") {
            setNeedsReauthOverride(true);
            setErrorBanner(
              "Your Google access has expired. Click Reconnect Google above before resuming.",
            );
          } else {
            router.replace("/login");
            return;
          }
        } else if (err.status === 429) {
          setErrorBanner(
            "Rate limit reached. Please wait a moment and try your approval again.",
          );
        } else {
          setErrorBanner(err.detail);
        }
      } else {
        setErrorBanner(
          err instanceof Error
            ? err.message
            : "Connection failed while submitting your approval.",
        );
      }
    } finally {
      setIsResuming(false);
      setActiveTools([]);
    }
  };

  if (loading) {
    return <DashboardSkeleton />;
  }

  if (!user) {
    return null;
  }

  const showReconnectBanner = user.needs_reauth || needsReauthOverride;

  return (
    <div className="flex h-screen w-full overflow-hidden bg-white dark:bg-zinc-950">
      {/* Desktop sidebar */}
      <div className="hidden h-full md:flex">
        <Sidebar
          user={user}
          conversations={conversations}
          activeConversationId={activeConversationId}
          deletingId={deletingId}
          isDeletingAccount={isDeletingAccount}
          isBusy={isStreaming || isResuming}
          onNewChat={handleNewChat}
          onSelectConversation={(id) => void handleSelectConversation(id)}
          onDeleteConversation={(id) => void handleDeleteConversation(id)}
          onLogout={() => void handleLogout()}
          onDeleteAccount={() => void handleDeleteAccount()}
        />
      </div>

      {/* Mobile sidebar drawer */}
      {sidebarOpen && (
        <div className="fixed inset-0 z-40 flex md:hidden">
          <div
            className="fixed inset-0 bg-black/40"
            onClick={() => setSidebarOpen(false)}
          />
          <div className="relative z-50 flex h-full">
            <Sidebar
              user={user}
              conversations={conversations}
              activeConversationId={activeConversationId}
              deletingId={deletingId}
              isDeletingAccount={isDeletingAccount}
              isBusy={isStreaming || isResuming}
              onNewChat={handleNewChat}
              onSelectConversation={(id) => void handleSelectConversation(id)}
              onDeleteConversation={(id) => void handleDeleteConversation(id)}
              onLogout={() => void handleLogout()}
              onDeleteAccount={() => void handleDeleteAccount()}
            />
            <button
              type="button"
              aria-label="Close sidebar"
              onClick={() => setSidebarOpen(false)}
              className="m-2 h-9 w-9 self-start rounded-lg bg-white p-2 text-zinc-700 shadow dark:bg-zinc-800 dark:text-zinc-200"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>
      )}

      {/* Main chat column */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-between border-b border-zinc-200 px-4 py-3 md:hidden dark:border-zinc-800">
          <button
            type="button"
            aria-label="Open conversations menu"
            onClick={() => setSidebarOpen(true)}
            className="rounded-lg border border-zinc-200 p-1.5 text-zinc-700 dark:border-zinc-700 dark:text-zinc-200"
          >
            <Menu className="h-5 w-5" />
          </button>
          <span className="text-sm font-semibold text-zinc-900 dark:text-zinc-50">
            Email AI Agent
          </span>
          <div className="w-8" />
        </header>

        <ReconnectBanner visible={showReconnectBanner} />

        <ChatPanel
          messages={messages}
          isStreaming={isStreaming}
          activeTools={activeTools}
          pendingAction={pendingAction}
          isResuming={isResuming}
          errorBanner={errorBanner}
          onSendMessage={handleSendMessage}
          onRetryMessage={handleRetryMessage}
          onDismissFailedMessage={handleDismissFailedMessage}
          onApprovalDecision={handleApprovalDecision}
          onDismissError={() => setErrorBanner(null)}
        />
      </div>
    </div>
  );
}

function DashboardSkeleton() {
  return (
    <div className="flex h-screen w-full items-center justify-center bg-zinc-50 dark:bg-zinc-950">
      <div className="text-sm text-zinc-500 dark:text-zinc-400">
        Loading your workspace…
      </div>
    </div>
  );
}

export default function DashboardPage() {
  return (
    <Suspense fallback={<DashboardSkeleton />}>
      <DashboardContent />
    </Suspense>
  );
}
