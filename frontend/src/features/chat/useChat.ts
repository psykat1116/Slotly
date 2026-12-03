/**
 * All chat state and server calls, kept out of the components.
 *
 * Components get plain values (`messages`, `busy`, `steps`, `error`) and
 * actions (`send`, `newConversation`, `signOut`) and only render them.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, clearConversation, getConversation, logout, sendMessage, type ChatMessage, type Me } from "../../api/client";
import type { StepStatus } from "./toolLabels";

/** One tool call shown in the live activity card. */
export interface Step {
  id: number;
  name: string;
  status: StepStatus;
}

export interface ChatState {
  messages: ChatMessage[];
  /** The saved conversation has been loaded. */
  loaded: boolean;
  /** A message is being processed. */
  busy: boolean;
  /** Tool steps of the message being processed. */
  steps: Step[];
  error: string | null;
  dismissError: () => void;
  send: (text: string) => Promise<void>;
  newConversation: () => Promise<void>;
  signOut: () => Promise<void>;
}

export function useChat(me: Me, onSignedOut: (notice?: string) => void): ChatState {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [steps, setSteps] = useState<Step[]>([]);
  const [error, setError] = useState<string | null>(null);
  const stepId = useRef(0);

  /** 401 anywhere means the session ended: go back to the login screen. */
  const handleError = useCallback(
    (err: unknown) => {
      if (err instanceof ApiError && err.status === 401) {
        onSignedOut(err.message);
        return;
      }
      setError(err instanceof Error ? err.message : "Something went wrong.");
    },
    [onSignedOut],
  );

  useEffect(() => {
    getConversation()
      .then(setMessages)
      .catch(handleError)
      .finally(() => setLoaded(true));
    // Load once per mount; handleError changing must not reload the chat.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function send(text: string) {
    const message = text.trim();
    if (!message || busy) return;
    setError(null);
    setBusy(true);
    setSteps([]);
    setMessages((m) => [...m, { role: "user", content: message }]);
    try {
      await sendMessage(message, me.csrf_token, (event) => {
        if (event.kind === "tool_start") {
          setSteps((s) => [...s, { id: ++stepId.current, name: event.name, status: "running" }]);
        } else if (event.kind === "tool_end") {
          setSteps((s) => {
            const i = s.findIndex((step) => step.name === event.name && step.status === "running");
            if (i === -1) return s;
            const next = [...s];
            next[i] = { ...next[i], status: event.ok ? "done" : "failed" };
            return next;
          });
        } else if (event.kind === "reply") {
          setMessages((m) => [...m, { role: "assistant", content: event.text }]);
        } else if (event.kind === "error") {
          setError(event.message);
        }
      });
    } catch (err) {
      handleError(err);
    } finally {
      setBusy(false);
      setSteps([]);
    }
  }

  async function newConversation() {
    if (busy) return;
    try {
      await clearConversation(me.csrf_token);
      setMessages([]);
      setError(null);
    } catch (err) {
      handleError(err);
    }
  }

  async function signOut() {
    try {
      await logout(me.csrf_token);
    } catch {
      // Signed out on the server or not, forget the session here.
    }
    onSignedOut("You have been signed out.");
  }

  return {
    messages,
    loaded,
    busy,
    steps,
    error,
    dismissError: () => setError(null),
    send,
    newConversation,
    signOut,
  };
}
