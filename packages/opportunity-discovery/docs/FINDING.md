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
Products, Careers and Contact pages it links to. Sites that need a sign-in are skipped, and
Wellfound, angel.co, Work at a Startup and ycombinator.com are never read automatically.
A search snippet never confirms a vacancy: an opening counts only when the company's own
careers page or hiring board lists a role title with its own posting link, a hiring-board
page, or apply, location or job-type details beside it. Team and culture headings such as
"Our Engineering Team" never count. Each company says why its opening status is what it is:

| What you see | Why |
| --- | --- |
| Opening on the employer's site | A role is listed with structural evidence. |
| No opening found: the page says so | The careers page says there are no openings, such as "No internship openings". |
| No opening found: none listed | The careers page was read and lists no role. |
| No opening found: closed only | The only roles found are marked closed or filled. |
| Opening unknown: check the page | A role-like title with nothing showing it's open. |
| Opening unknown: couldn't be read | The careers page failed or was blocked. |
| From an earlier read | The latest read failed; the last successful facts and their date are kept, and nothing is upgraded. |

Two requisitions that share a title stay two roles when their own links or requisition
numbers differ. Pay a company states for everyone is never copied onto a role. A verified
role's own posting is read, within the run's limits, for its qualifications section; a
company page never supplies a role's requirements. Pay, size and hiring are shown only when
a page states them.

Without a key you can still enter a company's website under **Enter a company website**.

## Explanations

Each result lists what supports it, what is unknown and what conflicts with your filters
or profile, citing the posting's words and the project or profile field behind each match.
Required and preferred qualifications are kept apart, and a missing preferred skill never
rules a result out. "No evidence yet" means your records don't show something, not that
you can't do it. For a company, the notes describe how it relates to your interests, never
whether you qualify. There is no match percentage.

## Skills in these results

After a search, **Skills in these results** shows up to three skills that recur in the
roles it found, each as a count with its denominator, such as "Python · 4 of 6 roles".
Only roles whose own posting states requirements are counted; the panel says how many
roles were left out and why (companies without a posting, closed, from an earlier read,
duplicates, no stated requirements). A skill counts once per role, required wins over
preferred, and negated wording such as "no Python needed" never counts. The counts
describe this search's roles only, never the job market or every job at a company. With
fewer than three usable roles the list is hidden and the panel says so.

Open a skill to see the roles behind it, the posting's words, whether it was required or
preferred, and whether your profile or projects mention it. **View related opportunities**
narrows the list to those roles. **Track skill** adds it to **Skills to explore**, a private
list that keeps the roles that motivated each skill. Tracking a skill twice adds new roles,
not a second copy; a posting that expires stays listed; removing a skill keeps its roles.
A tracked skill never counts as experience and never changes ranking, your profile or a
résumé. Counting uses no AI and sends nothing anywhere.

## Saving

Open a result and choose **Save opportunity** or **Save company**.

- A saved role joins Opportunities with its search source. If its employer is already in
  Outreach, the role is linked to that company.
- A saved company joins Outreach once. An existing company keeps its contacts, notes,
  links and history.
- Saving never starts an application or sends anything, and never asks for a project idea.
- Saving twice makes nothing new. Undo removes only what the save created and you haven't
  worked on since.

Ideas saved by earlier versions stay under **Saved ideas**. For new project ideas, choose
**Suggest project ideas** in the Assistant: it suggests a few small experiments only when you
ask, as plans, never as experience, and you choose whether to keep one.

## Found it elsewhere

Under **Opportunities → Add a posting → Found it on Google, Handshake, Wellfound or Work at a
Startup**, the app opens Google's job search (with generic role and place words only),
Handshake, Wellfound and Work at a Startup in your own browser. It never reads those sites.
Bring back what you found: the company, role, optional link, deadline and private notes,
with where you found it. A link alone doesn't confirm an opening. The same employer posting
found on two sites is one role listing both; a different requisition at the same company
stays separate. These four shortcuts are not data sources and are never counted as feeds.

## What you'll see when something goes wrong

Observed in the synthetic tests (`tests/test_web_search.py`, `tests/test_elsewhere.py`):

- **Web search off or no key:** local results only, with a note that web search is off or
  needs `EXA_API_KEY`; you can still enter a company's website.
- **No results:** the search says web search found nothing for the same filters.
- **Service outage, rate limit or timeout:** local results stay; the source says what
  happened; nothing becomes closed or empty.
- **Partial results:** results found before the stop are kept and the search is marked
  partial.
- **Offline:** local search, saving, skill counts and skills to explore all work without a
  network or AI connection.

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
