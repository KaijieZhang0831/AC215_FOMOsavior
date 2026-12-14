// Light or dark: the system's setting until the visitor picks one; the pick is kept in this browser.
// index.html sets the same attribute before the first paint, and public/trends.html reads the same key.
import { useCallback, useEffect, useState } from "react";

export const THEME_KEY = "fomo-theme";
const LIGHT = "(prefers-color-scheme: light)";

export function storedTheme() {
  try {
    const t = window.localStorage.getItem(THEME_KEY);
    return t === "light" || t === "dark" ? t : null;
  } catch {
    return null;                                   // storage switched off: follow the system
  }
}

export function systemTheme() {
  return typeof window.matchMedia === "function" && window.matchMedia(LIGHT).matches ? "light" : "dark";
}

// [theme, toggle]: theme is "light" or "dark" and is written to <html data-theme>.
export function useTheme() {
  const [choice, setChoice] = useState(storedTheme);
  const [system, setSystem] = useState(systemTheme);

  useEffect(() => {
    if (typeof window.matchMedia !== "function") return undefined;
    const query = window.matchMedia(LIGHT);
    const onChange = (e) => setSystem(e.matches ? "light" : "dark");
    query.addEventListener?.("change", onChange);
    return () => query.removeEventListener?.("change", onChange);
  }, []);

  const theme = choice || system;
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  const toggle = useCallback(() => {
    const next = theme === "dark" ? "light" : "dark";
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch {
      // not kept for the next visit, still applied now
    }
    setChoice(next);
  }, [theme]);

  return [theme, toggle];
}
