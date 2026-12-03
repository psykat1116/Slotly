import { Check, CircleAlert } from "lucide-react";
import { toolLabel } from "../toolLabels";
import type { Step } from "../useChat";
import { AssistantAvatar } from "./AssistantMessage";

/** Live view of what the agent is doing: one line per tool step, then "Thinking". */
export function ActivityCard({ steps }: { steps: Step[] }) {
  const running = steps.some((s) => s.status === "running");
  return (
    <div className="msg msg-assistant">
      <AssistantAvatar />
      <div className="activity" role="status" aria-live="polite">
        {steps.map((s) => (
          <div key={s.id} className="activity-step" data-status={s.status}>
            <StepIcon status={s.status} />
            {toolLabel(s.name, s.status)}
            {s.status === "running" && "…"}
          </div>
        ))}
        {!running && (
          <div className="activity-step" data-status="running">
            <span className="step-icon">
              <span className="typing" aria-hidden>
                <span />
                <span />
                <span />
              </span>
            </span>
            {steps.length ? "Writing a reply…" : "Thinking…"}
          </div>
        )}
      </div>
    </div>
  );
}

function StepIcon({ status }: { status: Step["status"] }) {
  if (status === "running") {
    return (
      <span className="step-icon">
        <span className="spinner" aria-hidden />
      </span>
    );
  }
  if (status === "done") {
    return (
      <span className="step-icon step-icon-done" aria-hidden>
        <Check size={13} strokeWidth={3} />
      </span>
    );
  }
  return (
    <span className="step-icon step-icon-failed" aria-hidden>
      <CircleAlert size={16} />
    </span>
  );
}
