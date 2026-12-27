import { request } from "./api";
import { notify } from "./notifications";

/** Saves a file in Downloads and says so. A failed request throws its reason and saves nothing. */
export async function saveFile(url: string, name: string): Promise<void> {
  const response = await fetch(url, { credentials: "same-origin" });
  if (!response.ok) {
    const data = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail ?? `${response.status} ${response.statusText}`);
  }
  // The desktop window's own download can stop and ask, or do nothing, so the app writes the file.
  const saved = await request<{ name: string }>("POST", `/api/downloads?name=${encodeURIComponent(name)}`, await response.blob());
  const show = () => {
    request("POST", `/api/downloads/show?name=${encodeURIComponent(saved.name)}`)
      .catch((e: Error) => notify(e.message, { tone: "error" }));
  };
  notify(`Saved to Downloads: ${saved.name}`, { ms: 8000, action: { label: "Show in folder", run: show } });
}
