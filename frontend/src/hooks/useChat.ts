"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, getHistory, sendMessage, type ChatMessage } from "@/lib/api";

export interface UiMessage extends ChatMessage {
  id: string;
  failed?: boolean;
}

interface Conversation {
  policyholderId: string;
  threadId: string | null;
  messages: UiMessage[];
  notice: string | null;
}

// Each policyholder's conversation id is remembered in this browser, so a page
// reload (or a backend restart) continues the same conversation. The backend
// still checks the signed-in policyholder owns it.
const storageKey = (policyholderId: string) => `claims-thread:${policyholderId}`;

function readThread(policyholderId: string): string | null {
  try {
    return localStorage.getItem(storageKey(policyholderId));
  } catch {
    return null;
  }
}

function writeThread(policyholderId: string, threadId: string | null) {
  try {
    if (threadId) localStorage.setItem(storageKey(policyholderId), threadId);
    else localStorage.removeItem(storageKey(policyholderId));
  } catch {
    // Storage blocked (private mode): the chat still works, it just won't survive a reload.
  }
}

let nextId = 0;
const newId = () => `m${++nextId}`;

export function useChat(token: string, policyholderId: string) {
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [sending, setSending] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  // Load the selected policyholder's saved conversation from the backend.
  useEffect(() => {
    let cancelled = false;

    async function load() {
      const threadId = readThread(policyholderId);
      let next: Conversation = { policyholderId, threadId: null, messages: [], notice: null };

      if (threadId) {
        try {
          const history = await getHistory(token, threadId);
          next = {
            policyholderId,
            threadId,
            messages: history.messages.map((m) => ({ ...m, id: newId() })),
            notice: history.messages.length ? "Continuing your conversation" : null,
          };
        } catch (err) {
          if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
            writeThread(policyholderId, null);
            next.notice = "Previous conversation not found, so this is a new one";
          } else {
            next = { policyholderId, threadId, messages: [], notice: "Couldn't load your conversation. Check the connection below." };
          }
        }
      } else {
        await Promise.resolve();
      }
      if (!cancelled) setConversation(next);
    }

    load();
    return () => {
      cancelled = true;
    };
  }, [token, policyholderId, reloadKey]);

  const loading = conversation?.policyholderId !== policyholderId;
  const current = loading ? null : conversation;

  const send = useCallback(
    async (text: string) => {
      const message = text.trim();
      if (!message || !current || sending) return;

      const userMsg: UiMessage = { id: newId(), role: "user", content: message };
      setConversation({ ...current, messages: [...current.messages, userMsg], notice: null });
      setSending(true);

      try {
        const { thread_id, reply } = await sendMessage(token, message, current.threadId);
        writeThread(policyholderId, thread_id);
        setConversation((c) =>
          c && c.policyholderId === policyholderId
            ? { ...c, threadId: thread_id, messages: [...c.messages, { id: newId(), role: "assistant", content: reply }] }
            : c,
        );
      } catch (err) {
        const detail = err instanceof Error ? err.message : String(err);
        setConversation((c) =>
          c && c.policyholderId === policyholderId
            ? {
                ...c,
                messages: c.messages.map((m) => (m.id === userMsg.id ? { ...m, failed: true } : m)),
                notice: `Message not sent: ${detail}`,
              }
            : c,
        );
      } finally {
        setSending(false);
      }
    },
    [current, token, policyholderId, sending],
  );

  const newChat = useCallback(() => {
    writeThread(policyholderId, null);
    setReloadKey((k) => k + 1);
  }, [policyholderId]);

  return {
    loading,
    sending,
    threadId: current?.threadId ?? null,
    messages: current?.messages ?? [],
    notice: current?.notice ?? null,
    send,
    newChat,
  };
}
