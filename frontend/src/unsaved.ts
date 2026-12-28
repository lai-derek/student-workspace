// Text typed but not saved, told to the server so the window asks before closing over it.
import { request } from "./api";

const kept = new Map<string, string>();
let told = "";

function tell(where: string) {
  if (where === told) return;
  told = where;
  request("POST", "/api/app/unsaved", { where }).catch(() => undefined);
}

/** Marks one piece of text (`key`) in a place the student knows ("your cover letter") as unsaved or not. */
export function setUnsaved(key: string, where: string, unsaved: boolean) {
  if (unsaved) kept.set(key, where);
  else kept.delete(key);
  tell([...new Set(kept.values())].join(" and "));
}

/** A freshly loaded window has nothing unsaved, whatever the last one said. */
export function startUnsaved() {
  told = "?";
  tell("");
}
