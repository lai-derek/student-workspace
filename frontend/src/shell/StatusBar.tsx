import { effectiveLabel, useModelChoice } from "../modelChoice";

/** The bottom bar: the live connection and model; activity and Assistant join it in wave 5. */
export default function StatusBar() {
  const { view } = useModelChoice({ load: false });
  const label = effectiveLabel(view);
  return (
    <footer className="statusbar" aria-label="Status">
      <span>{label ? `Model ${label}` : "AI model not loaded"}</span>
      <span className="statusbar-spacer" />
    </footer>
  );
}
