// Save a file wherever the student chooses. Browsers without a save dialog download it as usual.

interface SavePicker {
  showSaveFilePicker?: (options: { suggestedName: string }) => Promise<{
    createWritable: () => Promise<{ write: (data: Blob) => Promise<void>; close: () => Promise<void> }>;
  }>;
}

export async function saveFile(url: string, name: string): Promise<void> {
  const suggestedName = name.replace(/[\\/:*?"<>|]/g, "-");
  const picker = (window as SavePicker).showSaveFilePicker;
  if (picker) {
    let handle;
    try {
      // Asked first: the dialog has to open while the click is still being handled.
      handle = await picker.call(window, { suggestedName });
    } catch (e) {
      if ((e as Error).name === "AbortError") return; // the student closed the dialog
      throw e;
    }
    const writable = await handle.createWritable();
    await writable.write(await fetchFile(url));
    await writable.close();
    return;
  }
  const link = document.createElement("a");
  const object = URL.createObjectURL(await fetchFile(url));
  link.href = object;
  link.download = suggestedName;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(object), 10_000);
}

async function fetchFile(url: string): Promise<Blob> {
  const response = await fetch(url, { credentials: "same-origin" });
  if (!response.ok) {
    const data = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new Error(data.detail ?? `${response.status} ${response.statusText}`);
  }
  return response.blob();
}
