import { Fragment, useEffect, useState } from "react";
import { Link, useParams } from "react-router";
import { request } from "../api";
import { Badge, Button, Card, ErrorNote, Field, words } from "../kit";
import { CopyDebugContextButton } from "./ApplicationParts";
import DraftDocument from "./DraftDocument";
import TailoredResume from "./TailoredResume";

type Source = "chatgpt" | "api_key";
interface Option {
  value: string;
  label: string;
  disabled: boolean;
}
interface FormField {
  id: string;
  label: string;
  action: string;
  kind: string;
  options: Option[];
  multiple: boolean;
  required: boolean;
  hidden: boolean;
  offscreen: boolean;
  disabled: boolean;
  voluntary: boolean;
  never_held: boolean;
  attestation: boolean;
  max_length: number | null;
  max_words?: number | null;
  step?: number | null;
  student_only?: boolean;
  agreement?: boolean;
  private: string | null;
  labelled_by_ai?: boolean;
}
interface Attachment {
  path: string;
  name: string;
  sha256: string;
}
interface ResumeMark {
  path: string | null;
  name?: string;
  version_id?: string;
  label?: string;
  marked: boolean;
}
interface Package {
  url: string;
  fields: FormField[];
  answers: Record<string, string>;
  files: Attachment[];
  uploads?: Record<string, string[]>;
  resume?: ResumeMark | null;
  submit_url?: string;
  warnings: string[];
}
interface DraftView {
  saved_url: string | null;
  hash: string | null;
  confirmed: boolean;
  valid?: boolean;
  package: Package | null;
  selectable_files: { path: string }[];
  resume_versions?: { version_id: string; label: string }[];
}
interface CopySheet {
  url: string;
  hash: string;
  answers: { id: string; label: string; answer: string; attestation: boolean }[];
  files: Attachment[];
}
interface BrowserRun {
  binding?: string;
  state: string;
  message?: string;
  differences?: { field: string; detail: string }[];
  notes?: string[];
  draft?: DraftView;
}
const manual = "[fill this in yourself]";

function unavailable(field: FormField) {
  if (field.never_held) return "Fill this in yourself";
  if (field.agreement) return "Check this yourself in the application browser";
  if (field.voluntary) return "Voluntary question";
  if (field.hidden) return "Hidden field";
  if (field.offscreen) return "Off-screen field";
  if (field.disabled) return "Disabled field";
  if (field.kind === "file") return "Attach a file";
  return "";
}

export default function DraftApplication() {
  const { applicationId = "" } = useParams();
  const base = "/api/applications/" + encodeURIComponent(applicationId) + "/drafting";
  const [view, setView] = useState<DraftView>();
  const [pending, setPending] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [edits, setEdits] = useState<Record<string, string>>({});
  const [files, setFiles] = useState<string[]>([]);
  const [fileFields, setFileFields] = useState<Record<string, string>>({});
  // The attachment the student marks as the résumé ("" for none); undefined keeps the saved choice.
  const [resumeMark, setResumeMark] = useState<string>();
  const [browser, setBrowser] = useState<BrowserRun>();
  const [sheet, setSheet] = useState<CopySheet>();
  const [sent, setSent] = useState(false);
  const [settings, setSettings] = useState<{ chatgpt: boolean; api_key: boolean }>();
  const [source, setSource] = useState<Source>("chatgpt");
  const [models, setModels] = useState<string[]>([]);
  const [model, setModel] = useState("");

  function show(value: DraftView) {
    setView(value);
    setEdits({});
    setFiles(value.package?.files.map((item) => item.path) ?? []);
    setFileFields(Object.fromEntries(Object.entries(value.package?.uploads ?? {}).flatMap(
      ([id, paths]) => paths.map((path) => [path, id]),
    )));
    setResumeMark(undefined);
    setSheet(undefined);
    setSent(false);
  }

  useEffect(() => {
    request<DraftView>("GET", base).then(show, (reason: Error) => setError(reason.message));
    request<{ chatgpt: boolean; api_key: boolean }>("GET", "/api/ai/settings").then((value) => {
      setSettings(value);
      if (!value.chatgpt && value.api_key) setSource("api_key");
    }, (reason: Error) => setError(reason.message));
  }, [base]);

  const connected = !!settings?.[source];
  useEffect(() => {
    let active = true;
    setModels([]);
    setModel("");
    if (connected) {
      request<{ models: string[] }>("GET", "/api/ai/models/" + source).then((value) => {
        if (active) {
          setModels(value.models);
          setModel(value.models.find((item) => item === "gpt-6.2-sol") ?? value.models[0] ?? "");
        }
      }, (reason: Error) => { if (active) setError(reason.message); });
    }
    return () => { active = false; };
  }, [connected, source]);

  async function perform(label: string, work: () => Promise<void>) {
    setPending(label);
    setError(null);
    setNotice("");
    try { await work(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "The application package could not be updated."); }
    finally { setPending(""); }
  }

  const current = view?.package;
  const uploadFields = current?.fields.filter((field) => field.kind === "file" &&
    !field.hidden && !field.disabled && !field.offscreen && !field.never_held) ?? [];
  const uploads: Record<string, string[]> = {};
  for (const path of files) {
    const id = fileFields[path];
    if (id) (uploads[id] ??= []).push(path);
  }
  const formActions = [...new Set(current?.fields.map((field) => field.action) ?? [])]
    .filter((action) => action && action !== current?.url);
  const savedResume = current?.resume?.path ?? "";
  const shownResume = resumeMark ?? (files.includes(savedResume) ? savedResume : "");
  const dirty = !!Object.keys(edits).length || JSON.stringify(files) !== JSON.stringify(current?.files.map((item) => item.path) ?? []) ||
    JSON.stringify(uploads) !== JSON.stringify(current?.uploads ?? {}) ||
    (resumeMark !== undefined && resumeMark !== savedResume);
  const busy = !!pending;
  const approved = !!view?.confirmed && !dirty && view.valid !== false;

  useEffect(() => {
    if (browser?.state !== "manual_submit" && browser?.state !== "unverified") return;
    const timer = window.setInterval(() => {
      request<BrowserRun>("GET", base + "/browser").then(setBrowser, () => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [base, browser?.state]);

  async function browserAction(action: string) {
    const selection = action === "start" && connected && model ? { source, model } : {};
    const result = await request<BrowserRun>("POST", base + "/browser/" + action, {
      binding: view?.hash, ...selection,
    });
    if (result.draft) show(result.draft);
    setBrowser(result);
    if (result.state === "submitted") setSheet(undefined);
  }

  return (
    <>
      <h1>Prepare application</h1>
      <div className="row" style={{ marginBottom: 12 }}>
        <Link to={"/applications/" + applicationId}>Back to the application</Link>
        <CopyDebugContextButton applicationId={applicationId} />
      </div>
      <ErrorNote error={error} />
      {pending && <p role="status">{pending}</p>}
      {notice && <p role="status">{notice}</p>}
      <Card title="Form">
        {view?.saved_url ? <p style={{ overflowWrap: "anywhere" }}>{view.saved_url}</p>
          : <p>Save the application’s form URL in Details first.</p>}
        <Button disabled={!view?.saved_url || busy} onClick={() => void perform("Scanning form…", async () => {
          show(await request<DraftView>("POST", base + "/scan", { url: view!.saved_url }));
        })}>Scan this URL</Button>
        <Button disabled={!view?.saved_url || busy} onClick={() => void perform("Opening the application browser…", async () => {
          setBrowser(await request<BrowserRun>("POST", base + "/browser/open"));
        })}>Open to sign in</Button>
        {browser?.state === "sign_in" && <>
          <p role="status">{browser.message ?? "Sign in yourself in the application browser if the site asks."}</p>
          <Button disabled={busy} onClick={() => void perform("Scanning the open form…", async () => {
            show(await request<DraftView>("POST", base + "/scan", { url: view!.saved_url, browser: true }));
          })}>Scan the open form</Button>
        </>}
      </Card>
      {settings?.chatgpt && settings.api_key && (
        <Field label="AI connection">
          <select value={source} onChange={(event) => setSource(event.target.value as Source)}>
            <option value="chatgpt">ChatGPT</option><option value="api_key">OpenAI API key</option>
          </select>
        </Field>
      )}
      {connected && <Field label="Model">
        <select value={model} onChange={(event) => setModel(event.target.value)}>
          {models.map((item) => <option key={item}>{item}</option>)}
        </select>
      </Field>}
      <TailoredResume endpoint={base + "/tailoring"} source={source} model={model} onSaved={() => {
        request<DraftView>("GET", base + "?refresh=1").then((updated) => setView((previous) => previous && ({
          ...previous, resume_versions: updated.resume_versions,
        })), (reason: Error) => setError(reason.message));
      }} />
      <DraftDocument endpoint={base + "/document"} source={source} model={model} onFilesChanged={() => {
        request<DraftView>("GET", base + "?refresh=1").then((updated) => setView((previous) => previous && ({
          ...previous, selectable_files: updated.selectable_files,
        })), (reason: Error) => setError(reason.message));
      }} />
      {current && (
        <>
          <Card title="Review answers">
            {current.warnings.map((warning) => <p key={warning} role="status">{warning}</p>)}
            {view?.valid === false && <p role="status">The saved link or personal details changed. Scan the current form or save the updated package before confirming.</p>}
            <div className="row">
              {connected ? (
                <Button disabled={!model || !view?.hash || dirty || busy} onClick={() => void perform("Drafting answers…", async () => {
                  show(await request<DraftView>("POST", base + "/draft", { source, model, binding: view!.hash }));
                })}>Draft answers</Button>
              ) : <Link to="/assistant">Connect AI to draft answers</Link>}
            </div>
            {current.fields.map((field) => {
              const value = edits[field.id] ?? current.answers[field.id] ?? "";
              const blocked = unavailable(field);
              const update = (text: string) => { setEdits({ ...edits, [field.id]: text }); setSheet(undefined); };
              const options = field.options.filter((item) => !item.disabled);
              return (
                <section key={field.id} className="comment">
                  <div className="row">
                    {field.attestation && <Badge tone="warning">Attestation</Badge>}
                    {field.required && <Badge tone="neutral">Required</Badge>}
                    {field.labelled_by_ai && <Badge tone="neutral">Label suggested by AI</Badge>}
                    {!!field.step && <Badge tone="neutral">{"Page " + field.step}</Badge>}
                    {field.student_only && <Badge tone="warning">You answer this</Badge>}
                  </div>
                  {blocked ? <p>{field.label} · {blocked}</p> : (
                    <Field label={field.label} hint={field.max_words ? "Limit " + field.max_words + " words"
                      : field.max_length == null ? words(field.kind) : "Limit " + field.max_length + " characters"}>
                      {field.private ? (
                        <select multiple={field.multiple} value={field.multiple ? value.split("\n") : value}
                          onChange={(event) => update(field.multiple
                            ? Array.from(event.target.selectedOptions, (option) => option.value).join("\n")
                            : event.target.value)}>
                          {!field.multiple && <option value="">Leave empty</option>}
                          <option value={"{{" + field.private + "}}"}>Use authorized {words(field.private)}</option>
                          <option value={manual}>Fill this in myself</option>
                        </select>
                      ) : options.length ? (
                        <select multiple={field.multiple} value={field.multiple ? value.split("\n") : value}
                          onChange={(event) => update(field.multiple
                            ? Array.from(event.target.selectedOptions, (option) => option.value).join("\n")
                            : event.target.value)}>
                          {!field.multiple && <option value="">Leave empty</option>}
                          {options.filter((item) => item.value).map((item, index) => (
                            <option key={index} value={item.value}>{item.label || item.value}</option>
                          ))}
                          {!field.multiple && value && !options.some((item) => item.value === value) &&
                            <option value={value}>{value}</option>}
                        </select>
                      ) : field.kind === "checkbox" ? (
                        <select value={value} onChange={(event) => update(event.target.value)}>
                          <option value="">Leave blank</option>
                          <option value="Check">Check</option>
                          <option value="Leave unchecked">Leave unchecked</option>
                        </select>
                      ) : (
                        <textarea value={value} rows={2} maxLength={field.max_length ?? 60000}
                          onChange={(event) => update(event.target.value)} />
                      )}
                    </Field>
                  )}
                </section>
              );
            })}
          </Card>
          <Card title="Attachments">
            {view?.selectable_files.map(({ path }) => (
              <div key={path}>
                <label><input type="checkbox" checked={files.includes(path)} onChange={(event) => {
                  setFiles(event.target.checked ? [...files, path] : files.filter((item) => item !== path));
                  setSheet(undefined);
                }} /> {path === "{{transcript}}" ? "Authorized transcript" : path}</label>
                {files.includes(path) && uploadFields.length > 0 && (
                  <Field label={"Upload field for " + (path === "{{transcript}}" ? "transcript" : path)}>
                    <select value={fileFields[path] ?? ""} onChange={(event) => {
                      setFileFields({ ...fileFields, [path]: event.target.value });
                      setSheet(undefined);
                    }}>
                      <option value="">Choose a field</option>
                      {uploadFields.map((field) => <option key={field.id} value={field.id}>{field.label}</option>)}
                    </select>
                  </Field>
                )}
                {current.files.find((item) => item.path === path)?.sha256 && (
                  <div className="small"><code>{current.files.find((item) => item.path === path)?.sha256}</code></div>
                )}
              </div>
            ))}
            {view?.selectable_files.length === 0 && <p>No application files available to attach.</p>}
            {view?.resume_versions?.map((version) => (
              <Button key={version.version_id} disabled={busy}
                onClick={() => void perform("Saving the résumé PDF…", async () => {
                  const result = await request<DraftView & { attached: string }>("POST", base + "/resume-pdf", {
                    version_id: version.version_id,
                  });
                  setView((previous) => previous && ({
                    ...previous, selectable_files: result.selectable_files, resume_versions: result.resume_versions,
                  }));
                  if (!files.includes(result.attached)) setFiles([...files, result.attached]);
                  setSheet(undefined);
                })}>Attach PDF of {version.label}</Button>
            ))}
            {files.some((path) => path !== "{{transcript}}") && (
              <Field label="Résumé in this package"
                hint={current.resume && !current.resume.marked && resumeMark === undefined ? "Chosen by the app" : undefined}>
                <select value={shownResume} onChange={(event) => {
                  setResumeMark(event.target.value);
                  setSheet(undefined);
                }}>
                  <option value="">No résumé</option>
                  {files.filter((path) => path !== "{{transcript}}").map((path) => (
                    <option key={path} value={path}>{path}</option>
                  ))}
                </select>
              </Field>
            )}
          </Card>
          <Card title="Confirm package">
            <p style={{ overflowWrap: "anywhere" }}>Destination {current.url}</p>
            {formActions.map((action) => <p key={action} style={{ overflowWrap: "anywhere" }}>Form action {action}</p>)}
            {current.submit_url && (
              <p style={{ overflowWrap: "anywhere" }}>Greenhouse submission destination {current.submit_url}</p>
            )}
            <p>{"Résumé: " + (current.resume?.name ?? "none") +
              (current.resume?.label ? " (Studio version " + current.resume.label + ")" : "")}</p>
            {view?.hash && <p className="small">SHA-256 <code>{view.hash}</code></p>}
            <Button disabled={busy || !view?.hash} onClick={() => void perform("Saving package…", async () => {
              const assignment = Object.keys(uploads).length || Object.keys(current.uploads ?? {}).length
                ? { uploads } : {};
              show(await request<DraftView>("POST", base + "/edit", {
                binding: view!.hash, answers: edits, files, ...assignment,
                ...(resumeMark === undefined ? {} : { resume: resumeMark }),
              }));
            })}>Save package</Button>
            <Button disabled={busy || dirty || !view?.hash || view.valid === false || view.confirmed}
              onClick={() => void perform("Confirming package…", async () => {
                show(await request<DraftView>("POST", base + "/confirm", { binding: view!.hash }));
              })}>Confirm this package</Button>
            {view?.confirmed && <Button disabled={busy || dirty || view.valid === false}
              onClick={() => void perform("Opening copy sheet…", async () => {
                setSheet(await request<CopySheet>("GET", base + "/copy-sheet"));
              })}>Open copy sheet</Button>}
          </Card>
          {(approved || browser?.message) && <Card title="Application browser">
            {browser?.message && <p role="status">{browser.message}</p>}
            {browser?.notes?.map((note) => <p key={note}>{note}</p>)}
            {!!browser?.differences?.length && <ul>{browser.differences.map((item, index) => (
              <li key={index}><strong>{item.field}</strong> {item.detail}</li>
            ))}</ul>}
            {approved && !current.fields.some((field) => field.never_held) && (
              <Button disabled={busy || browser?.state === "submitted"}
                onClick={() => void perform("Opening the application browser…", () => browserAction("start"))}>
                Open and fill form
              </Button>
            )}
            {approved && browser?.binding === view.hash &&
              ["blocked", "handoff", "cookies", "captcha"].includes(browser.state) && (
                <Button disabled={busy} onClick={() => void perform("Comparing the form…", () => browserAction("recheck"))}>
                  Recheck the live form
                </Button>
              )}
            {approved && browser?.binding === view.hash && browser.state === "ready" && (
              <Button disabled={busy} variant="primary"
                onClick={() => void perform("Submitting the confirmed package…", () => browserAction("submit"))}>
                Submit confirmed package
              </Button>
            )}
            {browser?.binding === view.hash && browser.state === "student_control" && (
              <Button disabled={busy} onClick={() => void perform("Recording receipt…", () => browserAction("record"))}>
                Confirm that the site accepted my application
              </Button>
            )}
            {browser && browser.state !== "closed" && <Button disabled={busy}
              onClick={() => void perform("Closing the application browser…", () => browserAction("close"))}>
              Close application browser
            </Button>}
          </Card>}
        </>
      )}
      {sheet && (
        <Card title="Copy sheet">
          <a href={sheet.url} target="_blank" rel="noreferrer">Open the application form</a>
          <dl>{sheet.answers.map((item) => (
            <Fragment key={item.id}><dt>{item.label}</dt><dd style={{ whiteSpace: "pre-wrap" }}>{item.answer || "Leave blank"}</dd></Fragment>
          ))}</dl>
          {sheet.files.length > 0 && <ul>{sheet.files.map((file) => <li key={file.path}>
            {file.path === "{{transcript}}" ? <a href={base + "/transcript"}>Download transcript</a> : file.name}
          </li>)}</ul>}
          <label><input type="checkbox" checked={sent} onChange={(event) => setSent(event.target.checked)} />
            I submitted this application myself
          </label>
          <Button disabled={!sent || busy} onClick={() => void perform("Recording submission…", async () => {
            await request("POST", base + "/record", { binding: sheet.hash, sent });
            setNotice("Manual submission recorded.");
            setSheet(undefined);
            setSent(false);
          })}>Record manual submission</Button>
        </Card>
      )}
    </>
  );
}
