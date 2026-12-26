import type { ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import { Link } from "react-router";
import remarkGfm from "remark-gfm";

const PAGES = /^\/(?:home|opportunities|applications|resumes|workspace|profile|settings|assistant)(?:[/?#]|$)/;

function anchor({ href = "", children }: { href?: string; children?: ReactNode }) {
  if (PAGES.test(href)) return <Link to={href}>{children}</Link>;
  if (/^https?:\/\//i.test(href)) return <a href={href} target="_blank" rel="noreferrer">{children}</a>;
  return <>{children}</>;
}

/**
 * The Assistant's Markdown. Links to the app's own pages open here and others in the browser.
 * Pictures aren't loaded: fetching one would tell its server something without the student's say.
 */
export default function Markdown({ text }: { text: string }) {
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) => anchor({ href, children }),
          img: ({ alt }) => <>{alt}</>,
          table: ({ children }) => <div className="table-scroll"><table>{children}</table></div>,
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
}
