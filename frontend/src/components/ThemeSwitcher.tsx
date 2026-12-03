import { Monitor, Moon, Sun } from "lucide-react";
import type { ThemePreference } from "../theme/useTheme";

const OPTIONS: { value: ThemePreference; label: string; Icon: typeof Sun }[] = [
  { value: "light", label: "Light", Icon: Sun },
  { value: "dark", label: "Dark", Icon: Moon },
  { value: "system", label: "System", Icon: Monitor },
];

interface Props {
  value: ThemePreference;
  onChange: (value: ThemePreference) => void;
}

/** Three-way Light / Dark / System segmented control (a radio group). */
export function ThemeSegmented({ value, onChange }: Props) {
  return (
    <div className="segmented" role="radiogroup" aria-label="Theme">
      {OPTIONS.map(({ value: v, label, Icon }) => (
        <button key={v} type="button" role="radio" aria-checked={value === v} onClick={() => onChange(v)}>
          <Icon size={14} aria-hidden /> {label}
        </button>
      ))}
    </div>
  );
}

/** Single icon button that cycles Light → Dark → System (for the login page). */
export function ThemeCycleButton({ value, onChange }: Props) {
  const index = OPTIONS.findIndex((o) => o.value === value);
  const current = OPTIONS[index];
  const next = OPTIONS[(index + 1) % OPTIONS.length];
  const Icon = current.Icon;
  return (
    <button
      type="button"
      className="btn btn-ghost icon-btn"
      onClick={() => onChange(next.value)}
      aria-label={`Theme: ${current.label}. Switch to ${next.label}.`}
      title={`Theme: ${current.label}`}
    >
      <Icon size={18} aria-hidden />
    </button>
  );
}
