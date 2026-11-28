"use client";

import { AlertTriangle, RefreshCw } from "lucide-react";

import { API_URL } from "@/lib/api";

interface ReconnectBannerProps {
  visible: boolean;
}

export function ReconnectBanner({ visible }: ReconnectBannerProps) {
  if (!visible) {
    return null;
  }

  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 border-b border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950 dark:border-amber-800/70 dark:bg-amber-950/60 dark:text-amber-100"
    >
      <div className="flex items-center gap-2.5">
        <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400" />
        <span>
          Your Google Gmail access expired or was revoked. Reconnect your
          account to resume searching, drafting, and sending emails.
        </span>
      </div>
      <a
        href={`${API_URL}/auth/login`}
        className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-amber-700"
      >
        <RefreshCw className="h-3.5 w-3.5" />
        <span>Reconnect Google</span>
      </a>
    </div>
  );
}
