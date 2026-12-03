import { SquarePen } from "lucide-react";
import { AccountMenu } from "../../../components/AccountMenu";
import { Brand } from "../../../components/Brand";
import type { ThemePreference } from "../../../theme/useTheme";

interface Props {
  email: string;
  theme: ThemePreference;
  onThemeChange: (theme: ThemePreference) => void;
  canStartNew: boolean;
  onNewConversation: () => void;
  onSignOut: () => void;
}

/** Top bar: brand on the left; "New chat" and the account menu on the right. */
export function ChatHeader({ email, theme, onThemeChange, canStartNew, onNewConversation, onSignOut }: Props) {
  return (
    <header className="topbar">
      <Brand />
      <div className="topbar-actions">
        <button
          type="button"
          className="btn btn-ghost"
          onClick={onNewConversation}
          disabled={!canStartNew}
          aria-label="Start a new conversation"
          title="Start a new conversation"
        >
          <SquarePen size={18} aria-hidden />
          <span className="hide-sm" aria-hidden>
            New chat
          </span>
        </button>
        <AccountMenu
          email={email}
          theme={theme}
          onThemeChange={onThemeChange}
          onNewConversation={onNewConversation}
          canStartNew={canStartNew}
          onSignOut={onSignOut}
        />
      </div>
    </header>
  );
}
