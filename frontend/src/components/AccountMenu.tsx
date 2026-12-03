import { ChevronDown, LogOut, SquarePen } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { initialsFromEmail } from "../lib/initials";
import type { ThemePreference } from "../theme/useTheme";
import { ThemeSegmented } from "./ThemeSwitcher";

interface Props {
  email: string;
  theme: ThemePreference;
  onThemeChange: (theme: ThemePreference) => void;
  onNewConversation: () => void;
  canStartNew: boolean;
  onSignOut: () => void;
}

/**
 * Avatar button with a dropdown: account info, new conversation, theme, sign out.
 * Closes on outside click, Escape (returning focus to the button), or selection.
 */
export function AccountMenu({
  email,
  theme,
  onThemeChange,
  onNewConversation,
  canStartNew,
  onSignOut,
}: Props) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const menuId = useId();
  const initials = initialsFromEmail(email);

  useEffect(() => {
    if (!open) return;
    function onPointer(e: PointerEvent) {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        buttonRef.current?.focus();
      }
    }
    document.addEventListener("pointerdown", onPointer);
    document.addEventListener("keydown", onKey);
    // Move focus into the menu for keyboard users.
    wrapRef.current?.querySelector<HTMLElement>(".menu button")?.focus();
    return () => {
      document.removeEventListener("pointerdown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  function choose(action: () => void) {
    setOpen(false);
    action();
  }

  return (
    <div className="menu-wrap" ref={wrapRef}>
      <button
        ref={buttonRef}
        type="button"
        className="avatar-btn"
        aria-haspopup="true"
        aria-expanded={open}
        aria-controls={menuId}
        aria-label={`Account menu for ${email}`}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="avatar" aria-hidden>
          {initials}
        </span>
        <ChevronDown size={16} aria-hidden />
      </button>

      {open && (
        <div className="menu" id={menuId} role="dialog" aria-label="Account">
          <div className="menu-header">
            <span className="avatar" aria-hidden>
              {initials}
            </span>
            <div className="menu-header-text">
              <strong>Signed in</strong>
              <span title={email}>{email}</span>
            </div>
          </div>
          <div className="menu-sep" />
          <button
            type="button"
            className="menu-item"
            disabled={!canStartNew}
            onClick={() => choose(onNewConversation)}
          >
            <SquarePen size={16} aria-hidden /> New conversation
          </button>
          <div className="menu-sep" />
          <div className="menu-label" id={`${menuId}-theme`}>
            Appearance
          </div>
          <ThemeSegmented value={theme} onChange={onThemeChange} />
          <div className="menu-sep" />
          <button
            type="button"
            className="menu-item menu-item-danger"
            onClick={() => choose(onSignOut)}
          >
            <LogOut size={16} aria-hidden /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}
