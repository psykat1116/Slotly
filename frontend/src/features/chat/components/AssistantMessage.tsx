import { Check, Copy, Sparkles } from "lucide-react";
import { useState } from "react";
import Markdown from "react-markdown";

/** Avatar shown next to every assistant message and the activity card. */
export function AssistantAvatar() {
  return (
    <span className="msg-avatar" aria-hidden>
      <Sparkles size={16} />
    </span>
  );
}

/** An assistant reply, rendered as Markdown, with a Copy button. */
export function AssistantMessage({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard unavailable (e.g. insecure context): nothing to do.
    }
  }

  return (
    <div className="msg msg-assistant">
      <AssistantAvatar />
      <div className="msg-body">
        <div className="prose">
          {/* react-markdown never renders raw HTML, so model output can't inject markup. */}
          <Markdown components={{ a: (props) => <a {...props} target="_blank" rel="noopener noreferrer" /> }}>
            {text}
          </Markdown>
        </div>
        <div className="msg-actions">
          <button type="button" className="msg-action" onClick={() => void copy()}>
            {copied ? <Check size={14} aria-hidden /> : <Copy size={14} aria-hidden />}
            {copied ? "Copied" : "Copy"}
          </button>
        </div>
      </div>
    </div>
  );
}
