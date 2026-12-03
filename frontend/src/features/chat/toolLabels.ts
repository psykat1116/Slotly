/** Human-friendly progress text for each agent tool: while running, and once done. */
const TOOL_LABELS: Record<string, { running: string; done: string }> = {
  create_event: { running: "Booking the meeting", done: "Booked the meeting" },
  update_event: { running: "Rescheduling", done: "Rescheduled" },
  delete_event: { running: "Cancelling the meeting", done: "Cancelled the meeting" },
  get_calendar_events: { running: "Reading your calendar", done: "Checked your calendar" },
  find_free_slots: { running: "Looking for free slots", done: "Found free slots" },
  analyse_booking_patterns: { running: "Checking your booking habits", done: "Checked your booking habits" },
};

export type StepStatus = "running" | "done" | "failed";

export function toolLabel(name: string, status: StepStatus = "running"): string {
  const labels = TOOL_LABELS[name];
  if (!labels) return status === "running" ? "Working on it" : "Finished a step";
  if (status === "failed") return `${labels.running} (didn't work)`;
  return labels[status];
}
