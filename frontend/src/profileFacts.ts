import { request } from "./api";

/** Reusable facts (names, current city and country, public links), saved once in Profile. */
export interface Fact {
  key: string;
  label: string;
  value: string;
  source: "student" | "profile_links" | "resume" | null;
  updated_at?: string | null;
}
export interface FactsView {
  facts: Fact[];
}
export type RememberResult =
  | { status: "saved"; key: string; undo: string; previous: string | null }
  | { status: "conflict"; key: string; profile_value: string; application_value: string }
  | { status: "kept_local" | "unchanged"; key: string };

const base = "/api/profile/facts";
export const profileFacts = {
  read: () => request<FactsView>("GET", base),
  correct: (key: string, value: string) => request<FactsView>("POST", base, { key, value }),
  remember: (body: { key: string; value: string; application_id: string; scope?: "profile" | "application"; replace?: boolean }) =>
    request<RememberResult>("POST", base + "/remember", body),
  undo: (key: string, token: string) => request<FactsView>("POST", base + "/undo", { key, token }),
};

/** The student's name as Profile has it. Some people keep their whole name in the first field. */
export async function savedName(): Promise<string> {
  const { facts } = await profileFacts.read();
  const value = (key: string) => facts.find((fact) => fact.key === key)?.value.trim() ?? "";
  const [given, family] = [value("given_name"), value("family_name")];
  return given.toLowerCase().endsWith(` ${family.toLowerCase()}`) ? given : `${given} ${family}`.trim();
}
