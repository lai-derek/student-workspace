import { useNavigate } from "react-router";
import { useBackGuard } from "./backGuard";

/** The bar above the page: Back and Forward, and (from wave 5) search. */
export default function TopBar({ onSearch }: { onSearch?: () => void }) {
  const navigate = useNavigate();
  // Back never leaves the app: it's disabled on the app's first page, where Alt+Left and the
  // mouse back button are held too.
  const canGoBack = useBackGuard();
  return (
    <header className="topbar">
      <button type="button" className="icon-btn" aria-label="Back" title="Back (Alt+Left)" disabled={!canGoBack}
        onClick={() => canGoBack && navigate(-1)}>←</button>
      <button type="button" className="icon-btn" aria-label="Forward" title="Forward (Alt+Right)" onClick={() => navigate(1)}>→</button>
      {onSearch && (
        <button type="button" className="topbar-search" onClick={onSearch} aria-keyshortcuts="Control+K">
          Search <kbd>Ctrl K</kbd>
        </button>
      )}
    </header>
  );
}
