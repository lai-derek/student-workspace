import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useReadyAssistantRuns } from "../assistantStore";
import { useConversation, working } from "../conversation";
import { footerLabel, refreshModelChoice, useModelChoice } from "../modelChoice";
import { clearActivity, dismissToast, useNotifications, useSaveState } from "../notifications";
import { useTrackedPreparations } from "../preparationStore";
import { preparationLabel } from "../kit";

/**
 * The bottom bar on every page: live connection and model, save state, expandable Activity and
 * the labeled Assistant control that opens the floating Assistant. Notifications appear above it
 * and never cover the Assistant; failures stay in Activity after they fade.
 */
export default function StatusBar({ assistantOpen, onAssistant }: { assistantOpen?: boolean; onAssistant?: () => void }) {
  // The footer loads the shared connection and model state itself, so it's right from launch on
  // any page, and reads it again when the window comes back into focus.
  const choice = useModelChoice();
  useEffect(() => {
    const again = () => void refreshModelChoice();
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, []);
  const save = useSaveState();
  const { toasts, activity } = useNotifications();
  const preps = useTrackedPreparations();
  const ready = useReadyAssistantRuns();
  const replies = working(useConversation());
  const [open, setOpen] = useState(false);
  const running = preps.filter((item) => item.summary.status === "running").length + replies;
  const items = [
    ...preps.map((item) => ({
      key: "prep-" + item.application_id,
      text: `${preparationLabel(item.summary.status)}: ${item.title}`,
      href: `/applications/${item.application_id}`,
      error: item.summary.status === "failed" || item.summary.status === "paused",
    })),
    ...ready.map((run) => ({ key: "run-" + run.id, text: run.error ? `${run.label} failed: ${run.error}` : `Ready: ${run.label}`, href: `/assistant/runs/${run.id}`, error: !!run.error })),
    ...activity.map((notice) => ({ key: notice.id, text: notice.text, href: notice.href, error: notice.tone === "error" })),
  ];
  return (
    <>
      {!assistantOpen && toasts.length > 0 && (
        <div className="toasts" aria-live="polite">
          {toasts.map((toast) => (
            <div key={toast.id} className={"toast" + (toast.tone === "error" ? " toast-error" : "")} role={toast.tone === "error" ? "alert" : "status"}>
              {toast.href ? <Link to={toast.href} onClick={() => dismissToast(toast.id)}>{toast.text}</Link> : toast.text}
              {toast.action && <>{" "}<button type="button" className="link" onClick={() => { dismissToast(toast.id); toast.action?.run(); }}>{toast.action.label}</button></>}
            </div>
          ))}
        </div>
      )}
      {open && (
        <section className="activity-panel" aria-label="Activity">
          <div className="row"><strong className="grow">Activity</strong>
            <button type="button" className="link" onClick={() => { clearActivity(); setOpen(false); }}>Clear</button></div>
          {items.length ? (
            <ul style={{ paddingLeft: 16 }}>
              {items.map((item) => (
                <li key={item.key} className={item.error ? "warning-text" : undefined}>
                  {item.href ? <Link to={item.href} onClick={() => setOpen(false)}>{item.text}</Link> : item.text}
                </li>
              ))}
            </ul>
          ) : <p className="muted small">Nothing running.</p>}
        </section>
      )}
      <footer className="statusbar" aria-label="Status">
        <span>{footerLabel(choice)}</span>
        <span aria-live="polite">{save.state === "saving" ? "Saving…" : save.state === "saved" ? "Saved" : save.state === "failed" ? "Save failed" : ""}</span>
        <span className="statusbar-spacer" />
        <button type="button" className="btn btn-ghost" aria-expanded={open} onClick={() => setOpen(!open)}>
          Activity{running ? ` (${running})` : ""}
        </button>
        {onAssistant && (
          <button type="button" className="btn" aria-pressed={assistantOpen} onClick={onAssistant}>Assistant</button>
        )}
      </footer>
    </>
  );
}
