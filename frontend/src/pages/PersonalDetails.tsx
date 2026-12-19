import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { request } from "../api";
import { Button, Card, ErrorNote, Field } from "../kit";
import ReusableFacts from "./ReusableFacts";

interface Detail {
  id: string;
  label: string;
  kind: "text" | "multiline" | "email" | "date" | "pdf";
  value: string;
  present: boolean;
  may_include: boolean;
}

interface Details {
  revision: string | null;
  error: string | null;
  fields: Detail[];
}

interface Finding {
  kind: string;
  label: string;
  count: number;
}

const endpoint = "/api/personal-details";

function encodePdf(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(new Error("The transcript could not be read."));
    reader.readAsDataURL(file);
  });
}

function DetailEditor({ detail, busy, canReplace, save }: {
  detail: Detail;
  busy: boolean;
  canReplace: boolean;
  save: (id: string, mayInclude: boolean, value?: string | null) => Promise<void>;
}) {
  const [value, setValue] = useState(detail.value);
  const [mayInclude, setMayInclude] = useState(detail.may_include);
  const [file, setFile] = useState<File>();
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      if (file && file.size > 8_000_000) throw new Error("Choose a transcript PDF under 8 MB.");
      const next = detail.kind === "pdf" ? (file ? await encodePdf(file) : undefined) : value;
      await save(detail.id, mayInclude, next);
      setFile(undefined);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The personal detail could not be saved.");
    }
  }

  return (
    <form onSubmit={submit}>
      <Field label={detail.label}>
        {detail.kind === "pdf" ? (
          <input type="file" accept="application/pdf,.pdf" onChange={(event) => setFile(event.target.files?.[0])} />
        ) : detail.kind === "multiline" ? (
          <textarea value={value} onChange={(event) => setValue(event.target.value)} rows={2} maxLength={1000} />
        ) : (
          <input type={detail.kind} value={value} onChange={(event) => setValue(event.target.value)} maxLength={1000} />
        )}
      </Field>
      {detail.kind === "pdf" && detail.present && <p className="small">Encrypted transcript saved.</p>}
      <label>
        <input type="checkbox" checked={mayInclude} onChange={(event) => setMayInclude(event.target.checked)} />
        May be included in applications
      </label>
      <div className="row">
        <Button type="submit" disabled={busy || !canReplace || (detail.kind === "pdf" ? !file && !detail.present : !value.trim())}>
          Save {detail.label.toLowerCase()}
        </Button>
        {detail.present && (
          <Button disabled={busy} onClick={() => {
            setError(null);
            void save(detail.id, false, null).then(() => {
              setValue("");
              setMayInclude(false);
              setFile(undefined);
            }, (reason: Error) => setError(reason.message));
          }}>Remove</Button>
        )}
      </div>
      <ErrorNote error={error} />
    </form>
  );
}

export default function PersonalDetails() {
  const [details, setDetails] = useState<Details>();
  const [error, setError] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [pasted, setPasted] = useState("");
  const [findings, setFindings] = useState<Finding[]>();

  function load() {
    request<Details>("GET", endpoint).then(setDetails, (reason: Error) => setError(reason.message));
  }
  useEffect(load, []);

  async function save(id: string, mayInclude: boolean, value?: string | null) {
    if (!details) return;
    setBusy(true);
    setNotice("");
    try {
      setDetails(await request<Details>("POST", endpoint + "/" + id, {
        revision: details.revision, may_include: mayInclude, value, replace_unreadable: confirmed,
      }));
      setConfirmed(false);
      setNotice(value === null ? "Removed." : "Saved.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <h1>Personal details</h1>
      <Link to="/workspace">Back to Workspace</Link>
      <ReusableFacts />
      <ErrorNote error={error ?? details?.error ?? null} />
      {notice && <p role="status">{notice}</p>}
      <Card title="Application details">
        <p>Windows encrypts these details for your account. The assistant uses placeholders for them.</p>
        {details?.error && <label>
          <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          Replace the unreadable file when I save a new value
        </label>}
        {!details && !error && <p role="status">Loading personal details…</p>}
        {details?.fields.map((field) => (
          <DetailEditor key={field.id} detail={field} save={save} busy={busy} canReplace={!details.error || confirmed} />
        ))}
      </Card>
      <Card title="Check imported text">
        <Field label="Pasted text" hint="Checks for Social Security, card, and routing number patterns locally.">
          <textarea value={pasted} onChange={(event) => { setPasted(event.target.value); setFindings(undefined); }}
            rows={4} maxLength={80_000} />
        </Field>
        <Button disabled={!pasted.trim()} onClick={() => {
          setError(null);
          void request<{ findings: Finding[] }>("POST", endpoint + "/inspect", { text: pasted })
            .then((result) => { setPasted(""); setFindings(result.findings); },
              (reason: Error) => setError(reason.message));
        }}>Check text</Button>
        {findings && <div role="status">{findings.length ? (
          <ul>{findings.map((finding) => <li key={finding.kind}>{finding.label} ({finding.count})</li>)}</ul>
        ) : "No supported patterns found."}</div>}
      </Card>
    </>
  );
}
