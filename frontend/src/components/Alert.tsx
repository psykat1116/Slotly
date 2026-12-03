import { CircleAlert, X } from "lucide-react";

interface Props {
  message: string;
  /** Show a dismiss (×) button that calls this. */
  onDismiss?: () => void;
}

/** Error message box, announced to screen readers when it appears. */
export function Alert({ message, onDismiss }: Props) {
  return (
    <div className="alert" role="alert">
      <CircleAlert size={18} aria-hidden />
      <span className="alert-body">{message}</span>
      {onDismiss && (
        <button type="button" className="btn btn-ghost icon-btn alert-dismiss" onClick={onDismiss} aria-label="Dismiss">
          <X size={16} aria-hidden />
        </button>
      )}
    </div>
  );
}
