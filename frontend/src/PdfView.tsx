// A read-only PDF: every page drawn by pdf.js at the width of its container.
import * as pdfjs from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useRef, useState } from "react";

pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;

export default function PdfView({ url }: { url: string }) {
  const container = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    let task: ReturnType<typeof pdfjs.getDocument> | null = null;
    setError(null);
    (async () => {
      const response = await fetch(url, { credentials: "same-origin", signal: controller.signal });
      if (!response.ok) {
        const data = (await response.json().catch(() => ({}))) as { detail?: string };
        throw new Error(data.detail ?? `${response.status} ${response.statusText}`);
      }
      task = pdfjs.getDocument({ data: new Uint8Array(await response.arrayBuffer()) });
      const doc = await task.promise;
      const width = Math.max((container.current?.clientWidth ?? 600) - 4, 200);
      const ratio = window.devicePixelRatio || 1;
      const canvases: HTMLCanvasElement[] = [];
      for (let n = 1; n <= doc.numPages; n++) {
        if (cancelled) break;
        const page = await doc.getPage(n);
        const scale = width / page.getViewport({ scale: 1 }).width;
        const viewport = page.getViewport({ scale: scale * ratio });
        const canvas = document.createElement("canvas");
        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);
        canvas.style.width = `${viewport.width / ratio}px`;
        canvas.className = "pdf-page";
        await page.render({ canvas, canvasContext: canvas.getContext("2d")!, viewport }).promise;
        canvases.push(canvas);
      }
      await task.destroy();
      if (!cancelled) container.current?.replaceChildren(...canvases);
    })().catch((e: Error) => {
      if (!cancelled && e.name !== "AbortError") {
        container.current?.replaceChildren();
        setError(e.message);
      }
    });
    return () => {
      cancelled = true;
      controller.abort();
      void task?.destroy().catch(() => {});
    };
  }, [url]);

  return (
    <>
      {error && <p role="alert">This PDF can't be shown: {error}</p>}
      <div className="pdf-view" ref={container} />
    </>
  );
}
