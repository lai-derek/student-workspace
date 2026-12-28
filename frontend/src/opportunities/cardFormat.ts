const NON_WAGE_RE =
  /\b(?:raised|raising|series\s+[a-z]|seed\s+round|pre-?seed|fundrais\w*|venture\s+capital|vc[- ]backed|backed\s+by|valuation|valued\s+at|market\s+cap|arr|revenue|funding|investors?|invested|grant|million|billion|wellness|health\s+(?:insurance|stipend|benefit)|dental|vision|401\(?k\)?|retirement|match(?:ing)?|reimbursement|allowance|tuition|commuter|transit|gym|fitness|meal|food|equipment|home\s+office|wfh|learning|education|professional\s+development|relocation|housing|travel|sign-?on|signing|bonus|equity|stock|rsu|options|prize|award|registration|ticket|fee|per\s+diem)\b|\$\s*\d+(?:\.\d+)?\s*[mb]\b/i;

const UNCERTAIN_PAY_RE =
  /\b(?:up\s+to|estimated?|approx(?:\.|imately)?|around|targeted|ote|on-?target|commission|potential|could\s+(?:be|earn|pay)|may\s+(?:be|earn|pay)|tbd|to\s+be\s+determined|doe|competitive|commensurate|varies|unpaid|volunteer)\b/i;

const BENEFITS_RE = /\bbenefits?\b/i;
const WAGE_LABEL_RE = /\b(?:salary|wage|hourly|base\s+pay|compensation)\b/i;

const CURRENCY = String.raw`(?:US?\$|\$|€|£|(?:USD|CAD|EUR|GBP)\s*\$?)`;
const AMOUNT = String.raw`(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)(?:\s*k\b)?`;
const PAY_RANGE = `${CURRENCY}\\s*${AMOUNT}(?:\\s*(?:-|–|—|to)\\s*(?:${CURRENCY})?\\s*${AMOUNT})?(?:\\s*(?:USD|CAD|EUR|GBP))?`;
const SUFFIX_UNIT =
  String.raw`(?:/\s*(?:hr|hour|wk|week|mo|month|yr|year|annum)\b|\b(?:per\s+(?:hour|hr|week|wk|month|mo|year|yr|annum)|an\s+hour|a\s+(?:week|month|year)|hourly|weekly|bi-?weekly|monthly|annually|annual(?:\s+(?:salary|base|pay|rate|stipend))?)\b)`;

// "$50/hr - $70/hr": each end of the range has its own unit.
const UNIT_RANGE = `${CURRENCY}\\s*${AMOUNT}\\s*${SUFFIX_UNIT}\\s*(?:-|–|—|to)\\s*${PAY_RANGE}\\s*${SUFFIX_UNIT}`;
const SUFFIX_PAY_RE = new RegExp(`(${UNIT_RANGE}|${PAY_RANGE}\\s*${SUFFIX_UNIT})`, "i");
const PREFIX_UNIT_PAY_RE = new RegExp(
  `\\b(hourly|weekly|bi-?weekly|monthly|annual(?:ly)?)\\b(?:\\s+(?:pay|rate|wage|salary|base|stipend))?(?:\\s*(?:is|of|:|-|–))?\\s*(${PAY_RANGE})`,
  "i",
);

const UNIT_NORMALIZED: Record<string, string> = {
  hourly: "/hr",
  weekly: "/week",
  biweekly: "/biweekly",
  "bi-weekly": "/biweekly",
  monthly: "/month",
  annual: "/year",
  annually: "/year",
};

function nonzeroPay(span: string): boolean {
  const numbers = span.match(/\d+(?:,\d{3})*(?:\.\d+)?/g) ?? [];
  return numbers.some((value) => Number(value.replaceAll(",", "")) > 0);
}

function cleanPayContext(before: string, span: string, after: string): boolean {
  if (/\b(?:million|billion)\b|\d\s*[mb]\b/i.test(`${span} ${after}`)) return false;
  const immediateAfter = after.split(/\b(?:plus|and|with)\b|,/i, 1)[0] ?? "";
  if (NON_WAGE_RE.test(before) || NON_WAGE_RE.test(immediateAfter)) return false;
  if (UNCERTAIN_PAY_RE.test(before) || UNCERTAIN_PAY_RE.test(immediateAfter)) return false;
  const hasWageLabel = WAGE_LABEL_RE.test(before);
  if ((BENEFITS_RE.test(before) && !hasWageLabel) || BENEFITS_RE.test(immediateAfter)) return false;
  return nonzeroPay(span);
}

/** Pay in one short form: "$50 per hour - $70 per hour" is "$50–$70/hr". */
export function shortPay(pay: string): string {
  return pay
    // "30 - 35 USD per hour" and "USD 30" are dollars like "$30".
    .replace(/(?<![\d$.,])(\d[\d,.]*[kK]?)(\s*(?:-|–|—|\bto\b)\s*)(\d[\d,.]*[kK]?)\s*USD\b/g, "$$$1$2$$$3")
    .replace(/(?<![\d$.,])(\d[\d,.]*[kK]?)\s*USD\b/g, "$$$1")
    .replace(/\bUSD\s*\$?(?=\d)/g, "$")
    .replace(/(\$\d[\d,.]*[kK]?)\s*USD\b/g, "$1")
    .replace(/(\$\d[\d,]*)\.00\b/g, "$1")
    .replace(/(\d[kK]?)\s*(?:\/\s*|per\s+|an?\s+)(hour|hr|week|wk|month|mo|year|yr|annum)\b/gi, (_all, amount: string, unit: string) =>
      amount + { h: "/hr", w: "/week", m: "/month", y: "/year", a: "/year" }[unit[0].toLowerCase()])
    .replace(/(\d[kK]?)(?:\/\w+)?\s*(?:-|–|—|\bto\b)\s*(?=\$?\d)/g, "$1–");
}

export function reliablePay(text: string | null | undefined): string | null {
  if (!text || !text.trim()) return null;
  for (const rawSentence of text.split(/[\n;]+|(?<!\d)\.(?!\d)/)) {
    const sentence = rawSentence.trim();
    if (!sentence) continue;
    if (BENEFITS_RE.test(sentence) && /^benefits?\b/i.test(sentence) && !WAGE_LABEL_RE.test(sentence)) continue;
    for (const rawClause of sentence.split(/,\s+(?=[A-Za-z])/)) {
      const clause = rawClause.trim();
      if (!clause) continue;
      const suffixMatch = SUFFIX_PAY_RE.exec(clause);
      if (suffixMatch) {
        const span = suffixMatch[1].replace(/\s+/g, " ").trim();
        const before = clause.slice(0, suffixMatch.index);
        const after = clause.slice(suffixMatch.index + suffixMatch[0].length);
        if (cleanPayContext(before, span, after)) return shortPay(span);
      }
      const prefixMatch = PREFIX_UNIT_PAY_RE.exec(clause);
      if (prefixMatch) {
        const unit = UNIT_NORMALIZED[prefixMatch[1].toLowerCase()];
        const amount = prefixMatch[2].replace(/\s+/g, " ").trim();
        const before = clause.slice(0, prefixMatch.index);
        const after = clause.slice(prefixMatch.index + prefixMatch[0].length);
        if (unit && cleanPayContext(before, amount, after)) return shortPay(`${amount}${unit}`);
      }
    }
  }
  return null;
}

const RESPONSIBILITY_LABEL_RE =
  /(?:(?:key|primary|role|your|core)\s+)?responsibilities|what\s+you(?:'|’)ll\s+(?:do|be\s+doing|work\s+on)|what\s+you\s+will\s+(?:do|be\s+doing|work\s+on)|about\s+the\s+(?:role|position|internship|job)|the\s+role|(?:role|position|job)\s+(?:overview|summary|description)|in\s+this\s+role|day\s+to\s+day|your\s+impact|duties|projects/i;

/** Text from a public list without its bold markers. */
export const plain = (text: string) => text.replace(/\*\*/g, "");

function clipText(text: string, limit: number): string | null {
  let normalized = plain(text).replace(/\s+/g, " ").trim();
  // A bulleted list run together on one line: "- Build boards - Test them".
  if (/^[-•] /.test(normalized)) normalized = normalized.slice(2).replace(/ [-•] (?=[A-Z])/g, " · ");
  if (!normalized) return null;
  if (normalized.length <= limit) return normalized;
  const clipped = normalized.slice(0, limit - 3).trimEnd();
  const space = clipped.lastIndexOf(" ");
  const boundary = space > 20 ? clipped.slice(0, space).replace(/[ ,;:-]+$/, "") : clipped;
  return `${boundary || clipped}...`;
}

const LISTED_RE = /^Status:.*\bOrganization:/s;

/** Some public lists put a whole entry in labelled fields; the card already shows the rest of them. */
function listedEntry(raw: string): string | null {
  const field = (name: string) => new RegExp(
    `\\b${name}:\\s*(.+?)(?=\\s+(?:Amount|Eligibility|Deadline|Type|Location|Date Posted|State|Field):|$)`, "s",
  ).exec(raw)?.[1] ?? null;
  return field("Type") ?? field("Eligibility");
}

/** Requirements with each heading once: they are stored with their heading repeated above every item. */
export function requirementLines(text: string): string {
  if (LISTED_RE.test(text)) {
    // One labelled field a line, without those the page shows anyway.
    return text.split(/\s+(?=(?:Organization|Role|Program|Amount|Eligibility|Deadline|Type|Location|Date Posted|State|Field):\s)/)
      .filter((field) => !/^(?:Status|Organization|Location|Date Posted|State):/.test(field.trim()))
      .map((field) => field.replace(/\s*—\s*$/, "").trim()).join("\n");
  }
  const seen = new Set<string>();
  // A bold word at the start of a sentence is stored on a line of its own: "Ownership", then ": you lead".
  return text.replace(/\s*\n\s*(?=[:;,] )/g, "").split("\n").filter((line) => {
    const key = line.trim().toLowerCase();
    if (key && seen.has(key)) return false;
    seen.add(key);
    return true;
  }).map((line) => line.replace(/^\s*[-–*] /, "• ")).join("\n");
}

const SMALL_WORDS = new Set(["a", "an", "and", "as", "at", "for", "in", "is", "of", "on", "or", "the", "to", "we", "with", "you"]);

/** Whether a line of a posting titles the lines below it: short, capitalized or ending in a colon,
 * with a sentence or a bullet next. */
export function isHeading(line: string, next: string | undefined): boolean {
  const title = line.trim();
  const below = next?.trim() ?? "";
  if (!title || title.length > 60 || /^[•\-–*]|[.,;]$|\d/.test(title) || !(below.length > 60 || below.startsWith("•"))) return false;
  return title.endsWith(":") || title.split(/\s+/).every((word, i) => (i > 0 && SMALL_WORDS.has(word.toLowerCase())) || /^[^a-z]/.test(word));
}

/** A posting saved with an application: headings once, and no excerpt at the end that only repeats its start. */
export function savedPosting(text: string): string {
  const flat = (value: string) => value.replace(/\s+/g, " ").trim();
  const at = text.lastIndexOf("\n\n");
  const tail = at > 0 ? flat(text.slice(at)).replace(/(?:\.{3}|…)$/, "").trim() : "";
  const own = tail && flat(text.slice(0, at)).startsWith(tail) ? text.slice(0, at) : text;
  // The site's own button is not part of the posting.
  return plain(requirementLines(own.replace(/^[ \t]*apply(?: now)?[ \t]*\n/gim, "")));
}

/** What the posting says about the role, or null when the stored excerpt only repeats the requirements. */
export function roleExcerpt(excerpt: string | null | undefined, requirements: string | null | undefined): string | null {
  const flat = (text: string) => text.replace(/\s+/g, " ").trim();
  const own = flat(excerpt ?? "");
  if (!own) return null;
  return requirements && flat(requirements).startsWith(own.replace(/(?:\.{3}|…)$/, "").trim()) ? null : excerpt!.trim();
}

/** A list stored as one line ("- Build boards - Test them") with each bullet on its own line again. */
export function bulletLines(text: string): string {
  return /^[-•] /.test(text)
    ? text.replace(/ ([-•]) (?=[A-Z0-9])/g, "\n$1 ").replace(/^[-•] /gm, "• ")
    : text;
}

/** The requirements alone, without the headings repeated above them. */
function requirementItems(text: string): string {
  const lines = text.split("\n").map((line) => line.trim()).filter(Boolean);
  return lines.filter((line) => lines.indexOf(line) === lines.lastIndexOf(line)).join(" ");
}

export function workSummary(
  item: {
    work_summary?: string | null;
    description_excerpt?: string | null;
    requirements_text?: string | null;
  },
  limit = 220,
): string | null {
  if (item.work_summary?.trim()) return clipText(item.work_summary, limit);
  const raw = roleExcerpt(item.description_excerpt, item.requirements_text) ?? requirementItems(item.requirements_text ?? "");
  if (!raw) return null;
  if (LISTED_RE.test(raw)) return clipText(listedEntry(raw) ?? "", limit);
  const labeled = new RegExp(`(?:^|\\n)\\s*(?:${RESPONSIBILITY_LABEL_RE.source})\\s*:?\\s+(.+)`, "is").exec(raw);
  if (labeled?.[1]) return clipText(labeled[1], limit);
  const stripped = raw.replace(new RegExp(`^(?:${RESPONSIBILITY_LABEL_RE.source})\\s*:\\s*`, "i"), "");
  return clipText(stripped, limit);
}

/** Screening's own wording, by how it starts, in a student's words. An empty one is left out. */
const CHECKS: [string, string][] = [
  ["Requirements have not been captured", "The requirements weren't collected. Read them on the posting."],
  ["Personal relevance is unclear", ""],
  ["Opportunity type is unresolved", ""],
  ["Configure interest keywords", ""],
  ["Work location has not been captured", "Where the work is"],
  ["Confirm location or relocation feasibility", "Whether you could work there"],
  ["Confirm short program duration", "Travel"],
  ["Confirm institution location", "Which colleges can apply"],
  ["Confirm geographic and work-authorization", "Whether remote work is allowed where you live"],
  ["Confirm the exact work-authorization", "Work authorization"],
  ["Confirm additional security-clearance", "Security clearance"],
  ["Clarify graduation restriction", "Graduation date"],
  ["Check whether your major", "Major"],
  ["Clarify whether the degree requirement", "Degree"],
  ["Clarify whether the source's degree options", "Degree"],
  ["Confirm completed degrees", "Degree"],
  ["Confirm professional-school", "Degree"],
  ["Confirm whether class standing", "Class year"],
  ["Confirm completed study duration", "Credits completed"],
  ["Confirm term-time work", "Whether you can work during the term"],
  ["Confirm the applicable GPA", "GPA requirement"],
  ["Confirm required coursework", "Required courses"],
  ["Confirm experience requirement", "Experience"],
];
const QUOTED_CHARACTERS = 160;

/** What to check about a role, each once and short: the posting itself stands below. */
export function thingsToCheck(questions: string[]): string[] {
  const shown = new Map<string, string>();
  for (const question of questions) {
    const label = CHECKS.find(([start]) => question.startsWith(start))?.[1];
    if (label === "") continue;
    const at = question.indexOf(": ");
    let quote = at > 0 && !label?.startsWith("Whether") ? plain(question.slice(at + 2)).replace(/\s+/g, " ").trim() : "";
    // A listing's whole entry, not a sentence: only who can apply matters here.
    if (/^Status:/i.test(quote)) quote = /\bEligibility:\s*(.+)/i.exec(quote)?.[1] ?? "";
    // Pay that depends on the degree says nothing about who can apply.
    if (label === "Degree" && /\$\s?\d/.test(quote)) continue;
    if (quote.length > QUOTED_CHARACTERS) quote = `${quote.slice(0, quote.lastIndexOf(" ", QUOTED_CHARACTERS))}…`;
    const name = label ?? (at > 0 ? question.slice(0, at) : question);
    // One sentence can answer two questions; it's quoted once.
    if (quote && [...shown.values()].some((line) => line.endsWith(`: ${quote}`))) quote = "";
    if (!shown.has(name)) shown.set(name, quote ? `${name}: ${quote}` : name);
  }
  return [...shown.values()];
}

const WHY: Record<string, string> = {
  "location-match": "In a place you chose",
  "student-language": "Open to enrolled students",
  "major-mentioned": "Names your major",
  "graduation-window-match": "Fits your graduation date",
};

// What screening found against a role. The words left out are the screening's own message.
const AGAINST: Record<string, string> = {
  "location-outside-regions": "Outside the places you chose",
  "remote-outside-preference": "Remote, which you left out",
  "source-closed": "The source says it's closed",
  "experienced-role": "",
  "graduate-degree-required": "",
  "experience-mismatch": "",
  "term-time-outside-preference": "",
};

/** What speaks against a role, for Worth checking. */
export function reasonsAgainst(reasons: { code?: string; message: string }[]): string[] {
  return reasons.filter((reason) => (reason.code ?? "") in AGAINST).map((reason) => AGAINST[reason.code!] || reason.message);
}

/** Why a role could fit, in a few words each. The chosen stage is what the list already shows. */
export function reasonsToFit(reasons: { code?: string; message: string; evidence?: string | null }[]): string[] {
  return reasons.filter((reason) => reason.code !== "opportunity-focus-match" && !((reason.code ?? "") in AGAINST)).map((reason) =>
    reason.code === "interest-match" && reason.evidence ? `Matches ${reason.evidence}` : WHY[reason.code ?? ""] ?? reason.message);
}
