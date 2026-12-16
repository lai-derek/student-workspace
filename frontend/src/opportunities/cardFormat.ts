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

const SUFFIX_PAY_RE = new RegExp(`(${PAY_RANGE}\\s*${SUFFIX_UNIT})`, "i");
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
        if (cleanPayContext(before, span, after)) return span;
      }
      const prefixMatch = PREFIX_UNIT_PAY_RE.exec(clause);
      if (prefixMatch) {
        const unit = UNIT_NORMALIZED[prefixMatch[1].toLowerCase()];
        const amount = prefixMatch[2].replace(/\s+/g, " ").trim();
        const before = clause.slice(0, prefixMatch.index);
        const after = clause.slice(prefixMatch.index + prefixMatch[0].length);
        if (unit && cleanPayContext(before, amount, after)) return `${amount}${unit}`;
      }
    }
  }
  return null;
}

const RESPONSIBILITY_LABEL_RE =
  /(?:(?:key|primary|role|your|core)\s+)?responsibilities|what\s+you(?:'|’)ll\s+(?:do|be\s+doing|work\s+on)|what\s+you\s+will\s+(?:do|be\s+doing|work\s+on)|about\s+the\s+(?:role|position|internship|job)|the\s+role|(?:role|position|job)\s+(?:overview|summary|description)|in\s+this\s+role|day\s+to\s+day|your\s+impact|duties|projects/i;

function clipText(text: string, limit: number): string | null {
  const normalized = text.replace(/\s+/g, " ").trim();
  if (!normalized) return null;
  if (normalized.length <= limit) return normalized;
  const clipped = normalized.slice(0, limit - 3).trimEnd();
  const space = clipped.lastIndexOf(" ");
  const boundary = space > 20 ? clipped.slice(0, space).replace(/[ ,;:-]+$/, "") : clipped;
  return `${boundary || clipped}...`;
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
  const raw = item.description_excerpt?.trim() || item.requirements_text?.trim();
  if (!raw) return null;
  const labeled = new RegExp(`(?:^|\\n)\\s*(?:${RESPONSIBILITY_LABEL_RE.source})\\s*:?\\s+(.+)`, "is").exec(raw);
  if (labeled?.[1]) return clipText(labeled[1], limit);
  const stripped = raw.replace(new RegExp(`^(?:${RESPONSIBILITY_LABEL_RE.source})\\s*:\\s*`, "i"), "");
  return clipText(stripped, limit);
}
