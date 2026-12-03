import { useEffect, useRef } from "react";
import type { Me } from "../../api/client";
import { Alert } from "../../components/Alert";
import type { ThemePreference } from "../../theme/useTheme";
import { ActivityCard } from "./components/ActivityCard";
import { ChatHeader } from "./components/ChatHeader";
import { Composer } from "./components/Composer";
import { EmptyState } from "./components/EmptyState";
import { MessageList } from "./components/MessageList";
import { useChat } from "./useChat";
import "./chat.css";

interface Props {
  me: Me;
  theme: ThemePreference;
  onThemeChange: (theme: ThemePreference) => void;
  onSignedOut: (notice?: string) => void;
}

/** Signed-in screen: header, conversation, live activity and the message box. */
export default function ChatPage({ me, theme, onThemeChange, onSignedOut }: Props) {
  const chat = useChat(me, onSignedOut);
  const bottomRef = useRef<HTMLDivElement>(null);

  // Keep the newest message and the activity card in view.
  useEffect(() => {
    bottomRef.current?.scrollIntoView({ block: "end" });
  }, [chat.messages, chat.steps, chat.busy]);

  const showWelcome = chat.loaded && chat.messages.length === 0 && !chat.busy;

  return (
    <div className="app">
      <ChatHeader
        email={me.email}
        theme={theme}
        onThemeChange={onThemeChange}
        canStartNew={!chat.busy && chat.messages.length > 0}
        onNewConversation={() => void chat.newConversation()}
        onSignOut={() => void chat.signOut()}
      />

      <main className="chat-scroll">
        <div className="chat-column">
          {!chat.loaded && (
            <div className="empty" aria-busy="true">
              <span className="spinner spinner-lg" role="status" aria-label="Loading your conversation" />
            </div>
          )}
          {showWelcome && <EmptyState onPick={(prompt) => void chat.send(prompt)} />}
          <MessageList messages={chat.messages} />
          {chat.busy && <ActivityCard steps={chat.steps} />}
          {chat.error && <Alert message={chat.error} onDismiss={chat.dismissError} />}
          <div ref={bottomRef} />
        </div>
      </main>

      <Composer busy={chat.busy} onSend={(text) => void chat.send(text)} />
    </div>
  );
}
