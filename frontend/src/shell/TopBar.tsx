import { useNavigate } from "react-router";

/** The bar above the page: Back and Forward, and (from wave 5) search. */
export default function TopBar({ onSearch }: { onSearch?: () => void }) {
  const navigate = useNavigate();
  return (
    <header className="topbar">
      <button type="button" className="icon-btn" aria-label="Back" title="Back (Alt+Left)" onClick={() => navigate(-1)}>←</button>
      <button type="button" className="icon-btn" aria-label="Forward" title="Forward (Alt+Right)" onClick={() => navigate(1)}>→</button>
      {onSearch && (
        <button type="button" className="topbar-search" onClick={onSearch} aria-keyshortcuts="Control+K">
          Search <kbd>Ctrl K</kbd>
        </button>
      )}
    </header>
  );
}
