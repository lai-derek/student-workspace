import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../api";
import { useFolderChoice } from "../pages/Applications";
import { finder, type Result, type RoleLinks } from "./client";

/**
 * Start application from a Find result: save the role (a repeated save changes nothing), then
 * start its application with the same folder choice as Home and the board, and open it. A role
 * already saved isn't saved again; one with an application opens it instead. If the save works
 * but the start fails, the role stays saved and the error offers Retry.
 */
export function useStartFromResults(runId: string | null, ready: boolean) {
  const navigate = useNavigate();
  const [links, setLinks] = useState<Record<string, RoleLinks>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [tried, setTried] = useState<string | null>(null);
  const pending = useRef<string | null>(null);
  const folder = useFolderChoice((application) => navigate(`/applications/${application.application_id}`));

  useEffect(() => {
    if (!runId || !ready) return;
    const controller = new AbortController();
    finder.applications(runId, controller.signal).then((answer) => setLinks(answer.links), () => undefined);
    return () => controller.abort();
  }, [runId, ready]);

  const start = useCallback(
    async (result: Result) => {
      if (!runId || pending.current) return; // a double click starts one application
      const known = links[result.id];
      if (known?.application_id) {
        navigate(`/applications/${known.application_id}`);
        return;
      }
      pending.current = result.id;
      setBusy(result.id);
      setTried(result.id);
      setFailed(null);
      folder.setError(null);
      try {
        let boardId = known?.saved ? known.board_id : null;
        if (!boardId) {
          const answer = await finder.save(runId, result.id, null);
          boardId = answer.item.links.board_id ?? null;
          setLinks((current) => ({ ...current, [result.id]: { saved: true, board_id: boardId, application_id: null } }));
        }
        if (!boardId) throw new Error("The role was saved, but it has no board entry to start an application from.");
        const id = boardId;
        await folder.start((location) => api.startApplication({ opportunity_id: id, folder: location }));
      } catch (e) {
        setFailed((e as Error).message);
      } finally {
        pending.current = null;
        setBusy(null);
      }
    },
    [runId, links, navigate, folder],
  );

  // The folder chooser reports a failed start itself; either way the error belongs to the result tried.
  const error = failed ?? folder.error;
  return {
    links,
    busy,
    tried,
    error,
    start,
    dialog: folder.dialog,
    clear: () => {
      setFailed(null);
      folder.setError(null);
    },
  };
}
