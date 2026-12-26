// The stage the student is at: it orders For you and All roles, and guides Find.
import { useEffect, useState } from "react";
import { notify } from "../notifications";
import { discovery, type Stage } from "./client";

export const STAGES: { value: Stage; label: string; about: string }[] = [
  { value: "early-opportunities", label: "Underclassmen", about: "Discovery programs, beginner internships and co-ops" },
  { value: "standard-internships", label: "Upperclassmen", about: "Internships, co-ops and full-time roles" },
  { value: "new-grad", label: "Grads", about: "Early-career and graduate roles" },
];

export default function StageSlider({ onChanged }: { onChanged?: () => void }) {
  const [stage, setStage] = useState<Stage | null>(null);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let active = true;
    discovery.stage().then((found) => {
      if (!active) return;
      setStage(found.stage);
      setLoaded(true);
    }, () => undefined);
    return () => { active = false; };
  }, []);
  if (!loaded) return <div className="stage" aria-hidden="true" />;

  async function choose(next: Stage) {
    const before = stage;
    setStage(next);
    try {
      await discovery.setStage(next);
      onChanged?.();
    } catch (e) {
      setStage(before);
      notify((e as Error).message);
    }
  }

  const at = STAGES.findIndex((item) => item.value === stage);
  return (
    <div className="stage">
      <div className="stage-slider" role="radiogroup" aria-label="Roles for">
        {at >= 0 && <span className="stage-thumb" style={{ transform: `translateX(${at * 100}%)` }} />}
        {STAGES.map((item) => (
          <label key={item.value} className={item.value === stage ? "chosen" : undefined}>
            <input type="radio" name="stage" checked={item.value === stage} onChange={() => void choose(item.value)} />
            {item.label}
          </label>
        ))}
      </div>
      <span className="small muted">{STAGES[at]?.about ?? "Choose who the roles should be for."}</span>
    </div>
  );
}
