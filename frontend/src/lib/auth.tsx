"use client";

// Who is signed in, shared by every page.
//
// The login token is kept in localStorage so a reload keeps you signed in.
// The frontend is a static site on a different domain from the API, so an
// HttpOnly cookie isn't an option (see README, "Login"). On start-up the token
// is checked with GET /me; an expired or revoked token signs you out.

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { ApiError, getMe, setUnauthorizedHandler, type Me, type TokenResponse } from "@/lib/api";

const TOKEN_KEY = "claims-auth-token";

export type AuthState =
  | { status: "loading" }
  | { status: "signedOut" }
  | { status: "signedIn"; token: string; me: Me }
  // Token kept, but the API couldn't be reached to check it (e.g. Render waking up).
  | { status: "unreachable"; message: string };

interface AuthContextValue {
  state: AuthState;
  /** Message for the sign-in page, e.g. why you were signed out. */
  notice: string | null;
  signIn: (token: TokenResponse) => Promise<void>;
  signOut: (notice?: string) => void;
  retry: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function readToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function writeToken(token: string | null) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // Storage blocked (private mode): you stay signed in until the tab closes.
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({ status: "loading" });
  const [notice, setNotice] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const signOut = useCallback((message?: string) => {
    writeToken(null);
    setNotice(message ?? null);
    setState({ status: "signedOut" });
  }, []);

  // Check the saved token once on start-up (and on retry).
  useEffect(() => {
    let cancelled = false;
    const token = readToken();

    async function check() {
      if (!token) {
        await Promise.resolve();
        if (!cancelled) setState({ status: "signedOut" });
        return;
      }
      try {
        const me = await getMe(token);
        if (!cancelled) setState({ status: "signedIn", token, me });
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          signOut("Your session ended. Please sign in again.");
        } else {
          setState({ status: "unreachable", message: "Can't reach the claims service right now." });
        }
      }
    }

    check();
    return () => {
      cancelled = true;
    };
  }, [attempt, signOut]);

  // Any API call that comes back 401 signs out.
  useEffect(() => {
    setUnauthorizedHandler(() => signOut("Your session ended. Please sign in again."));
    return () => setUnauthorizedHandler(null);
  }, [signOut]);

  const signIn = useCallback(async ({ access_token }: TokenResponse) => {
    const me = await getMe(access_token);
    writeToken(access_token);
    setNotice(null);
    setState({ status: "signedIn", token: access_token, me });
  }, []);

  const retry = useCallback(() => {
    setState({ status: "loading" });
    setAttempt((a) => a + 1);
  }, []);

  const value = useMemo(() => ({ state, notice, signIn, signOut, retry }), [state, notice, signIn, signOut, retry]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside <AuthProvider>");
  return ctx;
}
