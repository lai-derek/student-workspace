import type { ReactNode } from "react";
import { NavLink } from "react-router";
import type { Section } from "../api";
import { BrandMark, Icon } from "./icons";

/** The order sections take in the sidebar, expanded or collapsed to icons. */
export const NAV_ORDER = ["home", "opportunities", "applications", "resumes", "assistant", "workspace"];

export interface NavItem {
  id: string;
  label: string;
  to: string;
  state?: unknown;
}

/**
 * The navy sidebar: brand, sections in a fixed order, then Profile and Settings at the bottom.
 * Collapsed, it shows the same icons in the same order, each with its name as tooltip and label.
 */
export default function Sidebar({ items, collapsed, onToggle, children }: {
  items: NavItem[];
  collapsed: boolean;
  onToggle: () => void;
  children?: ReactNode;
}) {
  const link = (item: NavItem) => (
    <NavLink key={item.id} to={item.to} state={item.state} title={collapsed ? item.label : undefined}
      aria-label={collapsed ? item.label : undefined}>
      <Icon name={item.id} /><span className="nav-label">{item.label}</span>
    </NavLink>
  );
  return (
    <aside className="shell-sidebar">
      <div className="shell-brand" title="Student Workspace">
        <BrandMark /><span className="shell-brand-name">Student Workspace</span>
      </div>
      <nav className="nav" aria-label="Sections">
        {items.map(link)}
        {children}
      </nav>
      <nav className="nav nav-bottom" aria-label="Profile and settings">
        {link({ id: "profile", label: "Profile", to: "/profile" })}
        {link({ id: "settings", label: "Settings", to: "/settings" })}
        <button type="button" className="nav-toggle" onClick={onToggle}
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"} aria-expanded={!collapsed}
          title={collapsed ? "Expand sidebar" : "Collapse sidebar"}>
          <Icon name={collapsed ? "expand" : "collapse"} /><span className="nav-label">Collapse</span>
        </button>
      </nav>
    </aside>
  );
}

export function orderedItems(sections: Section[], assistant: NavItem, link: (s: Section) => NavItem): NavItem[] {
  const byId = new Map<string, NavItem>(sections.map((section) => [section.id, link(section)]));
  byId.set("assistant", assistant);
  const ordered = NAV_ORDER.filter((id) => byId.has(id)).map((id) => byId.get(id)!);
  // Any section the server adds later still shows, after the known ones.
  return [...ordered, ...[...byId.values()].filter((item) => !NAV_ORDER.includes(item.id))];
}
