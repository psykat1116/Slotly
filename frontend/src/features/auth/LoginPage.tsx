import { CalendarClock, Check, Lock, MessageSquareText, ShieldCheck, Sparkles, Users } from "lucide-react";
import { Alert } from "../../components/Alert";
import { Brand } from "../../components/Brand";
import { GoogleIcon } from "../../components/GoogleIcon";
import { ThemeCycleButton } from "../../components/ThemeSwitcher";
import type { ThemePreference } from "../../theme/useTheme";
import "./login.css";

interface Props {
  notice?: string;
  theme: ThemePreference;
  onThemeChange: (theme: ThemePreference) => void;
}

const FEATURES = [
  {
    Icon: MessageSquareText,
    title: "Just ask, in plain English",
    text: "“Move my 3pm to Friday” or “weekly sync every Monday at 11”.",
  },
  {
    Icon: CalendarClock,
    title: "Conflict-aware booking",
    text: "Never double-books, and suggests better times based on your habits.",
  },
  {
    Icon: Users,
    title: "Works for everyone invited",
    text: "Checks attendees' availability and emails them the invite.",
  },
];

/** Signed-out screen: product pitch on the left, sign-in card on the right. Fits one screen. */
export default function LoginPage({ notice, theme, onThemeChange }: Props) {
  return (
    <div className="login">
      <section className="login-hero" aria-label="About Meet Scheduler">
        <Brand subtitle="AI calendar assistant" />

        <div className="login-hero-body">
          <span className="eyebrow">
            <Sparkles size={14} aria-hidden /> Powered by an AI agent
          </span>
          <h1>
            Your calendar, <span className="gradient-text">scheduled for you.</span>
          </h1>
          <p className="login-lead">
            Tell the assistant what you need. It books, moves and cancels meetings on your Google Calendar and finds
            times that work for everyone.
          </p>
          <ul className="feature-list">
            {FEATURES.map(({ Icon, title, text }) => (
              <li key={title}>
                <span className="icon-tile" aria-hidden>
                  <Icon size={18} />
                </span>
                <div className="feature-text">
                  <strong>{title}</strong>
                  <span>{text}</span>
                </div>
              </li>
            ))}
          </ul>

          {/* Decorative example conversation, shown only on tall screens. */}
          <div className="preview" aria-hidden>
            <p className="preview-user">Book a 45 min design review with Priya tomorrow at 3pm</p>
            <span className="preview-step">
              <Check size={14} /> Checked both calendars
            </span>
            <div className="preview-bot">
              <span className="msg-avatar">
                <Sparkles size={16} />
              </span>
              <p>
                Done! <strong>Design review</strong> is booked for tomorrow, 15:00–15:45, and Priya has been invited.
              </p>
            </div>
          </div>
        </div>

        <p className="login-hero-foot">Works with Google Calendar · Built with React, FastAPI and LangChain</p>
      </section>

      <main className="login-panel">
        <div className="login-panel-top">
          <ThemeCycleButton value={theme} onChange={onThemeChange} />
        </div>

        <div className="login-card">
          <div className="login-card-head">
            <h2>Sign in</h2>
            <p>Use your Google account to let the assistant manage your calendar.</p>
          </div>

          {notice && <Alert message={notice} />}

          {/* A plain link: the backend redirects to Google's sign-in page. */}
          <a className="btn btn-google" href="/auth/login">
            <GoogleIcon size={20} />
            Continue with Google
          </a>

          <ul className="trust-list">
            <li>
              <ShieldCheck size={16} aria-hidden />
              Your Google access is stored encrypted on the server, never in your browser.
            </li>
            <li>
              <Lock size={16} aria-hidden />
              Signing out revokes the app's access to your calendar.
            </li>
          </ul>

          <p className="fine-print">
            The assistant only acts on your calendar when you ask it to. You can review the permissions on Google's
            consent screen.
          </p>
        </div>
      </main>
    </div>
  );
}
