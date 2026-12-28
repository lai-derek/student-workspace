import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, request } from "../api";
import { versionLabel, words } from "../kit";
import { setPreferences, usePreferences } from "./prefs";

/**
 * Ctrl+K: one palette with records and commands grouped separately. Opening or searching never
 * saves, starts AI or submits anything; a command does what its own control does, with its checks.
 */
interface Item {
  id: string;
  group: "Records" | "Files" | "Commands";
  label: string;
  detail?: string;
  run: () => void;
}

// The last query is kept, so reopening the palette (or coming Back) shows the same results.
let lastQuery = "";

const PAGES: [string, string][] = [
  ["Home", "/home"], ["Opportunities", "/opportunities"], ["Applications", "/applications"],
  ["Résumés", "/resumes"], ["Assistant", "/assistant"],
  ["Profile", "/profile"], ["Settings", "/settings"],
];

/** Lower case without accents, so "resume" finds "Résumés". */
const plain = (text: string) => text.normalize("NFD").replace(/\p{M}/gu, "").toLocaleLowerCase();

export default function CommandPalette({ onClose }: { onClose: () => void }) {
  const navigate = useNavigate();
  const { prefs } = usePreferences();
  const [query, setQuery] = useState(lastQuery);
  const [records, setRecords] = useState<Item[]>([]);
  const [files, setFiles] = useState<Item[]>([]);
  const [searching, setSearching] = useState(false);
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  const opened = useRef<{ apps: { id: string; title: string; company: string; status: string; path: string }[]; resumes: { name: string; versions: { id: string; label: string }[] }[] } | null>(null);

  const go = (to: string) => () => { onClose(); navigate(to); };

  useEffect(() => { input.current?.select(); }, []); // typing replaces the last query
  // Records the app already lists are read once per opening and filtered here.
  useEffect(() => {
    let active = true;
    Promise.allSettled([api.applications(), api.resumes()]).then(([apps, resumes]) => {
      if (!active) return;
      opened.current = {
        apps: apps.status === "fulfilled" && Array.isArray(apps.value?.applications)
          ? apps.value.applications.map((app) => ({ id: app.application_id, title: app.title, company: app.opportunity?.organization ?? "", status: app.status, path: app.path }))
          : [],
        resumes: resumes.status === "fulfilled" && Array.isArray(resumes.value)
          ? resumes.value.map((resume) => ({
            name: resume.name, versions: (resume.versions ?? []).map((version) => ({ id: version.id, label: versionLabel(version.name) })),
          }))
          : [],
      };
      filterLocal(lastQuery); // the query typed while the lists loaded
    });
    return () => { active = false; };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function filterLocal(text: string) {
    const typed = plain(text).split(/\s+/).filter(Boolean);
    const matches = (value: string) => typed.every((word) => plain(value).includes(word));
    const lists = opened.current;
    if (!lists || !typed.length) { setRecords([]); return; }
    setRecords([
      ...lists.apps.filter((app) => matches(`${app.company} ${app.title}`)).slice(0, 6).map((app): Item => ({
        id: "app:" + app.id, group: "Records", label: app.title, detail: ["Application", app.company, words(app.status)].filter(Boolean).join(" · "),
        run: go("/applications/" + encodeURIComponent(app.id)),
      })),
      // One line per résumé: its newest version that matches.
      ...lists.resumes.flatMap((resume): Item[] => {
        const version = resume.versions.find((item) => matches(`Résumé ${resume.name} ${item.label}`));
        return version ? [{
          id: "resume:" + version.id, group: "Records", label: resume.name, detail: `Résumé · ${version.label}`,
          run: go("/resumes/" + encodeURIComponent(version.id)),
        }] : [];
      }).slice(0, 4),
    ]);
  }

  // Workspace files: after typing pauses, and a newer query discards an older answer.
  useEffect(() => {
    lastQuery = query;
    filterLocal(query);
    setIndex(0);
    const current = ++seq.current;
    if (query.trim().length < 2) { setFiles([]); setSearching(false); return; }
    setSearching(true);
    const timer = window.setTimeout(() => {
      request<{ records: { id: string; title: string; kind: string; path: string }[]; files: { path: string }[] }>(
        "GET", "/api/search?" + new URLSearchParams({ q: query, limit: "6" }),
      ).then((found) => {
        if (current !== seq.current) return;
        setSearching(false);
        setFiles((found.files ?? []).flatMap((file): Item[] => {
          const name = file.path.split("/").pop() ?? file.path;
          // An application's own record, matched on its posting, opens that application.
          if (name === "application.json") {
            const app = opened.current?.apps.find((item) => file.path === `${item.path}/application.json`);
            return app ? [{ id: "app:" + app.id, group: "Files", label: app.title, detail: "Mentioned in this application",
              run: go("/applications/" + encodeURIComponent(app.id)) }] : [];
          }
          return [{ id: "file:" + file.path, group: "Files", label: name.replace(/^[0-9a-f]{12,}-/, ""), detail: file.path.split("/").slice(0, -1).join("/"),
            run: go("/assistant?" + new URLSearchParams({ ask: `What does ${file.path} say?` })) }];
        }));
      }, () => { if (current === seq.current) { setFiles([]); setSearching(false); } });
    }, 250);
    return () => window.clearTimeout(timer);
  }, [query]); // eslint-disable-line react-hooks/exhaustive-deps

  const commands = useMemo((): Item[] => {
    const text = query.trim();
    const typed = plain(text).split(/\s+/).filter(Boolean);
    const all: Item[] = [
      ...PAGES.map(([label, to]): Item => ({ id: "go:" + to, group: "Commands", label: `Go to ${label}`, run: go(to) })),
      {
        id: "theme", group: "Commands", label: prefs.theme === "dark" ? "Use light theme" : "Use dark theme",
        run: () => { onClose(); void setPreferences({ theme: prefs.theme === "dark" ? "light" : "dark" }); },
      },
    ];
    const matching = all.filter((item) => typed.every((word) => plain(item.label).includes(word))).slice(0, 8);
    if (!text) return matching;
    // Whatever was typed can also be looked up in every role, or asked.
    return [
      ...matching,
      {
        id: "roles", group: "Commands", label: `Search all roles for “${text}”`,
        run: go("/opportunities?" + new URLSearchParams({ view: "explore", search: text })),
      },
      {
        id: "ask", group: "Commands", label: `Ask the Assistant “${text}”`,
        run: () => { onClose(); navigate("/assistant?" + new URLSearchParams({ ask: text }), { state: { send: true } }); },
      },
    ];
  }, [query, prefs.theme]); // eslint-disable-line react-hooks/exhaustive-deps

  const items = [...records, ...files.filter((file) => !records.some((record) => record.id === file.id)), ...commands];
  const selected = items[Math.min(index, items.length - 1)];

  function onKey(event: React.KeyboardEvent) {
    if (event.key === "Escape") { event.preventDefault(); onClose(); }
    else if (event.key === "ArrowDown") { event.preventDefault(); setIndex((i) => Math.min(i + 1, items.length - 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setIndex((i) => Math.max(i - 1, 0)); }
    else if (event.key === "Enter" && selected) { event.preventDefault(); selected.run(); }
  }

  let lastGroup = "";
  return (
    <div className="palette-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="palette" role="dialog" aria-modal="true" aria-label="Search">
        <input ref={input} value={query} onChange={(event) => setQuery(event.target.value)} onKeyDown={onKey}
          placeholder="Search applications, résumés, files and commands" aria-label="Search"
          role="combobox" aria-expanded="true" aria-controls="palette-list"
          aria-activedescendant={selected ? "palette-" + items.indexOf(selected) : undefined} />
        <ul className="palette-list" id="palette-list" role="listbox" aria-label="Results">
          {items.map((item, position) => {
            const heading = item.group !== lastGroup ? item.group : null;
            lastGroup = item.group;
            return (
              <li key={item.id} role="presentation">
                {heading && <div className="palette-group" role="presentation">{heading}</div>}
                <div id={"palette-" + position} role="option" aria-selected={item === selected} className="palette-item"
                  onMouseEnter={() => setIndex(position)} onClick={item.run}>
                  <span>{item.label}</span>{item.detail && <small>{item.detail}</small>}
                </div>
              </li>
            );
          })}
        </ul>
        {searching && <p className="palette-note small muted" role="status">Searching your files…</p>}
      </div>
    </div>
  );
}

export function resetPaletteForTests() {
  lastQuery = "";
}
