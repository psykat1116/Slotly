import type { ChatMessage } from "../../../api/client";
import { AssistantMessage } from "./AssistantMessage";
import { UserMessage } from "./UserMessage";

/** The conversation, announced to screen readers as new messages arrive. */
export function MessageList({ messages }: { messages: ChatMessage[] }) {
  return (
    <div role="log" aria-label="Conversation" aria-live="polite" className="chat-column-log">
      {messages.map((m, i) =>
        m.role === "user" ? <UserMessage key={i} text={m.content} /> : <AssistantMessage key={i} text={m.content} />,
      )}
    </div>
  );
}
