"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { ChatApp } from "@/components/ChatApp";
import { AuthCard, FormMessage } from "@/components/forms";
import { useAuth } from "@/lib/auth";

// The chat, for signed-in policyholders only. Everyone else goes to /login.
export default function Home() {
  const router = useRouter();
  const { state, retry, signOut } = useAuth();

  useEffect(() => {
    if (state.status === "signedOut") router.replace("/login");
  }, [state.status, router]);

  if (state.status === "signedIn") return <ChatApp token={state.token} me={state.me} />;

  if (state.status === "unreachable") {
    return (
      <AuthCard title="Can't connect" subtitle="A sleeping Render service can take about a minute to wake up.">
        <div className="flex flex-col gap-4">
          <FormMessage kind="error">{state.message}</FormMessage>
          <button
            type="button"
            onClick={retry}
            className="w-full rounded-xl bg-blue-600 px-4 py-2.5 text-sm font-semibold text-white shadow-sm transition hover:bg-blue-700"
          >
            Try again
          </button>
          <button type="button" onClick={() => signOut()} className="text-sm text-zinc-500 hover:underline">
            Sign out
          </button>
        </div>
      </AuthCard>
    );
  }

  return (
    <div className="flex h-dvh items-center justify-center bg-zinc-50 text-sm text-zinc-500 dark:bg-zinc-950">
      Loading…
    </div>
  );
}
