# Finding roles and companies

Find roles and companies is a search you start from **Opportunities → Find roles and
companies**, from **Outreach → Find companies**, or by asking the Assistant. All three use
one search: start it in one place, switch tabs while it runs, and pick it up in another.

## What a search reads

Without web search, a search reads only what is already in your workspace: the roles the
collector gathered, the postings you added, the companies in Outreach and the companies an
earlier web search found. It never creates a company, job or application. Manual Outreach,
the existing filters and adding a posting work as before, without AI.

## Filters

Write what you're looking for, then choose **Read my request**. The app fills in editable
filters and labels where each came from:

- **Location**: a place you named wins. Otherwise the first region in your opportunity
  profile is used and labeled as such. Your home town is never assumed.
- **Term**: "this summer" and similar phrases are resolved to a season and year, and the
  app says how it read them.
- **Interests**: the words you name, or your profile's interest keywords when you ask for
  "my interests". These are the words web search would receive.

If nothing comes back, the app says what it searched and what it left out (closed,
another place, another term, dismissed).

## Web search

Web search looks beyond the collected boards for companies doing related work, including
ones with no posting. It uses Exa and is off until you turn it on.

1. Get an Exa API key yourself and set it as the `EXA_API_KEY` environment variable for
   the account that runs the app. The key is never written to the workspace. The app
   doesn't show a price; check Exa's current pricing first.
2. Tick **Also search the web**. Before you search, the app shows the exact queries it
   would send and its limits.

Only generic queries are sent: your approved interest words, the kind of work and a coarse
place. Your name, contact details, address, résumé, projects and your own words are never
sent, and every request is checked for them first; a request that would carry them is not
sent. Defaults: 6 searches of 10 results, up to 40 candidate companies, 10 companies read,
6 pages each, 100 calls. The hard ceilings are 15 searches, 100 candidates, 25 companies,
10 pages each and 250 calls. Cancel stops the run and keeps what it found.

Pages are read only from a company's own site and known hiring boards, and only the About,
Products, Careers and Contact pages it links to. Sites that need a sign-in are skipped.
A search snippet never confirms a vacancy: an opening counts only when the company's own
careers page lists it. A site read without an opening shows **No opening found in checked
sources**. A page that couldn't be read is unknown, and the last successful facts are kept
and marked stale. Pay, size and hiring are shown only when a page states them.

Without a key you can still enter a company's website under **Enter a company website**.

## Explanations

Each result lists what supports it, what is unknown and what conflicts with your filters
or profile, citing the posting's words and the project or profile field behind each match.
Required and preferred qualifications are kept apart, and a missing preferred skill never
rules a result out. "No evidence yet" means your records don't show something, not that
you can't do it. For a company, the notes describe how it relates to your interests, never
whether you qualify. There is no match percentage.

## Saving with a project idea

Open a result and answer **Could I build that skill into a project I already have?** Pick a
project from your résumé library or a standalone experiment, ask for a suggestion with your
chosen AI model, or write it yourself. Then choose **Save opportunity and idea**, **Save
company and idea** or save just the opportunity or company.

- A saved role joins Opportunities with its search source. If its employer is already in
  Outreach, the role is linked to that company.
- A saved company joins Outreach once. An existing company keeps its contacts, notes,
  links and history.
- The idea is a plan. It is never added to your résumé or profile as experience, and
  saving never starts an application or sends anything.
- Saving twice makes nothing new. An edit made from an older view is refused, and undo
  removes only what the save created and you haven't worked on since.

Saved ideas are listed under **Saved ideas** in the search panel.

## The synthetic exercise

The repository's exercise uses invented companies and a deterministic fake search and model.
Run it from this package's folder:

```
python -m pytest tests/test_finder_scenario.py -q -s
```

It prints observed counts for a local-only run and a combined run on the same data: source
counts, relevant results with their denominators, results beyond the boards, duplicates
combined, cited facts, unsupported claims, calls and elapsed time. The counts describe the
fixture only. They say nothing about how well live web search finds real employers, which
stays unverified until an authorized live run.
