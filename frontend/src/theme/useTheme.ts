/**
 * Light / dark / system theme.
 *
 * The choice is stored in localStorage and applied as `html[data-theme]`.
 * index.html applies it before React loads, so the page never flashes the
 * wrong theme.
 */
import { useCallback, useEffect, useState } from "react";

export type ThemePreference = "light" | "dark" | "system";

const STORAGE_KEY = "theme";
const darkQuery = () => window.matchMedia("(prefers-color-scheme: dark)");

export function readThemePreference(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    if (value === "light" || value === "dark" || value === "system") return value;
  } catch {
    // Storage blocked (private mode): fall back to the system setting.
  }
  return "system";
}

export function resolveTheme(pref: ThemePreference, systemDark: boolean): "light" | "dark" {
  if (pref === "system") return systemDark ? "dark" : "light";
  return pref;
}

function apply(pref: ThemePreference) {
  const theme = resolveTheme(pref, darkQuery().matches);
  document.documentElement.dataset.theme = theme;
  document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#0b1120" : "#f8fafc");
}

/** Current preference and a setter that saves and applies it. */
export function useTheme(): [ThemePreference, (pref: ThemePreference) => void] {
  const [pref, setPref] = useState<ThemePreference>(readThemePreference);

  useEffect(() => {
    apply(pref);
    if (pref !== "system") return;
    // Follow the OS while "system" is selected.
    const query = darkQuery();
    const onChange = () => apply("system");
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, [pref]);

  const update = useCallback((next: ThemePreference) => {
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Ignore: the theme still changes for this visit.
    }
    setPref(next);
  }, []);

  return [pref, update];
}
