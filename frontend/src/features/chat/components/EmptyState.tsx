import { CalendarDays, CalendarPlus, Clock, Repeat } from "lucide-react";
import { BrandMark } from "../../../components/Brand";

const SUGGESTIONS = [
  { Icon: CalendarDays, title: "See your day", prompt: "What's on my calendar tomorrow?" },
  { Icon: CalendarPlus, title: "Book a meeting", prompt: "Book a 30 min focus block Friday at 10am" },
  { Icon: Clock, title: "Find free time", prompt: "Am I free for an hour next Tuesday?" },
  { Icon: Repeat, title: "Set up a series", prompt: "Team sync every Monday at 11, 4 weeks" },
];

interface Props {
  /** Called with the prompt of the suggestion the user clicked. */
  onPick: (prompt: string) => void;
}

/** Welcome screen for a new conversation, with clickable example requests. */
export function EmptyState({ onPick }: Props) {
  return (
    <section className="empty" aria-labelledby="empty-title">
      <BrandMark size={28} />
      <h1 id="empty-title">What should we schedule?</h1>
      <p>Ask in your own words. I can book, move or cancel meetings and find time that works for everyone.</p>
      <div className="suggestions">
        {SUGGESTIONS.map(({ Icon, title, prompt }) => (
          <button key={title} type="button" className="suggestion" title={prompt} onClick={() => onPick(prompt)}>
            <span className="suggestion-icon" aria-hidden>
              <Icon size={18} />
            </span>
            <span className="suggestion-text">
              <strong>{title}</strong>
              <span>{prompt}</span>
            </span>
          </button>
        ))}
      </div>
    </section>
  );
}
