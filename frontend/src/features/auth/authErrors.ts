/** Messages for `?auth_error=<code>`, set by the backend after a failed sign-in. */
export const AUTH_ERRORS: Record<string, string> = {
  cancelled: "Sign-in was cancelled.",
  expired: "That sign-in link expired. Please try again.",
  rejected: "Google didn't accept the sign-in. Please try again.",
  no_calendar: "Calendar access is needed. Please sign in again and allow access to your calendar.",
  failed: "Sign-in failed. Please try again.",
};

/**
 * Read and remove `?auth_error=...` from the address bar.
 * Returns the message to show, or `undefined` if there was no error.
 */
export function takeAuthError(): string | undefined {
  const url = new URL(window.location.href);
  const code = url.searchParams.get("auth_error");
  if (!code) return undefined;
  url.searchParams.delete("auth_error");
  window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  return AUTH_ERRORS[code] ?? AUTH_ERRORS.failed;
}
