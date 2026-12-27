import { useState } from "react";
import { Link } from "react-router";
import { Button, ErrorNote } from "../kit";
import { discovery } from "./client";

/** `added`: dismissing put it on the board, so Undo returns it to the list it came from. */
export type Dismissed = { id: string; title: string; added?: boolean };

/** Says which role was just dismissed and takes it back. */
export default function DismissedNote({ role, onRestored }: { role: Dismissed; onRestored: () => void }) {
  const [busy, setBusy] = useState(false);
  const [restored, setRestored] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function undo() {
    setBusy(true);
    setError(null);
    try {
      await discovery.act(role.id, role.added ? "undo" : "restore");
      setRestored(true);
      onRestored();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="row small" role="status" style={{ marginBottom: 8 }}>
        {restored && role.added ? (
          <span>{role.title} is back in your list.</span>
        ) : restored ? (
          <span>{role.title} is in <Link to={`/opportunities?view=active&item=${encodeURIComponent(role.id)}`}>Saved</Link>.</span>
        ) : (
          <>
            <span>Dismissed {role.title}.</span>
            <Button size="small" disabled={busy} onClick={() => void undo()}>Undo</Button>
          </>
        )}
      </div>
      <ErrorNote error={error} onClose={() => setError(null)} />
    </>
  );
}
