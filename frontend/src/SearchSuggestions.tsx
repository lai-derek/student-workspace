/**
 * The suggestions Google returns with a Gemini web search, which it asks apps to show as they are.
 * They are Google's HTML, so they're drawn in a frame that can run nothing and reach nothing here;
 * a suggestion opens in the browser.
 */
export default function SearchSuggestions({ items }: { items?: string[] }) {
  return items?.map((html) => (
    <iframe
      key={html}
      className="search-suggestions"
      title="Google Search suggestions"
      sandbox="allow-popups allow-popups-to-escape-sandbox"
      srcDoc={`<!doctype html><base target="_blank"><body style="margin:0">${html}`}
    />
  ));
}
