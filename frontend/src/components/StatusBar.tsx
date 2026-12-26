"use client";

import { useCallback, useEffect, useState } from "react";

import { API_URL, getHealth } from "@/lib/api";

type Health = { state: "checking" } | { state: "up"; database: boolean } | { state: "down" };

// Shows whether the backend is reachable, where conversations are stored,
// and the current conversation (thread) id.
export function StatusBar({ threadId }: { threadId: string | null }) {
  const [health, setHealth] = useState<Health>({ state: "checking" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let cancelled = false;
    getHealth()
      .then((h) => !cancelled && setHealth({ state: "up", database: h.database }))
      .catch(() => !cancelled && setHealth({ state: "down" }));
    return () => {
      cancelled = true;
    };
  }, [attempt]);

  const retry = useCallback(() => {
    setHealth({ state: "checking" });
    setAttempt((a) => a + 1);
  }, []);

  const dot =
    health.state === "up" ? "bg-emerald-500" : health.state === "down" ? "bg-red-500" : "animate-pulse bg-amber-400";

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-zinc-500 dark:text-zinc-400">
      <span className="flex items-center gap-1.5">
        <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden />
        {health.state === "checking" && "Connecting to the API… (a sleeping Render service can take about a minute)"}
        {health.state === "up" && (health.database ? "Connected · memory in Neon Postgres" : "Connected · in-memory (no database)")}
        {health.state === "down" && (
          <>
            API unreachable.{" "}
            <button type="button" onClick={retry} className="font-medium text-blue-600 hover:underline dark:text-blue-400">
              Retry
            </button>
          </>
        )}
      </span>
      <span className="hidden sm:inline" aria-hidden>
        ·
      </span>
      <span className="truncate" title={API_URL}>
        API {API_URL.replace(/^https?:\/\//, "")}
      </span>
      {threadId && (
        <>
          <span className="hidden sm:inline" aria-hidden>
            ·
          </span>
          <span className="truncate font-mono" title={threadId}>
            thread {threadId.slice(0, 8)}
          </span>
        </>
      )}
    </div>
  );
}
