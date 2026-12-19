/** Small line icons for the sidebar, drawn on a 20×20 grid with the current text color. */
const paths: Record<string, string> = {
  home: "M3 9.5 10 3l7 6.5V17h-4.5v-5h-5v5H3z",
  opportunities: "M8.5 3.5a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM12.2 12.2 17 17",
  applications: "M4 3h12v14H4zM7 7h6M7 10h6M7 13h4",
  resumes: "M5 2.5h7l3 3V17.5H5zM12 2.5v3h3M8 9h5M8 12h5",
  assistant: "M3.5 4h13v9H9l-4 3.5V13H3.5z",
  workspace: "M2.5 5.5h6l1.5 2h7.5v9h-15z",
  profile: "M10 3a3.2 3.2 0 1 1 0 6.4A3.2 3.2 0 0 1 10 3zM4 17c.8-3.3 3.1-5 6-5s5.2 1.7 6 5",
  settings: "M10 7a3 3 0 1 1 0 6 3 3 0 0 1 0-6zM10 2v2.5M10 15.5V18M2 10h2.5M15.5 10H18M4.3 4.3l1.8 1.8M13.9 13.9l1.8 1.8M4.3 15.7l1.8-1.8M13.9 6.1l1.8-1.8",
  collapse: "M12.5 4 6.5 10l6 6",
  expand: "M7.5 4l6 6-6 6",
};

export function Icon({ name }: { name: string }) {
  return (
    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name] ?? paths.workspace} />
    </svg>
  );
}

/** The Student Workspace mark: a split window with a thin left divider and three short lines. */
export function BrandMark({ size = 22 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true">
      <rect x="2.5" y="3.5" width="19" height="17" rx="2.5" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M8.5 3.5v17" stroke="currentColor" strokeWidth="1.2" />
      <path d="M11.5 9h6M11.5 12h6M11.5 15h4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}
