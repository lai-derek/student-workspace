import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import { ApiError } from "../api";
import { useAskHere } from "../askHere";
import { useConversation, working } from "../conversation";
import { Button, ErrorNote, Field, Menu } from "../kit";
import { useOnSectionReturn } from "../sectionVisibility";
import { setUnsaved } from "../unsaved";
import { day } from "./parts";
import FindPanel from "../finder/FindPanel";
import {
  followUpStatuses,
  outreach,
  type Company,
  type CompanyDetails,
  type CompanySummary,
  type Contact,
  type ContactFields,
  type Draft,
  type DraftDestination,
  type FollowUp,
  type LinkKind,
  type MessageContent,
  type MessageFields,
  type RecordLink,
} from "./outreachClient";

type Save = (operation: () => Promise<Company>, notice: string) => Promise<boolean>;

function fieldValues(event: FormEvent<HTMLFormElement>) {
  event.preventDefault();
  const data = new FormData(event.currentTarget);
  return (name: string) => String(data.get(name) ?? "");
}

function today() {
  const date = new Date();
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

export default function Outreach() {
  const [companies, setCompanies] = useState<CompanySummary[]>();
  const [params] = useSearchParams();
  const linkedCompany = params.get("company");
  const [selected, setSelected] = useState<string | undefined>(() => linkedCompany ?? undefined);
  const location = useLocation();
  // A link to a company selects it, even the same one twice. A sidebar return
  // keeps the student's own selection.
  useEffect(() => {
    if (linkedCompany && !location.state?.restored) setSelected(linkedCompany);
  }, [linkedCompany, location.key]);
  const [company, setCompany] = useState<Company>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [finding, setFinding] = useState(params.get("find") === "1");
  const active = selected ?? companies?.[0]?.id;

  useEffect(() => {
    const controller = new AbortController();
    outreach.companies(controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setCompanies(result.companies);
      },
      (e: Error) => { if (!controller.signal.aborted) setError(e.message); },
    );
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!active || company?.id === active) return;
    const controller = new AbortController();
    outreach.company(active, controller.signal).then(setCompany, (e: Error) => {
      if (!controller.signal.aborted) setError(e.message);
    });
    return () => controller.abort();
  }, [active, company?.id]);

  useOnSectionReturn(() => {
    const fail = (e: Error) => setError(e.message);
    outreach.companies().then((result) => setCompanies(result.companies), fail);
    if (company) outreach.company(company.id).then(setCompany, fail);
  });

  const save: Save = async (operation, message) => {
    setBusy(true);
    setError(null);
    setNotice("");
    try {
      const saved = await operation();
      setCompany(saved);
      setCompanies((list) => [...(list ?? []).filter((item) => item.id !== saved.id), saved]);
      setSelected(saved.id);
      setNotice(message);
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  };

  function select(id: string) {
    setError(null);
    setNotice("");
    setSelected(id);
  }

  const sorted = [...(companies ?? [])].sort((a, b) =>
    (a.follow_up_on ?? "9999-12-31").localeCompare(b.follow_up_on ?? "9999-12-31") ||
    a.name.localeCompare(b.name),
  );
  return (
    <section aria-label="Outreach">
      <div className="row">
        <span className="grow" />
        <Button aria-expanded={finding} onClick={() => setFinding(!finding)}>{finding ? "Close search" : "Find companies"}</Button>
        {active === ""
          ? <Button disabled={busy} onClick={() => setSelected(undefined)}>Cancel</Button>
          : <Button variant="primary" disabled={busy || !companies} onClick={() => select("")}>Add company</Button>}
      </div>
      {finding && <FindPanel companiesOnly onCompanyAdded={() => void outreach.companies().then((result) => setCompanies(result.companies), () => undefined)} />}
      <ErrorNote error={error} />
      {notice && <p className="small" role="status">{notice}</p>}
      <div className="studio">
        <div className="studio-left card">
          {!companies && !error && <p className="muted">Loading Outreach…</p>}
          {companies?.length === 0 && <p className="muted">Add a company to track contacts and follow-ups.</p>}
          {sorted.map((item) => (
            <button
              key={item.id}
              type="button"
              className={`opportunity ${item.id === active ? "selected" : ""}`}
              aria-pressed={item.id === active}
              disabled={busy}
              onClick={() => select(item.id)}
            >
              <strong>{item.name}</strong>
              <span className="small muted">
                {followUpStatuses[item.status]}{item.watched && " · Watching"}
                {item.follow_up_on && ` · ${item.follow_up_on < today() ? "Overdue since" : "Follow up"} ${day(item.follow_up_on)}`}
              </span>
            </button>
          ))}
        </div>
        {active === "" && (
          <div className="card">
            <h3>New company</h3>
            <CompanyForm busy={busy} onSave={(fields) => save(() => outreach.create(fields), "Company added.")} />
          </div>
        )}
        {active && (company?.id === active
          ? <CompanyPanel key={company.id} company={company} save={save} busy={busy}
            refresh={() => save(() => outreach.company(active), "Recipient refreshed. Check the email address before opening the draft.")}
          />
          : !error && <p className="muted">Loading company…</p>)}
      </div>
    </section>
  );
}

function CompanyForm({ company, busy, onSave }: {
  company?: CompanyDetails;
  busy: boolean;
  onSave: (fields: CompanyDetails) => Promise<boolean>;
}) {
  return (
    <form onSubmit={(event) => {
      const value = fieldValues(event);
      void onSave({ name: value("name"), website: value("website"), location: value("location"), watched: value("watched") === "on" });
    }}>
      <Field label="Company name"><input name="name" autoFocus={!company} defaultValue={company?.name} required maxLength={200} /></Field>
      <Field label="Website"><input name="website" type="text" defaultValue={company?.website} maxLength={500} /></Field>
      <Field label="Location"><input name="location" defaultValue={company?.location} maxLength={500} /></Field>
      <label>
        <input type="checkbox" name="watched" defaultChecked={company?.watched} /> Prioritize this company on Home
      </label>
      <p><Button type="submit" variant="primary" disabled={busy}>Save company</Button></p>
    </form>
  );
}

function CompanyPanel({ company, save, busy, refresh }: {
  company: Company;
  save: Save;
  busy: boolean;
  refresh: () => Promise<boolean>;
}) {
  const { id, contacts, history } = company;
  const [contactId, setContactId] = useState("");
  const [draftEdits, setDraftEdits] = useState<Record<string, Draft>>({});
  const latestMessageOn = history.reduce((latest, message) => message.on > latest ? message.on : latest, "");
  const contact = contacts.find((item) => item.id === contactId) ?? contacts[0];
  const [addingContact, setAddingContact] = useState(false);
  const [editingMessage, setEditingMessage] = useState<string>();
  const askHere = useAskHere();
  const busyReplies = working(useConversation());
  // The contact being written to and the draft they had before.
  const writing = useRef<Contact | null>(null);
  useEffect(() => {
    const to = writing.current;
    if (busyReplies || !to) return;
    writing.current = null;
    void outreach.company(id).then((fresh) => {
      const written = fresh.contacts.find((item) => item.id === to.id)?.draft;
      // A question instead of a draft stays open in the chat; a finished draft isn't left under it.
      if (!written?.body || written.body === to.draft.body) return;
      window.dispatchEvent(new Event("close-assistant"));
      return save(async () => fresh, "Read the draft before you send it.");
    }, () => undefined);
  }, [busyReplies]); // eslint-disable-line react-hooks/exhaustive-deps

  /** The Assistant writes the email and saves it as this contact's draft. */
  function writeForMe(to: Contact) {
    const ask = `Write a short email to ${to.name}${to.role && `, ${to.role},`} at ${company.name} about working there, `
      + "using what you know about me and the company, and save it as their draft in Outreach.";
    if (!askHere(ask)) return;
    setDraftEdits(({ [to.id]: _typed, ...others }) => others);
    writing.current = to;
  }

  return (
    <div className="card">
      <h3>{company.name}</h3>
      {company.location && <p>{company.location}</p>}
      {company.website && <p><a href={company.website} target="_blank" rel="noreferrer">Company website</a></p>}
      <details>
        <summary>Edit company</summary>
        <CompanyForm company={company} busy={busy} onSave={(fields) => save(() => outreach.edit(id, fields), "Company saved.")} />
      </details>
      <hr />
      <h3>Contacts</h3>
      {!contacts.length && !addingContact && <p className="muted">Add who you want to email.</p>}
      {contacts.map((item) => (
        <details key={item.id}>
          <summary>{item.name}{item.role && ` · ${item.role}`}</summary>
          <ContactForm contact={item} busy={busy} onSave={(fields) => save(() => outreach.contact(id, fields, item.id), "Contact saved.")} />
        </details>
      ))}
      {addingContact ? (
        <ContactForm busy={busy} onSave={async (fields) => {
          if (await save(() => outreach.contact(id, fields), "Contact added.")) setAddingContact(false);
        }}>
          <Button disabled={busy} onClick={() => setAddingContact(false)}>Cancel</Button>
        </ContactForm>
      ) : <div style={{ marginTop: 8 }}><Button disabled={busy} onClick={() => setAddingContact(true)}>Add contact</Button></div>}
      {contact && (
        <>
          <hr />
          <div className="row">
            <h3 className="grow">Email {contact.name}</h3>
            <Button size="small" onClick={() => writeForMe(contact)}>Write it for me</Button>
          </div>
          {contacts.length > 1 && (
            <Field label="Draft recipient">
              <select value={contact.id} onChange={(event) => setContactId(event.target.value)}>
                {contacts.map((item) => <option key={item.id} value={item.id}>{item.name}{item.email && ` (${item.email})`}</option>)}
              </select>
            </Field>
          )}
          <DraftForm
            key={contact.id}
            contact={contact}
            busy={busy}
            draft={draftEdits[contact.id] ?? contact.draft}
            onChange={(draft) => setDraftEdits((edits) => ({ ...edits, [contact.id]: draft }))}
            handoff={(draft, destination) => outreach.openDraft(id, contact.id, {
              ...draft, recipient: contact.email, destination,
            })}
            onRefresh={async () => {
              setDraftEdits((edits) => ({ ...edits, [contact.id]: edits[contact.id] ?? contact.draft }));
              return refresh();
            }}
            onSave={async (draft) => {
              if (await save(() => outreach.draft(id, contact.id, draft), "Draft saved.")) {
                setDraftEdits((edits) => {
                  const remaining = { ...edits };
                  delete remaining[contact.id];
                  return remaining;
                });
              }
            }}
            onSent={async (draft) => {
              const sent = await save(async () => {
                await outreach.message(id, {
                  contact_id: contact.id, on: today(), direction: "sent",
                  subject: draft.subject, text: draft.body, outcome: "", follow_up_on: null,
                });
                return outreach.draft(id, contact.id, { subject: "", body: "" }); // it's in the history now
              }, "Recorded as sent. Home reminds you to follow up in 14 days.");
              if (sent) setDraftEdits((edits) => ({ ...edits, [contact.id]: { subject: "", body: "" } }));
            }}
          />
          <hr />
          <h3>Follow-up</h3>
          <form key={`${company.status}/${company.follow_up_on}`} onSubmit={(event) => {
            const value = fieldValues(event);
            const fields = { status: value("status") as FollowUp["status"], follow_up_on: value("on") || null };
            void save(() => outreach.followUp(id, fields), "Follow-up saved.");
          }}>
            <div className="row">
              <Field label="Status">
                <select name="status" defaultValue={company.status}>
                  {Object.entries(followUpStatuses).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
                </select>
              </Field>
              <Field label="Remind me on"><input name="on" type="date" defaultValue={company.follow_up_on ?? ""} /></Field>
              <Button type="submit" disabled={busy}>Save</Button>
            </div>
          </form>
          <hr />
          <h3>Messages</h3>
          <details>
            <summary>Add a message you sent or received</summary>
            <MessageForm contacts={contacts} latestMessageOn={latestMessageOn} busy={busy}
              onSave={(fields) => save(() => outreach.message(id, fields), "Message recorded.")} />
          </details>
          {[...history].reverse().sort((a, b) => b.on.localeCompare(a.on)).map((message) => (
            <section key={message.id}>
              <h4>{message.direction === "sent" ? "Sent to" : "Received from"} {contacts.find((item) => item.id === message.contact_id)?.name ?? "Unknown contact"} · {day(message.on)}</h4>
              {editingMessage === message.id ? (
                <form aria-label="Edit history entry" onSubmit={async (event) => {
                  const fields = messageContent(fieldValues(event));
                  if (await save(() => outreach.editMessage(id, message.id, fields), "History entry saved.")) {
                    setEditingMessage(undefined);
                  }
                }}>
                  <MessageTextFields initial={message} />
                  <Button type="submit" disabled={busy}>Save history entry</Button>
                  <Button disabled={busy} onClick={() => setEditingMessage(undefined)}>Cancel</Button>
                </form>
              ) : (
                <>
                  {message.subject && <p><strong>{message.subject}</strong></p>}
                  {message.text && <p className="message-text">{message.text}</p>}
                  {message.outcome && <p>{message.outcome}</p>}
                  <Button disabled={busy || editingMessage !== undefined} onClick={() => setEditingMessage(message.id)}>
                    Edit history entry
                  </Button>
                </>
              )}
            </section>
          ))}
        </>
      )}
      <hr />
      <RecordLinks company={company} save={save} busy={busy} />
    </div>
  );
}

function ContactForm({ contact, busy, onSave, children }: {
  contact?: Contact;
  busy: boolean;
  onSave: (fields: ContactFields) => Promise<unknown>;
  children?: ReactNode;
}) {
  return (
    <form onSubmit={(event) => {
      const value = fieldValues(event);
      void onSave({ name: value("name"), role: value("role"), email: value("email"), source: value("source") });
    }}>
      <Field label="Contact name"><input name="name" autoFocus={!contact} defaultValue={contact?.name} required maxLength={200} /></Field>
      <Field label="Role"><input name="role" defaultValue={contact?.role} maxLength={500} /></Field>
      <Field label="Email"><input name="email" type="email" defaultValue={contact?.email} maxLength={254} /></Field>
      <Field label="How you met"><input name="source" defaultValue={contact?.source} maxLength={500} /></Field>
      <div className="row">
        <Button type="submit" disabled={busy}>{contact ? "Save contact" : "Create contact"}</Button>
        {children}
      </div>
    </form>
  );
}

function DraftForm({ contact, busy, draft, onChange, handoff, onRefresh, onSave, onSent }: {
  contact: Contact;
  busy: boolean;
  draft: Draft;
  onChange: (draft: Draft) => void;
  handoff: (draft: Draft, destination: DraftDestination) => Promise<unknown>;
  onRefresh: () => Promise<boolean>;
  onSave: (draft: Draft) => Promise<void>;
  onSent: (draft: Draft) => Promise<void>;
}) {
  const [copyState, setCopyState] = useState<{ text: string; copied: boolean }>();
  const [opening, setOpening] = useState(false);
  const [openError, setOpenError] = useState<Error | null>(null);
  const staleRecipient = openError instanceof ApiError && openError.status === 409;
  const filled = Boolean(draft.subject.trim() || draft.body.trim());
  const edited = draft.subject !== (contact.draft?.subject ?? "") || draft.body !== (contact.draft?.body ?? "");
  useEffect(() => setUnsaved(`outreach/${contact.id}`, "an outreach email", edited), [contact.id, edited]);
  async function copy() {
    const text = [contact.email && `To: ${contact.email}`, `Subject: ${draft.subject}`, "", draft.body]
      .join("\n").trimStart();
    try {
      await navigator.clipboard.writeText(text);
      setCopyState({ text, copied: true });
    } catch {
      setCopyState({ text, copied: false });
    }
  }
  async function open(destination: DraftDestination) {
    setOpening(true);
    setOpenError(null);
    setCopyState(undefined);
    try {
      await handoff(draft, destination);
      if (destination === "copy") await copy();
    } catch (e) {
      setOpenError(e as Error);
    } finally {
      setOpening(false);
    }
  }
  return (
    <form onSubmit={(event) => { event.preventDefault(); void onSave(draft); }}>
      <Field label="Draft subject">
        <input value={draft.subject} disabled={busy || opening} maxLength={500} onChange={(event) => {
          onChange({ ...draft, subject: event.target.value });
          setCopyState(undefined);
        }} />
      </Field>
      <Field label="Draft message">
        <textarea value={draft.body} disabled={busy || opening} rows={6} maxLength={32000} onChange={(event) => {
          onChange({ ...draft, body: event.target.value });
          setCopyState(undefined);
        }} />
      </Field>
      <p className="small muted">
        Gmail opens with this filled in. Check it and send it there, then press I sent this.
      </p>
      <div className="row">
        <Button variant="primary" disabled={!filled || !contact.email || busy || opening || staleRecipient}
          onClick={() => void open("gmail")}>Open in Gmail</Button>
        <Button disabled={!filled || busy || opening} onClick={() => void onSent(draft)}>I sent this</Button>
        <Button type="submit" disabled={busy || opening}>Save draft</Button>
        <Menu label="More for this draft">
          <button type="button" disabled={!filled || busy || opening || staleRecipient} onClick={() => void open("copy")}>Copy draft</button>
          <button type="button" disabled={!filled || !contact.email || busy || opening || staleRecipient}
            onClick={() => void open("mail-client")}>Open in mail client</button>
        </Menu>
      </div>
      <ErrorNote error={openError?.message ?? null} onClose={staleRecipient ? undefined : () => setOpenError(null)} />
      {staleRecipient && (
        <Button disabled={busy} onClick={async () => {
          if (await onRefresh()) {
            setOpenError(null);
            setCopyState(undefined);
          }
        }}>Refresh recipient</Button>
      )}
      {filled && !contact.email && <p className="small muted">Add an email address to open this draft in Gmail or your mail client.</p>}
      {copyState?.copied && <p className="small" role="status">Draft copied.</p>}
      {copyState && !copyState.copied && (
        <Field label="Select and copy this draft"><textarea readOnly value={copyState.text} rows={5} onFocus={(event) => event.target.select()} /></Field>
      )}
    </form>
  );
}

function messageContent(value: (name: string) => string): MessageContent {
  return { subject: value("subject"), text: value("text"), outcome: value("outcome") };
}

function MessageTextFields({ initial }: { initial?: MessageContent }) {
  return (
    <>
      <Field label="Message subject"><input name="subject" defaultValue={initial?.subject} maxLength={500} /></Field>
      <Field label="Message text"><textarea name="text" defaultValue={initial?.text} maxLength={32000} rows={3} /></Field>
      <Field label="Outcome"><input name="outcome" defaultValue={initial?.outcome} maxLength={500} /></Field>
    </>
  );
}

function MessageForm({ contacts, latestMessageOn, busy, onSave }: {
  contacts: Contact[];
  latestMessageOn: string;
  busy: boolean;
  onSave: (fields: MessageFields & { follow_up_on: string | null }) => Promise<boolean>;
}) {
  // A new key empties the form once its message is saved.
  const [round, setRound] = useState(0);
  const [on, setOn] = useState(today);
  const backfill = Boolean(on && on < latestMessageOn);
  return (
    <form key={round} onSubmit={(event) => {
      const value = fieldValues(event);
      void onSave({
        contact_id: value("contact"), on: value("on"), direction: value("direction") as MessageFields["direction"],
        ...messageContent(value), follow_up_on: value("next") || null,
      }).then((saved) => {
        if (saved) { setRound(round + 1); setOn(today()); }
      });
    }}>
      <div className="filters">
        <Field label="Contact">
          <select name="contact" defaultValue={contacts[0]?.id}>
            {contacts.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
          </select>
        </Field>
        <Field label="Direction">
          <select name="direction" defaultValue="received">
            <option value="received">Received</option>
            <option value="sent">Sent</option>
          </select>
        </Field>
        <Field label="Message date"><input name="on" type="date" value={on} onChange={(event) => setOn(event.target.value)} required /></Field>
      </div>
      <MessageTextFields />
      <Field label="Follow-up after this message" hint={backfill
        ? "Older messages leave the current status and follow-up as they are."
        : "14 days after a sent message, unless you pick a date."}>
        <input name="next" type="date" disabled={backfill} />
      </Field>
      <Button type="submit" disabled={busy}>Record message</Button>
    </form>
  );
}

function RecordLinks({ company, save, busy }: { company: Company; save: Save; busy: boolean }) {
  const [kind, setKind] = useState<LinkKind>("opportunity");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState({ text: "", offset: 0 });
  const [page, setPage] = useState<{ items: RecordLink[]; next_offset: number | null }>();
  const [error, setError] = useState<string | null>(null);
  const [target, setTarget] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    outreach.linkOptions(kind, query.text, query.offset, controller.signal).then(
      (result) => { if (!controller.signal.aborted) setPage(result); },
      (e: Error) => { if (!controller.signal.aborted) setError(e.message); },
    );
    return () => controller.abort();
  }, [kind, query]);

  function find(text: string, offset = 0) {
    setError(null);
    setPage(undefined);
    setTarget("");
    setQuery({ text, offset });
  }

  const choice = page?.items.find((item) => item.id === target);
  const linked = (item: RecordLink) => company.links.some((link) => link.kind === item.kind && link.id === item.id);
  return (
    <>
      <h3>Related roles and applications</h3>
      {company.links.map((item) => (
        <div className="row" key={`${item.kind}/${item.id}`}>
          <span className="grow">
            {item.label ? (
              <Link to={item.kind === "opportunity" ? `/opportunities?view=all&item=${item.id}` : `/applications/${item.id}`}>
                {item.label}
              </Link>
            ) : `Unavailable ${item.kind} (${item.id})`}
          </span>
          <Button size="small" disabled={busy} onClick={() => void save(() => outreach.link(company.id, item, false), "Link removed.")}>Remove link</Button>
        </div>
      ))}
      <ErrorNote error={error} />
      <details>
      <summary>Link one</summary>
      <form onSubmit={(event) => { event.preventDefault(); find(search); }}>
        <Field label="Record type">
          <select value={kind} onChange={(event) => { setKind(event.target.value as LinkKind); setSearch(""); find(""); }}>
            <option value="opportunity">Opportunity on your board</option>
            <option value="application">Application</option>
          </select>
        </Field>
        <div className="row">
          <Field label="Find a record"><input type="search" value={search} maxLength={200} onChange={(event) => setSearch(event.target.value)} /></Field>
          <Button type="submit">Search</Button>
        </div>
      </form>
      <div className="row">
        <Field label="Record to link">
          <select value={target} disabled={!page?.items.length} onChange={(event) => setTarget(event.target.value)}>
            <option value="">{page?.items.length ? "Choose a record" : page ? "No matching records" : "Loading records…"}</option>
            {page?.items.map((item) => (
              <option key={item.id} value={item.id} disabled={linked(item)}>{item.label ?? item.id}</option>
            ))}
          </select>
        </Field>
        <Button disabled={busy || !choice || linked(choice)} onClick={() => {
          if (choice) void save(() => outreach.link(company.id, choice, true), "Record linked.").then((saved) => {
            if (saved) setTarget("");
          });
        }}>Link record</Button>
      </div>
      <div className="row">
        {query.offset > 0 && <Button size="small" onClick={() => find(query.text, Math.max(0, query.offset - 25))}>Previous records</Button>}
        {page?.next_offset != null && <Button size="small" onClick={() => find(query.text, page.next_offset ?? 0)}>More records</Button>}
      </div>
      </details>
    </>
  );
}
