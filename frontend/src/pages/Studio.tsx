// Application Studio: the outline on the left, the live PDF on the right.
// Every change goes to the server, which saves it and returns the updated version;
// the preview then recompiles (milliseconds with Typst) and redraws in place.
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { api, type Bullet, type Preview, type ResumeImport, type Settings, type Version } from "../api";
import { saveFile } from "../download";
import { Button, ErrorNote, Meter, Toolbar } from "../kit";
import { ImportNotice } from "./ImportResume";
import MarkupEditor from "../studio/MarkupEditor";
import Outline from "../studio/Outline";
import AssistantPanel from "../studio/AssistantPanel";
import { ChecksPanel, EarlierRequests, HeaderPanel } from "../studio/Panels";
import PdfPreview from "../studio/PdfPreview";

type Tab = "edit" | "header" | "checks" | "ai";

function findBullet(version: Version, id: string): Bullet | undefined {
  for (const section of version.sections)
    for (const entry of section.entries) for (const bullet of entry.bullets) if (bullet.id === id) return bullet;
  return undefined;
}

function isEntry(version: Version, id: string) {
  return version.sections.some((s) => s.entries.some((e) => e.id === id));
}

export default function Studio() {
  const { versionId = "" } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const imported: ResumeImport | undefined = location.state?.imported;
  const [version, setVersion] = useState<Version | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [editingEntry, setEditingEntry] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("edit");
  const [visitedTabs, setVisitedTabs] = useState<Record<Tab, boolean>>({
    edit: true,
    header: false,
    checks: false,
    ai: false,
  });
  const [error, setError] = useState<string | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [renderTick, setRenderTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const settingsTimer = useRef<number | undefined>(undefined);
  const currentVersionIdRef = useRef(versionId);
  currentVersionIdRef.current = versionId;
  const saveSeqRef = useRef(0);
  const previewSeqRef = useRef(0);
  const pendingSavesRef = useRef(0);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    window.clearTimeout(settingsTimer.current);
    saveSeqRef.current += 1;
    previewSeqRef.current += 1;
    pendingSavesRef.current = 0;
    setBusy(false);
    setError(null);
    setPreviewError(null);
    setPreviewLoading(false);
    setVersion(null);
    setPreview(null);
    setSelected(null);
    setEditing(null);
    setEditingEntry(null);
    // The Assistant opens a working version it made on its own tab, so the conversation goes on.
    const opening: Tab = location.state?.tab === "ai" ? "ai" : "edit";
    setTab(opening);
    setVisitedTabs({ edit: true, header: false, checks: false, ai: opening === "ai" });
    api.version(versionId, controller.signal).then(
      (v) => {
        if (!active) return;
        setVersion(v);
        setSettings(v.settings);
      },
      (e: Error) => {
        if (active && e.name !== "AbortError") setError(e.message);
      },
    );
    return () => {
      active = false;
      controller.abort();
      window.clearTimeout(settingsTimer.current);
    };
  }, [versionId]);

  // Recompile the preview whenever the version changes; a newer request cancels an older one.
  useEffect(() => {
    if (!version) return;
    const seq = ++previewSeqRef.current;
    const controller = new AbortController();
    setPreviewLoading(true);
    setPreviewError(null);
    api.preview(version.id, controller.signal).then(
      (nextPreview) => {
        if (seq !== previewSeqRef.current) return;
        setPreview(nextPreview);
        setPreviewError(null);
        setPreviewLoading(false);
      },
      (e: Error) => {
        if (e.name === "AbortError" || seq !== previewSeqRef.current) return;
        setPreview(null);
        setPreviewError(e.message || "Preview failed");
        setPreviewLoading(false);
      },
    );
    return () => {
      previewSeqRef.current += 1;
      controller.abort();
    };
  }, [version, renderTick]);

  const refreshPreview = useCallback(() => {
    setPreviewError(null);
    setRenderTick((t) => t + 1);
  }, []);

  const onPreviewError = useCallback((message: string) => {
    setPreview(null);
    setPreviewError(message || "Preview failed");
    setPreviewLoading(false);
  }, []);

  const openTab = useCallback((nextTab: Tab) => {
    setTab(nextTab);
    setVisitedTabs((prev) => (prev[nextTab] ? prev : { ...prev, [nextTab]: true }));
  }, []);

  const run = useCallback(async (action: () => Promise<Version>) => {
    const targetVersionId = currentVersionIdRef.current;
    const seq = ++saveSeqRef.current;
    pendingSavesRef.current += 1;
    setBusy(true);
    setError(null);
    try {
      const next = await action();
      if (currentVersionIdRef.current === targetVersionId && seq === saveSeqRef.current) {
        setVersion(next);
        setSettings(next.settings);
        setRenderTick((t) => t + 1);
      }
    } catch (e) {
      if (currentVersionIdRef.current === targetVersionId && seq === saveSeqRef.current) {
        setError((e as Error).message);
      }
    } finally {
      pendingSavesRef.current = Math.max(0, pendingSavesRef.current - 1);
      if (pendingSavesRef.current === 0) setBusy(false);
    }
  }, []);

  function changeSetting(key: keyof Settings, value: number) {
    if (!settings || !version) return;
    const nextSettings = { ...settings, [key]: value };
    const targetVersionId = version.id;
    setSettings(nextSettings);
    window.clearTimeout(settingsTimer.current);
    settingsTimer.current = window.setTimeout(
      () => void run(() => api.setSettings(targetVersionId, nextSettings)),
      250,
    );
  }

  // After the server changed this version (an assistant edit or Undo), show its latest state.
  const reload = useCallback(
    (targetVersionId: string) => {
      if (targetVersionId === currentVersionIdRef.current) void run(() => api.version(targetVersionId));
    },
    [run],
  );

  function onPreviewSelect(id: string) {
    setSelected(id);
    // Selecting in the preview keeps the Assistant open; it shows the new selection for the next request.
    if (tab !== "ai") openTab("edit");
    const row = document.querySelector(`[data-bullet="${id}"], [data-entry="${id}"]`);
    row?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }

  function onPreviewEdit(id: string) {
    if (!version) return;
    if (findBullet(version, id)) {
      setSelected(id);
      setEditing(id);
    } else if (isEntry(version, id)) {
      openTab("edit");
      setSelected(id);
      setEditingEntry(id);
    }
  }

  async function download(kind: "pdf" | "typ") {
    if (!version) return;
    setError(null);
    try {
      await saveFile(api.downloadUrl(version.id, kind), `${version.resume_name} ${version.name}.${kind}`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (!version) {
    return (
      <>
        <ErrorNote error={error} />
        {error ? <Link to="/resumes">Back to Resumes</Link> : <p className="muted">Loading resume…</p>}
      </>
    );
  }

  const fillLabel = preview && (preview.pages > 1
    ? `${preview.pages} pages`
    : `${Math.round(preview.fill * 100)}% of the page used`);

  return (
    <>
      <div className="row" style={{ marginBottom: 12 }}>
        <h1 className="grow" style={{ margin: 0 }}>
          <Link to="/resumes">Resumes</Link> / {version.resume_name}
        </h1>
      </div>
      {version.used_by.length > 0 && (
        <p className="small" role="status">
          Used by{" "}
          {version.used_by.map((use, i) => (
            <span key={use.path}>
              {i > 0 && ", "}
              <Link to={`/applications/${use.application_id}`}>{use.title}</Link>
            </span>
          ))}
          . Editing this version changes the resume those applications link to. Make a new version first to keep it
          as it is.
        </p>
      )}
      <ErrorNote error={error} onClose={() => setError(null)} />
      {imported?.version_id === version.id && (
        <ImportNotice result={imported} onClose={() => navigate(location.pathname, { replace: true })} />
      )}
      {version.source_name && (
        <p className="small muted">
          Imported from {version.source_name}{" "}
          <Button
            size="small"
            variant="ghost"
            onClick={() =>
              void saveFile(api.originalFileUrl(version.resume_id), version.source_name!).catch((e: Error) =>
                setError(e.message),
              )
            }
          >
            Download original
          </Button>
        </p>
      )}
      <div className="card">
        <Toolbar>
          <select aria-label="Resume version" disabled={busy} value={version.id} onChange={(e) => navigate(`/resumes/${e.target.value}`)} style={{ width: "auto" }}>
            {version.versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name}
              </option>
            ))}
          </select>
          <Button size="small" disabled={busy} onClick={() => run(async () => {
            const next = await api.newVersion(version.id);
            navigate(`/resumes/${next.id}`);
            return next;
          })}>
            New version
          </Button>
          <Button
            variant={version.pinned ? "secondary" : "primary"}
            disabled={busy}
            onClick={() => run(() => api.setPinned(version.id, !version.pinned))}
          >
            {version.pinned ? "Unpin starting point" : "Pin as a starting point"}
          </Button>
          {version.versions.length > 1 && (
            <Button
              size="small"
              variant="danger"
              disabled={busy}
              onClick={() => {
                const users = version.used_by.map((use) => use.title).join(", ");
                const warning = users
                  ? `${version.name} is used by ${users}. They will show that their resume was deleted; copies already submitted are kept. Delete it?`
                  : `Delete ${version.name}? Files you downloaded are kept.`;
                if (!window.confirm(warning)) return;
                void run(async () => {
                  const next = await api.deleteVersion(version.id, Boolean(users));
                  navigate(`/resumes/${next.id}`);
                  return next;
                });
              }}
            >
              Delete version
            </Button>
          )}
          <select
            value={version.template}
            onChange={(e) => run(() => api.setTemplate(version.id, e.target.value))}
            style={{ width: "auto" }}
            aria-label="Template"
          >
            <option value="jake">Technical</option>
            <option value="classic">Classic (Harvard-style)</option>
            <option value="modern">Modern</option>
          </select>
          <span className="grow" />
          <Button onClick={() => download("typ")} disabled={busy}>
            Download .typ
          </Button>
          <Button variant="primary" onClick={() => download("pdf")} disabled={busy}>
            Download PDF
          </Button>
        </Toolbar>
        {settings && (
          <Toolbar>
            <label className="small">
              Font {settings.font_size.toFixed(2)} pt{" "}
              <input type="range" min={9} max={12} step={0.25} value={settings.font_size} onChange={(e) => changeSetting("font_size", Number(e.target.value))} />
            </label>
            <label className="small">
              Spacing {settings.spacing.toFixed(2)}×{" "}
              <input type="range" min={0.5} max={1.6} step={0.05} value={settings.spacing} onChange={(e) => changeSetting("spacing", Number(e.target.value))} />
            </label>
            <label className="small">
              Margins {settings.margin.toFixed(2)} in{" "}
              <input type="range" min={0.4} max={1} step={0.05} value={settings.margin} onChange={(e) => changeSetting("margin", Number(e.target.value))} />
            </label>
          </Toolbar>
        )}
      </div>

      <div className="studio">
        <div className="studio-left card">
          <div className="tabs" role="tablist">
            {(
              [
                ["edit", "Edit"],
                ["header", "Header & skills"],
                ["checks", "Screening checks"],
                ["ai", "Assistant"],
              ] as const
            ).map(([key, label]) => (
              <button key={key} className={`tab ${tab === key ? "active" : ""}`} role="tab" aria-selected={tab === key} onClick={() => openTab(key)}>
                {label}
              </button>
            ))}
          </div>
          <div role="tabpanel" hidden={tab !== "edit"}>
            <Outline
              key={version.id}
              version={version}
              selected={selected}
              onSelect={setSelected}
              run={run}
              editingEntry={editingEntry}
              setEditingEntry={setEditingEntry}
            />
          </div>
          {visitedTabs.header && (
            <div role="tabpanel" hidden={tab !== "header"}>
              <HeaderPanel key={version.id} version={version} run={run} />
            </div>
          )}
          {visitedTabs.checks && (
            <div role="tabpanel" hidden={tab !== "checks"}>
              <ChecksPanel key={version.id} version={version} run={run} active={tab === "checks"} />
            </div>
          )}
          {visitedTabs.ai && (
            <div role="tabpanel" hidden={tab !== "ai"}>
              <AssistantPanel key={version.id} version={version} selected={selected} onChanged={reload} />
              <EarlierRequests key={`requests-${version.id}`} version={version} />
            </div>
          )}
        </div>
        <div className="studio-right" aria-busy={previewLoading}>
          <div className="preview-status">
            {preview && !previewError && fillLabel && (
              <Meter value={preview.pages > 1 ? 1 : preview.fill} label={fillLabel} warnAbove={preview.pages > 1 ? 1 : 1.01} />
            )}
            {busy && <span className="small muted" role="status">Saving…</span>}
            {!busy && previewLoading && (
              <span className="small muted" role="status">
                {preview ? "Updating preview…" : "Preparing preview…"}
              </span>
            )}
          </div>
          {previewError && (
            <div className="error-note" role="alert">
              <span>Preview failed: {previewError}</span>
              <Button size="small" onClick={refreshPreview} disabled={previewLoading}>
                Retry preview
              </Button>
            </div>
          )}
          {!!preview?.warnings.length && !previewError && (
            <details className="small">
              <summary>Preview warnings</summary>
              <ul>{[...new Set(preview.warnings)].map((warning) => <li key={warning}>{warning}</li>)}</ul>
            </details>
          )}
          {preview && !previewError && (
            <PdfPreview
              preview={preview}
              marginIn={version.settings.margin}
              selected={selected}
              editing={editing}
              onSelect={onPreviewSelect}
              onEdit={onPreviewEdit}
              onError={onPreviewError}
              stale={previewLoading}
              renderEditor={(id) => {
                const bullet = findBullet(version, id);
                return bullet ? (
                  <MarkupEditor
                    initial={bullet.text}
                    onCancel={() => setEditing(null)}
                    onSave={(text) => run(() => api.editBullet(version.id, id, text)).then(() => setEditing(null))}
                  />
                ) : null;
              }}
            />
          )}
          {preview && !previewError && <p className="small muted">Double-click a bullet or entry in the preview to edit it.</p>}
        </div>
      </div>
    </>
  );
}
