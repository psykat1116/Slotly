import { ArrowUp } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

export const MAX_CHARS = 2000;

interface Props {
  busy: boolean;
  /** Called with the trimmed text; the box is cleared right away. */
  onSend: (text: string) => void;
}

/** Message box that grows with its content. Enter sends, Shift+Enter adds a line. */
export function Composer({ busy, onSend }: Props) {
  const [text, setText] = useState("");
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // Grow the textarea with its content (up to the CSS max-height).
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  // Ready for the next message as soon as the previous one finishes.
  useEffect(() => {
    if (!busy) inputRef.current?.focus();
  }, [busy]);

  function submit() {
    const message = text.trim();
    if (!message || busy) return;
    setText("");
    onSend(message);
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    submit();
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    // Respect IME composition (e.g. Japanese input) before treating Enter as send.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  const nearLimit = text.length > MAX_CHARS * 0.9;

  return (
    <footer className="composer-wrap">
      <form className="composer" onSubmit={onSubmit}>
        <label htmlFor="message" className="sr-only">
          Message
        </label>
        <textarea
          id="message"
          ref={inputRef}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Ask me to schedule, reschedule, cancel, or find a free slot…"
          rows={1}
          maxLength={MAX_CHARS}
          disabled={busy}
        />
        <button className="btn btn-primary send-btn" type="submit" disabled={busy || !text.trim()} aria-label="Send message">
          {busy ? <span className="spinner" aria-hidden /> : <ArrowUp size={20} strokeWidth={2.4} aria-hidden />}
        </button>
      </form>
      <div className="composer-hint">
        <span className="hint-keys">
          <kbd>Enter</kbd> to send · <kbd>Shift</kbd> + <kbd>Enter</kbd> for a new line
        </span>
        {nearLimit && (
          <span className="char-count" data-near-limit="true">
            {text.length}/{MAX_CHARS}
          </span>
        )}
      </div>
    </footer>
  );
}
