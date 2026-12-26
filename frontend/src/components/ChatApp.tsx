"use client";

import { useEffect, useRef, useState } from "react";

import { Composer } from "@/components/Composer";
import { MessageBubble, TypingIndicator } from "@/components/MessageBubble";
import { StatusBar } from "@/components/StatusBar";
import { useChat } from "@/hooks/useChat";
import { POLICYHOLDERS, SUGGESTED_PROMPTS } from "@/lib/policyholders";

export function ChatApp() {
  const [policyholderId, setPolicyholderId] = useState(POLICYHOLDERS[0].id);
  const policyholder = POLICYHOLDERS.find((p) => p.id === policyholderId) ?? POLICYHOLDERS[0];
  const { loading, sending, threadId, messages, notice, send, newChat } = useChat(policyholderId);

  // Keep the newest message in view.
  const endRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages.length, sending]);

  const empty = !loading && messages.length === 0;

  return (
    <div className="flex h-dvh flex-col bg-zinc-50 dark:bg-zinc-950">
      {/* Header: title, signed-in policyholder, new chat */}
      <header className="border-b border-zinc-200 bg-white/80 backdrop-blur dark:border-zinc-800 dark:bg-zinc-900/80">
        <div className="mx-auto flex max-w-3xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm" aria-hidden>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} className="h-5 w-5">
                <path strokeLinecap="round" strokeLinejoin="round" d="m3 10.5 9-7 9 7V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1v-9.5Z" />
              </svg>
            </div>
            <div>
              <h1 className="text-base font-semibold text-zinc-900 dark:text-zinc-50">Claims Assistant</h1>
              <p className="text-xs text-zinc-500 dark:text-zinc-400">Homeowners claims, filed in one conversation</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <label htmlFor="policyholder" className="sr-only">
              Signed in as
            </label>
            <div className="flex items-center gap-2 rounded-xl bg-zinc-100 py-1 pr-1 pl-1 dark:bg-zinc-800">
              <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-white text-xs font-semibold text-zinc-700 shadow-sm dark:bg-zinc-700 dark:text-zinc-100">
                {policyholder.initials}
              </span>
              <select
                id="policyholder"
                value={policyholderId}
                onChange={(e) => setPolicyholderId(e.target.value)}
                className="max-w-[15rem] cursor-pointer bg-transparent pr-1 text-sm font-medium text-zinc-800 outline-none dark:text-zinc-100"
              >
                {POLICYHOLDERS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.id})
                  </option>
                ))}
              </select>
            </div>
            <button
              type="button"
              onClick={newChat}
              disabled={loading || sending}
              className="rounded-xl px-3 py-2 text-sm font-medium text-blue-700 ring-1 ring-zinc-200 transition hover:bg-blue-50 disabled:opacity-50 dark:text-blue-300 dark:ring-zinc-700 dark:hover:bg-zinc-800"
            >
              New chat
            </button>
          </div>
        </div>

        {/* The signed-in policyholder's policies */}
        <div className="mx-auto flex max-w-3xl flex-wrap gap-2 px-4 pb-3">
          {policyholder.policies.map((p) => (
            <span
              key={p.number}
              className="rounded-full bg-zinc-100 px-2.5 py-1 text-xs text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300"
            >
              <span className="font-mono font-medium text-zinc-800 dark:text-zinc-100">{p.number}</span> · {p.label}
            </span>
          ))}
        </div>
      </header>

      {/* Messages */}
      <main className="flex-1 overflow-y-auto">
        <div className="mx-auto flex max-w-3xl flex-col gap-4 px-4 py-6">
          {loading && <p className="text-center text-sm text-zinc-500">Loading your conversation…</p>}

          {notice && (
            <p className="self-center rounded-full bg-zinc-200/70 px-3 py-1 text-center text-xs text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
              {notice}
            </p>
          )}

          {empty && (
            <div className="mt-8 flex flex-col items-center text-center">
              <h2 className="text-xl font-semibold text-zinc-900 dark:text-zinc-50">
                Hi {policyholder.name.split(" ")[0]}, what happened?
              </h2>
              <p className="mt-2 max-w-md text-sm text-zinc-500 dark:text-zinc-400">
                Tell me about the damage and I&apos;ll file the claim with you. Bigger or complex claims go to a
                human adjuster, and I never decide coverage or payment.
              </p>
              <div className="mt-6 flex max-w-xl flex-wrap justify-center gap-2">
                {SUGGESTED_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => send(prompt)}
                    disabled={sending}
                    className="rounded-xl bg-white px-3 py-2 text-left text-sm text-zinc-700 shadow-sm ring-1 ring-zinc-200 transition hover:ring-blue-400 disabled:opacity-50 dark:bg-zinc-900 dark:text-zinc-200 dark:ring-zinc-800"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          )}

          {messages.map((m) => (
            <MessageBubble key={m.id} message={m} />
          ))}
          {sending && <TypingIndicator />}
          <div ref={endRef} />
        </div>
      </main>

      {/* Message box and connection status */}
      <footer className="border-t border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-950">
        <div className="mx-auto flex max-w-3xl flex-col gap-2 px-4 py-3">
          <Composer disabled={loading || sending} onSend={send} />
          <StatusBar threadId={threadId} />
        </div>
      </footer>
    </div>
  );
}
