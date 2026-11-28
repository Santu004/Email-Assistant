import Link from "next/link";
import { ArrowLeft, Lock, Mail, ShieldCheck, Trash2 } from "lucide-react";

export default function PrivacyPolicyPage() {
  return (
    <main className="min-h-screen bg-zinc-50 px-4 py-12 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <div className="mx-auto max-w-2xl rounded-2xl border border-zinc-200 bg-white p-8 shadow-sm dark:border-zinc-800 dark:bg-zinc-900">
        <div className="mb-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-blue-600 text-white">
              <Mail className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-xl font-semibold">Privacy Policy</h1>
              <p className="text-xs text-zinc-500 dark:text-zinc-400">
                Email AI Agent — Data &amp; Security Practices
              </p>
            </div>
          </div>
          <Link
            href="/dashboard"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 px-3 py-1.5 text-xs font-medium text-zinc-700 transition-colors hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to App</span>
          </Link>
        </div>

        <div className="space-y-6 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
          <section>
            <h2 className="mb-1.5 flex items-center gap-2 font-semibold text-zinc-900 dark:text-zinc-50">
              <Mail className="h-4 w-4 text-blue-600" />
              <span>1. Google Data Accessed</span>
            </h2>
            <p>
              When you sign in with Google, Email AI Agent requests your basic
              profile (name and email address) and the{" "}
              <code className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-xs dark:bg-zinc-800">
                https://www.googleapis.com/auth/gmail.modify
              </code>{" "}
              permission. This allows the assistant to search, read, summarize,
              draft, send, and archive messages strictly in response to your
              prompts.
            </p>
          </section>

          <section>
            <h2 className="mb-1.5 flex items-center gap-2 font-semibold text-zinc-900 dark:text-zinc-50">
              <Lock className="h-4 w-4 text-blue-600" />
              <span>2. Token Encryption &amp; Session Storage</span>
            </h2>
            <p>
              Your Google OAuth access and refresh tokens never leave the
              server. They are encrypted at rest with symmetric Fernet
              encryption before being stored in MongoDB, and your browser
              authenticates solely via an <code className="font-mono text-xs">HttpOnly</code>{" "}
              session cookie.
            </p>
          </section>

          <section>
            <h2 className="mb-1.5 flex items-center gap-2 font-semibold text-zinc-900 dark:text-zinc-50">
              <ShieldCheck className="h-4 w-4 text-emerald-600" />
              <span>3. Human-in-the-Loop Approval</span>
            </h2>
            <p>
              Email AI Agent never sends or archives an email autonomously. Any
              send or archive action pauses execution and displays an
              interactive Approval Card so you can review, edit, approve, or
              reject the action before anything touches your mailbox. All
              executed sends and archives are recorded in an audit log for
              accountability.
            </p>
          </section>

          <section>
            <h2 className="mb-1.5 flex items-center gap-2 font-semibold text-zinc-900 dark:text-zinc-50">
              <Trash2 className="h-4 w-4 text-red-600" />
              <span>4. Data Deletion &amp; Access Revocation</span>
            </h2>
            <p>
              You can delete any individual conversation at any time from the
              sidebar, or click <strong>Delete Account</strong> in the sidebar
              to immediately revoke your Google OAuth token and permanently erase
              your user profile, conversations, messages, LangGraph checkpoints,
              and audit logs.
            </p>
          </section>
        </div>

        <div className="mt-8 border-t border-zinc-200 pt-4 text-xs text-zinc-500 dark:border-zinc-800 dark:text-zinc-400">
          Need to sign in with a different account?{" "}
          <Link
            href="/login"
            className="font-medium text-blue-600 hover:underline dark:text-blue-400"
          >
            Go to Sign In
          </Link>
        </div>
      </div>
    </main>
  );
}
