// The live preview: pdf.js draws each page; transparent boxes over each bullet and
// entry (positions from the server) make the PDF clickable. Click selects, double-click edits.
// A page's boxes always come from the render that drew it: after a wording change the old page
// stays on screen until the new one is drawn, and its boxes stay with it, so the selected
// highlight never sits on the old position over the new text (or the new position over the old).
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Box, Preview } from "../api";

/** What one page holder shows now: the PDF and scale it was drawn from and that render's boxes. */
interface DrawnPage {
  pdf: string;
  scale: number;
  boxes: Record<string, Box>;
}

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

function decode(base64: string): Uint8Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return bytes;
}

export default function PdfPreview({
  preview,
  marginIn,
  selected,
  editing,
  onSelect,
  onEdit,
  renderEditor,
  onError,
  stale = false,
}: {
  preview: Preview;
  marginIn: number;
  selected: string | null;
  editing: string | null;
  onSelect: (id: string) => void;
  onEdit: (id: string) => void;
  renderEditor: (id: string) => ReactNode;
  onError?: (message: string) => void;
  /** A newer preview is on its way (the résumé changed): hide the selected highlight until it is drawn. */
  stale?: boolean;
}) {
  const container = useRef<HTMLDivElement>(null);
  const holders = useRef<(HTMLDivElement | null)[]>([]);
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const [width, setWidth] = useState(600);
  const [drawn, setDrawn] = useState<(DrawnPage | undefined)[]>([]);
  const previewRef = useRef(preview);
  previewRef.current = preview;

  useLayoutEffect(() => {
    const el = container.current;
    if (!el) return;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth - 24));
    observer.observe(el);
    setWidth(el.clientWidth - 24);
    return () => observer.disconnect();
  }, []);

  const scale = Math.max(width, 200) / preview.page_width;

  useEffect(() => {
    let cancelled = false;
    const pdf = preview.pdf_base64;
    const boxes = previewRef.current.boxes;
    const task = pdfjs.getDocument({ data: decode(pdf) });
    (async () => {
      const doc = await task.promise;
      const ratio = window.devicePixelRatio || 1;
      for (let n = 1; n <= doc.numPages; n++) {
        if (cancelled) break;
        const page = await doc.getPage(n);
        if (cancelled) break;
        const viewport = page.getViewport({ scale: scale * ratio });
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.style.width = `${viewport.width / ratio}px`;
        canvas.style.height = `${viewport.height / ratio}px`;
        await page.render({ canvas, canvasContext: canvas.getContext("2d")!, viewport }).promise;
        // Swap only when drawn, so the page never flashes blank between edits.
        if (!cancelled) {
          holders.current[n - 1]?.replaceChildren(canvas);
          const index = n - 1;
          setDrawn((pages) => {
            const next = pages.slice(0, doc.numPages);
            next[index] = { pdf, scale, boxes };
            return next;
          });
        }
      }
      await task.destroy();
    })().catch((error: Error) => {
      if (!cancelled) {
        if (onErrorRef.current) onErrorRef.current(error.message || "Preview failed");
        else console.error("preview failed", error);
      }
    });
    return () => {
      cancelled = true;
      void task.destroy().catch(() => {});
    };
  }, [preview.pdf_base64, scale]);

  const right = preview.page_width - marginIn * 72;
  const place = (box: Box, at = scale) => ({
    left: (box.x - 8) * at,
    top: (box.top - 3) * at,
    width: (right - box.x + 12) * at,
    height: Math.max((box.bottom - box.top + 1) * at, 14),
  });
  // The boxes for what each holder shows. A newer preview of the same PDF keeps its own boxes;
  // a page not drawn yet has none, so nothing is highlighted on a blank or outdated page.
  const shown = (index: number): { boxes: Record<string, Box>; scale: number } | null => {
    const page = drawn[index];
    if (!page) return null;
    return { boxes: page.pdf === preview.pdf_base64 ? preview.boxes : page.boxes, scale: page.scale };
  };

  return (
    <div className="preview" ref={container}>
      {Array.from({ length: preview.pages }, (_, index) => (
        <div
          key={index}
          className="preview-page"
          style={{ width: preview.page_width * scale, height: preview.page_height * scale }}
        >
          <div ref={(el) => void (holders.current[index] = el)} />
          {Object.entries(shown(index)?.boxes ?? {})
            .filter(([, box]) => box.page === index + 1)
            .map(([id, box]) => (
              <div
                key={id}
                className={`hit ${selected === id && !stale ? "selected" : ""}`}
                style={place(box, shown(index)?.scale)}
                title="Click to select, double-click to edit"
                data-id={id}
                onClick={() => onSelect(id)}
                onDoubleClick={() => onEdit(id)}
              />
            ))}
          {editing && preview.boxes[editing]?.page === index + 1 && (
            <div
              className="inline-editor"
              style={{ ...place(preview.boxes[editing]), height: "auto", minWidth: 320 }}
              onClick={(e) => e.stopPropagation()}
            >
              {renderEditor(editing)}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
