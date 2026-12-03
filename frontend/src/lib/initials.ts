/** Two-letter initials for the avatar, from an email address. */
export function initialsFromEmail(email: string): string {
  const local = email.split("@")[0] ?? "";
  const parts = local.split(/[._\-+]+/).filter(Boolean);
  const letters = parts.length >= 2 ? parts[0][0] + parts[1][0] : local.replace(/[^a-zA-Z]/g, "").slice(0, 2);
  return (letters || "?").toUpperCase();
}
