// Links between the parts of one application page. Nothing here leaves the page: a part
// is reached by its anchor, and what a link asks for travels in the search or the state.

export type PageSection =
  | "prepare"
  | "form"
  | "form-map"
  | "answers"
  | "attachments"
  | "confirm"
  | "documents"
  | "tailoring"
  | "wording"
  | "resume"
  | "posting"
  | "submissions";

const application = (id: string) => `/applications/${encodeURIComponent(id)}`;

/** An anchor on the application page. */
export function sectionHref(applicationId: string, section: PageSection): string {
  return `${application(applicationId)}#${section}`;
}

/** The page of the wording review at `/review/wording?request=…`, opened inline on its application. */
export function inlineWordingHref(applicationId: string, reviewUrl: string): string {
  return `${application(applicationId)}?wording=${encodeURIComponent(reviewUrl)}#wording`;
}

/** The request and version a wording review URL names, or null if it is not one. */
export function parseWordingUrl(url: string): { request: string; version?: string } | null {
  try {
    const parsed = new URL(url, "http://local.invalid");
    if (parsed.pathname !== "/review/wording") return null;
    const request = parsed.searchParams.get("request");
    if (!request) return null;
    const version = parsed.searchParams.get("version") ?? undefined;
    return { request, version };
  } catch {
    return null;
  }
}

/** The résumé list in selection mode: choosing a row selects it and returns to the application. */
export function resumePickerHref(applicationId: string, jobId?: string): string {
  const params = new URLSearchParams({ pick: applicationId });
  if (jobId) params.set("job", jobId);
  return `/resumes?${params.toString()}`;
}
