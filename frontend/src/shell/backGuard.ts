import { useEffect } from "react";
import { useLocation } from "react-router";

/**
 * Whether the app is on its first history entry. Going back from there would leave the app
 * (in the desktop window, to the "Opening your workspace…" page), so Back is disabled there.
 */
export function atFirstEntry(key: string): boolean {
  const state = typeof window === "undefined" ? null : (window.history.state as { idx?: number } | null);
  return key === "default" || state?.idx === 0;
}

/** True when a key press or mouse button is a "go back" input. */
export function isBackInput(event: KeyboardEvent | MouseEvent): boolean {
  if (event instanceof KeyboardEvent) {
    return (event.altKey && event.key === "ArrowLeft") || event.key === "BrowserBack";
  }
  // Mouse button 3 is the side "back" button.
  return event.button === 3;
}

/**
 * Keeps every back input inside the app: at the first entry, Alt+Left, the keyboard's Back key and
 * the mouse back button do nothing instead of leaving the app. Returns whether Back is possible.
 */
export function useBackGuard(): boolean {
  const location = useLocation();
  const first = atFirstEntry(location.key);
  useEffect(() => {
    if (!first) return;
    const stop = (event: KeyboardEvent | MouseEvent) => {
      if (isBackInput(event)) event.preventDefault();
    };
    window.addEventListener("keydown", stop, true);
    window.addEventListener("mousedown", stop, true);
    window.addEventListener("mouseup", stop, true);
    window.addEventListener("auxclick", stop, true);
    return () => {
      window.removeEventListener("keydown", stop, true);
      window.removeEventListener("mousedown", stop, true);
      window.removeEventListener("mouseup", stop, true);
      window.removeEventListener("auxclick", stop, true);
    };
  }, [first]);
  return !first;
}
