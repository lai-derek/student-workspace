import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { newChat } from "../conversation";
import ConversationView from "./ConversationView";
import { setPreferences, usePreferences } from "./prefs";

const MIN_W = 320;
const MIN_H = 260;

/** Keep the overlay inside the visible window, so it can always be reached. */
export function clamp(geometry: { x: number; y: number; width: number; height: number }) {
  const vw = window.innerWidth || 1280;
  const vh = window.innerHeight || 800;
  const width = Math.min(Math.max(geometry.width, MIN_W), vw - 16);
  const height = Math.min(Math.max(geometry.height, MIN_H), vh - 16);
  return {
    width, height,
    x: Math.min(Math.max(geometry.x, 8), vw - width - 8),
    y: Math.min(Math.max(geometry.y, 8), vh - height - 8),
  };
}

/**
 * The floating Assistant: movable by its title, resizable from its corner, minimized or expanded.
 * It floats over the page, so the editor keeps its width and keyboard focus stays where it was.
 */
export default function AssistantOverlay({ onClose }: { onClose: () => void }) {
  const { prefs } = usePreferences();
  const initial = clamp(prefs.assistant_geometry ?? {
    width: 400, height: 480, x: (window.innerWidth || 1280) - 424, y: (window.innerHeight || 800) - 540,
  });
  const [box, setBox] = useState(initial);
  const [minimized, setMinimized] = useState(!!prefs.assistant_geometry?.minimized);
  const panel = useRef<HTMLDivElement>(null);
  const drag = useRef<{ dx: number; dy: number } | null>(null);
  const save = (next: typeof box, min = minimized) => void setPreferences({ assistant_geometry: { ...next, minimized: min } });

  // A resize from the corner is saved once it settles.
  useEffect(() => {
    const element = panel.current;
    // Minimized, its height is only the title bar's: keep the size it expands to.
    if (!element || minimized || typeof ResizeObserver === "undefined") return;
    let timer = 0;
    const observer = new ResizeObserver(() => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        const next = clamp({ ...box, width: element.offsetWidth, height: element.offsetHeight });
        if (next.width !== box.width || next.height !== box.height) { setBox(next); save(next); }
      }, 300);
    });
    observer.observe(element);
    return () => { observer.disconnect(); window.clearTimeout(timer); };
  }); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    const onResize = () => setBox((current) => clamp(current));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  return (
    <div ref={panel} className="assistant-overlay" role="dialog" aria-label="Assistant"
      style={{ left: box.x, top: minimized ? undefined : box.y, bottom: minimized ? 40 : undefined, width: box.width,
        height: minimized ? "auto" : box.height, resize: minimized ? "none" : "both", minHeight: minimized ? 0 : undefined }}>
      <header
        onPointerDown={(event) => {
          if ((event.target as HTMLElement).closest("button, a")) return;
          drag.current = { dx: event.clientX - box.x, dy: event.clientY - box.y };
          (event.currentTarget as HTMLElement).setPointerCapture?.(event.pointerId);
        }}
        onPointerMove={(event) => {
          if (!drag.current) return;
          setBox((current) => clamp({ ...current, x: event.clientX - drag.current!.dx, y: event.clientY - drag.current!.dy }));
        }}
        onPointerUp={() => { if (drag.current) { drag.current = null; save(box); } }}
      >
        <h2>Assistant</h2>
        <button type="button" className="chat-tool" onClick={newChat}>New chat</button>
        <Link className="small" to="/assistant">Open</Link>
        <button type="button" className="icon-btn" aria-label={minimized ? "Expand Assistant" : "Minimize Assistant"}
          onClick={() => { setMinimized(!minimized); save(box, !minimized); }}>{minimized ? "▢" : "–"}</button>
        <button type="button" className="icon-btn" aria-label="Close Assistant" onClick={onClose}>×</button>
      </header>
      {!minimized && <ConversationView />}
    </div>
  );
}
