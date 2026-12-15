import { request } from "../api";

export const followUpStatuses = {
  "not-contacted": "Not contacted",
  waiting: "Waiting",
  replied: "Replied",
  "check-back-later": "Check back later",
} as const;

export interface FollowUp {
  status: keyof typeof followUpStatuses;
  follow_up_on: string | null;
}

export interface CompanyDetails {
  name: string;
  website: string;
  location: string;
  watched?: boolean;
}

export interface CompanySummary extends CompanyDetails, FollowUp {
  id: string;
}

export interface ContactFields {
  name: string;
  role: string;
  email: string;
  source: string;
}

export interface Draft {
  subject: string;
  body: string;
}

export type DraftDestination = "gmail" | "mail-client" | "copy";

export interface Contact extends ContactFields {
  id: string;
  draft: Draft;
}

export interface MessageContent {
  subject: string;
  text: string;
  outcome: string;
}

export interface MessageFields extends MessageContent {
  contact_id: string;
  on: string;
  direction: "sent" | "received";
}

export type LinkKind = "opportunity" | "application";

export interface RecordLink {
  kind: LinkKind;
  id: string;
  label: string | null;
}

export interface Company extends CompanySummary {
  contacts: Contact[];
  history: (MessageFields & { id: string })[];
  links: RecordLink[];
}

const base = "/api/tools/opportunity-discovery/outreach";
function save(path: string, body: unknown) {
  return request<Company>("POST", base + path, body);
}

export const outreach = {
  companies: (signal?: AbortSignal) =>
    request<{ companies: CompanySummary[]; native_mail_client: boolean }>("GET", base, undefined, signal),
  company: (id: string, signal?: AbortSignal) => request<Company>("GET", `${base}/${id}`, undefined, signal),
  create: (body: CompanyDetails) => save("", body),
  edit: (id: string, body: CompanyDetails) => save(`/${id}`, body),
  followUp: (id: string, body: FollowUp) => save(`/${id}/follow-up`, body),
  contact: (id: string, body: ContactFields, contactId?: string) =>
    save(`/${id}/contacts${contactId ? `/${contactId}` : ""}`, body),
  draft: (id: string, contactId: string, body: Draft) => save(`/${id}/contacts/${contactId}/draft`, body),
  openDraft: (id: string, contactId: string, body: Draft & { recipient: string; destination: DraftDestination }) =>
    request<{ requested: boolean }>("POST", `${base}/${id}/contacts/${contactId}/open-draft`, body),
  message: (id: string, body: MessageFields & { follow_up_on: string | null }) => save(`/${id}/history`, body),
  editMessage: (id: string, messageId: string, body: MessageContent) => save(`/${id}/history/${messageId}`, body),
  link: (id: string, { kind, id: target }: RecordLink, linked: boolean) =>
    save(`/${id}/links`, { kind, id: target, linked }),
  linkOptions: (kind: LinkKind, search: string, offset: number, signal: AbortSignal) =>
    request<{ items: RecordLink[]; next_offset: number | null }>(
      "GET",
      `${base}/link-options?${new URLSearchParams({ kind, search, offset: String(offset) })}`,
      undefined,
      signal,
    ),
};
