import { createContext, useContext, useEffect, useRef } from "react";

// Whether the page is on screen. A visited top-level page stays mounted and is
// hidden while another page is shown; a page rendered on its own counts as shown.
export const SectionVisible = createContext(true);

export function useSectionVisible(): boolean {
  return useContext(SectionVisible);
}

// Runs `refresh` each time the page is shown again after being hidden.
export function useOnSectionReturn(refresh: () => void): void {
  const visible = useSectionVisible();
  const wasVisible = useRef(visible);
  useEffect(() => {
    if (visible && !wasVisible.current) refresh();
    wasVisible.current = visible;
  });
}
