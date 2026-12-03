import { CalendarCheck } from "lucide-react";

/** App mark: gradient tile with a calendar-check icon. */
export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <span className="brand-mark" aria-hidden>
      <CalendarCheck size={size} strokeWidth={2.2} />
    </span>
  );
}

/** Mark + product name, used in the top bar and on the login page. */
export function Brand({ subtitle }: { subtitle?: string }) {
  return (
    <span className="brand">
      <BrandMark />
      <span className="brand-name">
        Meet Scheduler
        {subtitle && <small>{subtitle}</small>}
      </span>
    </span>
  );
}
