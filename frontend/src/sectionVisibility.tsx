import { createContext, useContext, useEffect, useRef } from "react";

// Whether the page is on screen. A visited top-level page stays mounted and is
// hidden while another page is shown; a page rendered on its own counts as shown.
export const SectionVisible = createContext(true);

export function useSectionVisible(): boolean {
  return useContext(SectionVisible);
}

// The Assistant floats over pages and changes what they show, so it says when it has.
const CHANGED = "student-workspace:changed";
export function workspaceChanged(): void {
  window.dispatchEvent(new Event(CHANGED));
}

/** Runs `refresh` when the Assistant changed something while this page is on screen. */
export function useOnWorkspaceChange(refresh: () => void): void {
  const visible = useSectionVisible();
  const latest = useRef(refresh);
  latest.current = refresh;
  useEffect(() => {
    if (!visible) return;
    const changed = () => latest.current();
    window.addEventListener(CHANGED, changed);
    return () => window.removeEventListener(CHANGED, changed);
  }, [visible]);
}

// Runs `refresh` each time the page is shown again after being hidden, or changed by the Assistant.
export function useOnSectionReturn(refresh: () => void): void {
  const visible = useSectionVisible();
  const wasVisible = useRef(visible);
  useOnWorkspaceChange(refresh);
  useEffect(() => {
    if (visible && !wasVisible.current) refresh();
    wasVisible.current = visible;
  });
}
