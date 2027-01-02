"""Read the fields and destinations of a student-selected application form."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import socket
from collections import Counter
from contextlib import suppress
from typing import Any
from urllib.parse import parse_qs, urlsplit, urlunsplit

from playwright.sync_api import (
    Browser,
    ElementHandle,
    Error,
    Frame,
    Page,
    Route,
    TimeoutError,
    sync_playwright,
)

from . import greenhouse
from .state import WorkspaceStateError

MAX_FIELDS = 250
MAX_OPTIONS = 5000  # A list of every university has about 3,000.
MAX_FRAMES = 24
# A site that turned the app's browser away. The app never works around such a check.
REFUSED = (403, 429, 503)
TURNED_AWAY = (
    "This site didn't let the app's browser in, so the app can't read its form. "
    "Open the posting and apply on the site yourself, or try again later."
)
GONE = {404, 410}


def turned_away(status: int, headers: dict[str, str]) -> bool:
    """Whether the site refused the app's browser, or put a check for robots before its page."""
    return status in REFUSED or "x-amzn-waf-action" in headers


class JobGone(WorkspaceStateError):
    """The link no longer leads to the job, so there is nothing to prepare an application for."""


_NUMBER = re.compile(r"\d{4}|^(?=.*\d)[0-9a-z]{8,}$", re.I)


def moved_on(asked: str, shown: str) -> bool:
    """Whether a posting's link now leads up to a list of jobs, as sites send a finished one's."""
    try:
        old, new = urlsplit(asked), urlsplit(shown)
    except ValueError:
        return False
    if "not_found" in parse_qs(new.query):
        return True
    numbers = [part for part in old.path.split("/") if _NUMBER.search(part)]
    above = new.path.rstrip("/")
    return (
        bool(numbers)
        and old.hostname == new.hostname
        and not any(number.casefold() in shown.casefold() for number in numbers)
        and old.path.casefold().startswith(f"{above}/".casefold())
    )


REMOVED = "The site says this page no longer exists, so the posting was probably taken down."
# Captcha plumbing a page adds to its form: not a question, and never the student's to answer.
_CAPTCHA = re.compile(
    r"g-recaptcha-response(?:-\d+)?|recaptcha-(?:token|anchor)|h-captcha-response|cf-turnstile-response"
)
FILE_INFO = """async el => Promise.all(Array.from(
  (el.type === 'file' ? el : el.querySelector('input[type=file]'))?.files || [], async file => {
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return [file.name, Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('')];
}))"""

CONTROLS = r"""
hosted => {
  const selectors = 'input, textarea, select, [role=combobox], [role=textbox], [role=checkbox], '
    + '[role=radiogroup], [role=switch], [contenteditable=true]';
  const upload = 'form#application-form .file-upload[aria-labelledby^="upload-label-"]';
  const controls = [], roots = [document];
  const trim = (s, n = 1000) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  for (const root of roots) {
    controls.push(...root.querySelectorAll(hosted ? selectors + ',' + upload : selectors));
    for (const element of root.querySelectorAll('*'))
      if (element.shadowRoot) roots.push(element.shadowRoot);
  }
  return controls.filter(el => !['button', 'submit', 'reset', 'image'].includes(el.type))
    .filter(el => !(hosted && el.type === 'file' && el.closest(upload)))
    // Select2 draws its own box beside the real list, which is the one that is read and filled.
    .filter(el => !(el.closest('.select2-container')?.previousElementSibling instanceof HTMLSelectElement))
    // A drawn tick beside the real box in one label, which is the one that is read and filled.
    .filter(el => !(el.matches('[role=checkbox]:not(input),[role=radio]:not(input)')
      && el.closest('label')?.querySelector('input[type=checkbox],input[type=radio]')))
    // A box that only shows a link to copy.
    .filter(el => !(el.readOnly && /^https?:/.test(el.value)))
    // React Select renders an unnamed, empty native validation shim until an option is selected.
    .filter(el => !(hosted && el.form?.id === 'application-form' &&
      el instanceof HTMLInputElement && !el.id && !el.name && !el.value &&
      /(?:^|\s)remix-css-[\w-]+-requiredInput(?:\s|$)/.test(el.className)))
    .filter(el => hosted && el.matches(upload) || !el.matches('[role]') ||
      // A custom group can mirror its selection into a hidden input. Keep both for verification.
      el.matches('[role=radiogroup]') && el.querySelector('[role=radio]') &&
        !el.querySelector('input:not([type=hidden]), textarea, select') ||
      el.matches('input, textarea, select') || !el.querySelector('input, textarea, select'))
    .slice(0, 251);
}
"""

# The "Attach résumé" link or button that brings out an upload the page keeps out of sight, with the
# block that holds both.
OPENER = r"""
(el => {
  let node = el.parentElement;
  for (let up = 0; node && up < 6 && !node.matches('form,body,fieldset'); node = node.parentElement, up++) {
    const link = Array.from(node.querySelectorAll('a,button')).find(part => !part.contains(el)
      && /^(?:attach|upload|add|choose)\b.{0,30}$/i.test(part.textContent.trim()));
    if (link) return {link, node};
  }
  return null;
})
"""

OPEN_UPLOAD = f"el => {{ if (!el.checkVisibility()) ({OPENER.strip()})(el)?.link.click(); }}"

NEXT_LABEL = r"/^(?:next|continue)(?:\s+(?:page|step))?\s*[›»→>]?$/i"
BACK_LABEL = r"/^[‹«←<]?\s*(?:back|previous)(?:\s+(?:page|step))?$/i"

STEPS = r"""
(() => {
  // A multi-page form keeps later pages in the DOM: sibling sections with at least two controls each,
  // exactly one shown, the others hidden as a whole, and a Next button somewhere in the form.
  // A closed dialog is no page of the form.
  const inputs = 'input:not([type=hidden]), textarea, select, [role=combobox], [role=textbox], '
    + '[role=checkbox], [role=radiogroup]';
  const label = el => (el.getAttribute('aria-label') || el.value || el.innerText || '').trim();
  const closed = el => {
    const dialog = el.closest('[role=dialog],[role=alertdialog],[aria-modal=true],dialog');
    return !!dialog && !dialog.checkVisibility();
  };
  const stepsOf = root => {
    const buttons = root.querySelectorAll('button, input[type=submit], input[type=button], [role=button]');
    if (!Array.from(buttons).some(button => NEXT_LABEL.test(label(button)))) return [];
    const queue = [root];
    while (queue.length) {
      const parent = queue.shift();
      const holders = Array.from(parent.children).filter(kid => kid.querySelector(inputs));
      const sections = holders.filter(kid =>
        Array.from(kid.querySelectorAll(inputs)).filter(el => !closed(el)).length >= 2);
      const shown = sections.filter(kid => kid.checkVisibility());
      if (sections.length >= 2 && shown.length === 1 && sections.every(kid => kid.checkVisibility()
          || kid.hidden || getComputedStyle(kid).display === 'none')) return sections;
      queue.push(...holders);
    }
    return [];
  };
  const cache = new Map();
  return el => {
    const root = el.form || el.closest('form') || document.body;
    if (!cache.has(root)) cache.set(root, stepsOf(root));
    const steps = cache.get(root);
    const index = steps.findIndex(step => step.contains(el));
    return index < 0 ? null : {index, step: steps[index], shown: steps[index].checkVisibility(), root,
                               current: steps.findIndex(step => step.checkVisibility()), count: steps.length};
  };
})()
""".replace("NEXT_LABEL", NEXT_LABEL)

READ_FIELDS = (
    r"""
(hosted) => {
  const trim = (s, n = 1000) => (s || '').replace(/\s+/g, ' ').trim().slice(0, n);
  const stepOf = (STEPS);
  const live = '[aria-live],[role=status],[role=log],[role=timer]';
  const words = new RegExp('(?:(?:max(?:imum)?|limit(?:ed)?(?: to)?|up to|no more than|at most)\\D{0,20}?'
    + '(\\d{1,5})\\s*words?)|(?:(\\d{1,5})\\s*words?\\s*(?:max(?:imum)?|limit|or (?:fewer|less)))'
    + '|(?:\\/\\s*(\\d{1,5})\\s*words?)', 'i');
  const size = /(\d+(?:\.\d+)?)\s*(KB|MB|GB)\b/i;
  const scrolled = el => {
    let across = 0, down = 0;
    for (let node = el; node; node = node.parentElement || node.getRootNode().host) {
      if (getComputedStyle(node).position === 'fixed') return [across, down];
      const above = node.parentElement || node.getRootNode().host;
      if (above && above !== document.scrollingElement && above !== document.documentElement) {
        across += above.scrollLeft;
        down += above.scrollTop;
      }
    }
    return [across + scrollX, down + scrollY];
  };
  const hiddenWithin = (el, stop) => {
    if (el.type === 'hidden') return true;
    for (let node = el; node && node !== stop; node = node.parentElement) {
      const style = getComputedStyle(node);
      if (node.hidden || style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0'
          || node.matches('[aria-hidden=true],[inert]')) return true;
    }
    return false;
  };
  // A label's own words: a control nested in it, such as a dropdown, adds its choices to the
  // label's text, and those can be the student's own details.
  const ownText = (node, gap = '') => {
    const choices = 'select,option,optgroup,datalist,textarea,[role=combobox],[role=listbox],[role=option]';
    if (!node || node.matches(choices)) return '';
    const copy = node.cloneNode(true);
    copy.querySelectorAll(choices).forEach(part => part.remove());
    // Some form builders end each label with a hidden code made anew at every visit.
    copy.querySelectorAll('span').forEach(part => {
      if (!part.children.length && /^\s*(?=[a-f]*\d)[0-9a-f]{8}\s*$/.test(part.textContent)) part.remove();
    });
    if (gap) copy.querySelectorAll('div,p,li,br').forEach(part => part.before(gap));
    return copy.textContent;
  };
  // The words before a control in the label or block that holds it, not the ones after or around it,
  // such as an upload's status or a list's "No results".
  const wordsBefore = (el, holder) => {
    // Words that name one choice, such as a hidden "Can you relocate? yes", aren't its question.
    const own = el.type === 'radio' ? (el.getAttribute('aria-labelledby') || '').split(/\s+/) : [];
    const path = [];
    for (let node = el; node && node !== holder; node = node.parentElement) path.unshift(node);
    for (const part of path) {
      const said = [];
      for (const node of part.parentNode.childNodes) {
        if (node === part) break;
        if (node.id && own.includes(node.id)) continue;
        if (node.nodeType === 3) said.push(node.textContent);
        else if (node.nodeType === 1 && !node.matches('script,style')) said.push(ownText(node, ' '));
      }
      const text = trim(said.join(' '));
      if (text) return text;
    }
    return '';
  };
  // What an upload's button says, which doesn't tell a résumé's from a cover letter's.
  const uploadWords = new RegExp('^\\W*(?:(?:(?:attach|upload|choose|select|browse|add|drop|drag)'
    + '(?: an?| your| or)?(?: files?)?(?: here)?|no files? (?:selected|chosen)|file(?:[- ]input)?)'
    + '\\W*)+$', 'i');
  // A list of months, days or years: one part of a date.
  const datePart = el => el instanceof HTMLSelectElement
    && el.options[0]?.textContent.trim().match(/^(?:select )?(month|day|year)\W*$/i)?.[1].toLowerCase() || '';
  const labelWords = (el, label) => !['checkbox', 'radio'].includes(el.type) && label.contains(el)
    && wordsBefore(el, label) || ownText(label);
  // The question of a control no label names: the words before it in the nearest block that holds no
  // other question's control.
  const wordsNearby = (el, block) => {
    const box = el.type === 'checkbox' && block === el;
    // The boxes of one question can be numbered: "answer-12-1", "answer-12-2".
    const numbered = name => name.replace(/[-_]\d+$/, '');
    const same = other => other === el || !!el.name && other.name === el.name
      || box && !!el.name && other.type === 'checkbox' && numbered(other.name) === numbered(el.name)
      || !!datePart(el) && !!datePart(other);
    const options = Array.from((el.form || document).querySelectorAll(`input[type=${el.type}]`));
    const first = ['radio', 'checkbox'].includes(el.type) && block === el
      && options.find(other => other === el || !!el.name && other.name === el.name) || block;
    let node = first.parentElement;
    for (let up = 0; node && up < 6 && !node.matches('form,body,fieldset'); node = node.parentElement, up++) {
      const held = Array.from(node.querySelectorAll('input:not([type=hidden]),select,textarea'));
      if (!held.every(same)) return '';
      const text = wordsBefore(block === el ? held.find(same) || first : first, node);
      if (text && !(el.type === 'file' && uploadWords.test(text))) return text;
    }
    return '';
  };
  const openerOf = OPENER;
  // What the page shows for a control it hides: an upload's button, a styled list or choice.
  const shownFor = el => {
    const seen = {opacityProperty: true, visibilityProperty: true};
    if (el.matches('select.select2-hidden-accessible')) return el.nextElementSibling || el;
    if (['file', 'checkbox', 'radio'].includes(el.type) && !el.checkVisibility(seen))
      return [...Array.from(el.labels || []), el.parentElement, el.parentElement?.parentElement]
        .find(node => node && !node.matches('form,body') && node.checkVisibility(seen))
        || el.type === 'file' && [openerOf(el)?.link].find(link => link?.checkVisibility(seen)) || el;
    return el;
  };
  const referenceText = (id, control) => {
    const node = control.getRootNode().getElementById(id);
    return node?.contains(control) ? '' : ownText(node);
  };
  // A label that says "required" without the control saying so: a class naming it, a trailing
  // asterisk in its words, or one a stylesheet adds.
  const requiredClass = /(?<![a-z])(?<!not[-_])required(?![a-z])/i;
  const marked = node => !!node && (
    requiredClass.test(node.getAttribute('class') || '')
    || /[*\u2731\uff0a]\s*$/.test(ownText(node).trim())
    || ['::before', '::after'].some(part => /[*\u2731\uff0a]/.test(getComputedStyle(node, part).content)));
  // The question of a field whose own label does not point at it (a label for an id the control
  // lacks, or a fieldset with no legend): the first label of its fieldset or field container that
  // does not name some control itself.
  // A block of the form holding several questions: its legend is a section's title, such as
  // "3. Questions", not the words of any one of them.
  const isSection = fieldset => {
    if (!fieldset) return false;
    const asked = Array.from(fieldset.querySelectorAll('input[type=radio],select,textarea'));
    return new Set(asked.map(part => part.type === 'radio' ? part.name : part)).size > 1;
  };
  const labelable = 'input, select, textarea, button, meter, output, progress';
  const questionLabel = el => {
    const fieldset = el.closest('fieldset');
    for (const scope of [fieldset, el.closest('[data-field-path]')].filter(part => !isSection(part))) {
      const found = scope && Array.from(scope.querySelectorAll('label')).find(part =>
        !part.querySelector(labelable) &&
        !(part.htmlFor && el.getRootNode().getElementById(part.htmlFor)?.matches(labelable)));
      if (found) return found;
    }
    return null;
  };
  return (CONTROLS)(hosted).map((el, slot, controls) => {
      const form = el.form || el.closest('form');
      // Only a single named hidden input inside the same custom group can mirror its choice.
      const owner = el.type === 'hidden' && el.name && form && !el.disabled
        ? el.closest('[role=radiogroup]') : null;
      const mirror = owner && owner.closest('form') === form &&
        owner.querySelectorAll('input[type=hidden]').length === 1 &&
        owner.querySelector('[role=radio]') && !owner.querySelector('[role=radiogroup]');
      const root = el.getRootNode();
      const upload = hosted && form?.id === 'application-form' &&
        el.matches('.file-upload[aria-labelledby^="upload-label-"]');
      const uploadName = upload ? el.getAttribute('aria-labelledby').slice('upload-label-'.length) : '';
      const references = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
      const asked = questionLabel(el);
      // A choice shown as "Yes" can point at hidden words that repeat its whole question.
      const unseen = el.type === 'radio' && references.length > 0 && references.every(id => {
        const node = root.getElementById(id);
        return node && getComputedStyle(node).display === 'none';
      });
      const named = (
        el.getAttribute('aria-label')
        || unseen && Array.from(el.labels || [], part => labelWords(el, part)).join(' ').trim()
        || references.map(id => referenceText(id, el)).filter(Boolean).join(' ')
        || Array.from(el.labels || [], part => labelWords(el, part)).join(' ') || ''
      ).trim();
      const face = shownFor(el);
      // Two or more buttons that keep a checkbox out of sight are one choice, such as Yes or No.
      const choices = el.type === 'checkbox' && face !== el
        ? Array.from(el.closest('[role=group]')?.querySelectorAll('button[aria-pressed]') || []) : [];
      const drawnChoice = choices.length > 1;
      const vague = el.type === 'file' && uploadWords.test(named);
      const option = el.type === 'radio' || el.type === 'checkbox' && !drawnChoice;
      const opener = el.type === 'file' && (vague || !named) ? openerOf(el) : null;
      const beside = named && !option && !vague || asked || el.type === 'hidden'
        ? '' : opener && wordsBefore(opener.link, opener.node)
          || wordsNearby(el, drawnChoice ? el.closest('[role=group]') : el);
      const part = !named && beside && datePart(el);
      const label = vague && beside || named
        || (option ? '' : trim(ownText(asked)) || beside + (part ? ` (${part})` : ''));
      // The label as scanners before 0.8.0 read it, with any nested control's text: a package
      // saved then is matched to this form through it.
      const legacyLabel = (
        el.getAttribute('aria-label')
        || references.map(id => root.getElementById(id)?.textContent).join(' ')
        || Array.from(el.labels || [], part => part.textContent).join(' ') || ''
      ).trim();
      // A live word or character counter changes while the field is filled; it is read only for limits.
      const described = (el.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean)
        .map(id => root.getElementById(id)).filter(Boolean);
      // A dropdown's own prompt ("Select...") goes away once an answer is chosen; it says nothing.
      const prompt = /^(?:please )?(?:select|choose)(?: (?:an option|one))?\s*(?:\.{3}|\u2026)?$/i;
      const description = described.filter(node => !node.matches(live))
        .map(node => node.textContent?.trim())
        .filter(text => text && !(el.matches('[role=combobox]') && prompt.test(text))).join('\n');
      const counters = described.filter(node => node.matches(live)).map(node => node.textContent).join(' ');
      const rect = face.getBoundingClientRect();
      const style = getComputedStyle(face);
      const step = stepOf(el);
      // A control on another page of the form is judged inside its page, so moving between pages
      // does not change what was reviewed.
      const later = !!step && !step.shown;
      // Some dropdowns make their typing box transparent while they show the chosen answer.
      // A drawn dropdown that takes several answers shows each as a chip.
      const several = el.matches('[role=combobox]') && el.closest('[class*="value-container--is-multi"]');
      const drawn = el.matches('input[role=combobox]') && style.opacity === '0' && el.parentElement || face;
      const hidden = later ? hiddenWithin(el, step.step) : el.type === 'hidden'
        || !drawn.checkVisibility({opacityProperty: true, visibilityProperty: true})
        || !!face.closest('[hidden],[aria-hidden=true],[inert]');
      // Where the control sits on the page, so scrolling to a later question changes nothing.
      const [across, down] = scrolled(face);
      // A trap for robots sits far below everything; a long form's own controls sit in their blocks.
      const holder = (face.offsetParent || document.body).getBoundingClientRect();
      const offscreen = !later && (rect.right + across <= 0 || rect.bottom + down <= 0 ||
        rect.left + across >= innerWidth ||
        (['absolute', 'fixed'].includes(style.position) && rect.top + down > innerHeight * 4
          && rect.top > holder.bottom + innerHeight));
      const limit = (label + ' ' + description + ' ' + counters).match(words);
      const file = upload || el.type === 'file';
      const bytes = file ? (label + ' ' + description).match(size) : null;
      const accept = upload ? el.querySelector('input[type=file]')?.accept
        : el.type === 'file' ? el.accept : '';
      const role = upload ? '' : drawnChoice ? 'radiogroup' :
        el.getAttribute('role') || (el.matches('[contenteditable=true]') ? 'textbox' : '');
      const legend = el.closest('fieldset')?.querySelector('legend');
      const radioGroup = el.type === 'radio' ? el.closest('[role=radiogroup]') : null;
      const grouped = el.type === 'radio' || el.type === 'checkbox' && el.closest('fieldset');
      const groupAsked = grouped ? asked : null;
      const namers = el.type === 'radio' ? [legend, radioGroup, asked]
        : [...Array.from(el.labels || []), ...references.map(id => root.getElementById(id)),
           ...(named ? [] : [asked])];
      // Where the control sits on the page. The scout uses it to tell an application from page chrome.
      const dialog = el.closest('[role=dialog],[role=alertdialog],[aria-modal=true],dialog[open]');
      const scope = dialog
        ? (/cookie|consent|privacy (?:choices|preferences)|tracking/i
            .test((dialog.getAttribute('aria-label') || '') + ' ' + trim(dialog.innerText, 400))
            ? 'cookie' : 'dialog')
        : el.closest('header, nav, footer, [role=banner], [role=navigation], [role=contentinfo]') &&
          !el.closest('form')?.querySelector('input[type=file], textarea') ? 'chrome'
        : el.type === 'search' || el.getAttribute('role') === 'searchbox' || el.closest('[role=search]')
          ? 'search' : 'page';
      const inSection = option && isSection(el.closest('fieldset'));
      const radioLabel = radioGroup?.getAttribute('aria-label') ||
        (radioGroup?.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
          .map(id => referenceText(id, radioGroup)).filter(Boolean).join(' ');
      const radios = !drawnChoice && role === 'radiogroup'
        ? Array.from(el.querySelectorAll('[role=radio]')).slice(0, 5001) : [];
      const checked = radios.filter(r => r.getAttribute('aria-checked') === 'true');
      let options = [];
      if (drawnChoice) {
        options = choices.map(button => ({value: trim(button.innerText), label: trim(button.innerText),
                                          disabled: button.disabled}));
      } else if (radios.length) {
        options = radios.map(radio => {
          const labelled = (radio.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean)
            .map(id => referenceText(id, radio)).join(' ').trim();
          const value = trim(radio.getAttribute('data-value') || radio.getAttribute('value'));
          const label = trim(labelled || radio.getAttribute('aria-label') ||
            Array.from(radio.labels || [], part => part.innerText).join(' ').trim() ||
            radio.innerText?.trim() || radio.closest('label')?.innerText || value);
          return {value: value || label, label, disabled: !label || radio.matches(':disabled') ||
            radio.getAttribute('aria-disabled') === 'true' || radio.closest('[role=radiogroup]') !== el};
        });
      } else if (el instanceof HTMLSelectElement) {
        options = Array.from(el.options).slice(0, 5001).map(option => ({
          value: String(option.value).slice(0, 1000),
          label: trim(option.textContent), disabled: option.disabled
        }));
      } else if (role) {
        const owned = root.getElementById(el.getAttribute('aria-controls') || '') || el;
        options = Array.from(owned.querySelectorAll('[role=option]')).slice(0, 5001)
          .map(option => ({value: trim(option.textContent), label: trim(option.textContent),
                          disabled: option.getAttribute('aria-disabled') === 'true'}));
      }
      return {
        slot,
        mirror_slot: mirror ? controls.indexOf(owner) : -1,
        checked_value: checked.length === 1
          ? checked[0].getAttribute('data-value') ?? checked[0].getAttribute('value') : null,
        dom_id: uploadName || el.id,
        submit_name: el.name || '',
        stable: el.getAttribute('data-ui') || '',
        label,
        question: label,
        legacy_label: legacyLabel,
        description,
        name: trim(uploadName || el.name || el.id, 200),
        hint: trim(el.getAttribute('placeholder'), 200),
        kind: upload ? 'file' : drawnChoice || role && !el.matches('input,textarea,select') ? 'custom' :
          (el.type || el.tagName.toLowerCase()),
        role,
        required: !!el.required || el.getAttribute('aria-required') === 'true'
          || !hosted && (namers.some(marked) || /[*\u2731\uff0a]\s*$/.test(beside)),
        disabled: el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true',
        hidden,
        offscreen: !hidden && offscreen,
        multiple: !!el.multiple || !!several,
        max_length: Number.isInteger(el.maxLength) && el.maxLength >= 0 ? el.maxLength : null,
        max_words: limit ? Number(limit[1] || limit[2] || limit[3]) : null,
        max_bytes: bytes ? Math.round(Number(bytes[1]) * {kb: 1e3, mb: 1e6, gb: 1e9}[bytes[2].toLowerCase()])
          : null,
        accept: trim(accept, 200),
        step: step ? step.index + 1 : null,
        options,
        ...(el.type === 'radio' || el.type === 'checkbox' && !drawnChoice
          // A radio button the page gave no value is known by its words.
          ? {option: trim(el.type === 'radio' && !el.hasAttribute('value') && label || el.value, 1000)} : {}),
        group_label: trim(radioLabel || inSection && beside || ownText(legend) || ownText(groupAsked)
          || option && beside),
        legacy_group_label: trim(legend?.textContent),
        scope,
        action: form?.action || location.href,
        method: form?.method || '',
        enctype: form?.enctype || '',
        form: form ? Array.from(document.forms).indexOf(form) : -1,
        current: upload ? el.querySelector('input[type=file]')?.files?.length ||
            el.querySelector('.file-upload__filename')?.innerText || 0 :
          radios.length
            ? options[radios.findIndex(r => r.getAttribute('aria-checked') === 'true')]?.label || '' :
          drawnChoice
            ? trim(choices.find(button => button.getAttribute('aria-pressed') === 'true')?.innerText) :
          el.type === 'file' ? el.files?.length || 0 :
            ['checkbox','radio'].includes(el.type) ? el.checked :
            ['checkbox','switch'].includes(role) ? el.getAttribute('aria-checked') === 'true' :
            el.type === 'select-multiple' ? Array.from(el.selectedOptions, opt => opt.value) :
            several ? Array.from(several.querySelectorAll('[class*="multi-value__label"]'),
                                 item => item.innerText) :
            el.closest('[class*="value-container"]')?.querySelector('[class*="single-value"]')?.innerText ??
              el.value ?? el.getAttribute('aria-valuetext') ?? el.getAttribute('data-value') ??
              (el.isContentEditable ? el.innerText : ''),
      };
    });
}
""".replace("CONTROLS", CONTROLS)
    .replace("STEPS", STEPS)
    .replace("OPENER", OPENER.strip())
)


def _signature(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def choose_radio(group: ElementHandle, options: list[dict[str, Any]], label: str) -> bool:
    """Click only a unique, enabled radio in this group, never a submit button."""
    matches = [i for i, item in enumerate(options) if item["label"] == label and not item["disabled"]]
    radios = group.query_selector_all("[role=radio]")
    if len(matches) != 1 or len(radios) != len(options):
        return False
    radio = radios[matches[0]]
    if not radio.evaluate(
        """el => !el.closest('a, [aria-disabled=true]') &&
        (!el.closest('button') || el.closest('button').type === 'button') &&
        !el.matches('input:not([type=radio])')"""
    ):
        return False
    radio.click(timeout=1700)
    return True


def tick(control: ElementHandle, on: bool, timeout: float) -> None:
    """Set a radio button or box. One the site hides, drawing its own in its place, is pressed itself."""
    if control.is_visible():
        control.set_checked(on, timeout=timeout)
    elif control.is_checked() != on:
        control.evaluate("el => el.click()")


def element_at(frame: Frame, slot: int, *, hosted: bool) -> ElementHandle:
    handle = frame.evaluate_handle(f"(hosted) => ({CONTROLS})(hosted)[{slot}]", hosted)
    element = handle.as_element()
    if element is None:
        handle.dispose()
        raise WorkspaceStateError("A form control moved while it was being filled.")
    return element


def _address(url: str) -> tuple[str, str, int]:
    parts = urlsplit(url)
    if parts.scheme not in {"https", "http"} or not parts.hostname or parts.username is not None:
        raise ValueError("A form needs a regular HTTP or HTTPS link.")
    return parts.scheme, parts.hostname.lower(), parts.port or (443 if parts.scheme == "https" else 80)


def _same_page(a: str, b: str) -> bool:
    def key(value: str) -> Any:
        parts = urlsplit(value)
        return _address(value), urlunsplit(("", "", parts.path or "/", parts.query, ""))

    return bool(key(a) == key(b))


def _public(host: str) -> bool:
    try:
        return all(
            ipaddress.ip_address(str(row[4][0]).split("%", 1)[0]).is_global
            for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        )
    except OSError, ValueError:
        return False


def _guard(page: Page, initial: str) -> None:
    original = _address(initial)
    local_form = original[1] in {"localhost", "127.0.0.1", "::1"}
    hosts: dict[str, bool] = {}

    def allow(route: Route) -> None:
        request = route.request
        try:
            target = _address(request.url)
            if request.method not in {"GET", "HEAD"}:
                route.abort()
                return
            if (
                request.is_navigation_request()
                and request.frame == page.main_frame
                and not _same_page(initial, request.url)
            ):
                route.abort()
                return
            if target[1] not in hosts:
                hosts[target[1]] = _public(target[1]) if not local_form else False
            if hosts[target[1]] or (local_form and target == original):
                response = route.fetch(timeout=10_000, max_redirects=0)
                if 300 <= response.status < 400:
                    if greenhouse.posting(initial) and "error=true" in response.headers.get("location", ""):
                        # Greenhouse sends a removed posting back to its board this way.
                        route.fulfill(status=410, content_type="text/plain", body="Removed")
                    else:
                        route.abort()
                else:
                    route.fulfill(response=response)
                return
        except Error, ValueError:
            pass
        route.abort()

    page.context.route("**/*", allow)
    page.context.route_web_socket(re.compile(".*"), lambda ws: ws.close())


# Ashby starts some names with an ID it makes anew at every visit, before the question's own.
_UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_VISIT = re.compile(rf"^{_UUID}_(?={_UUID}$)")


def _extract(
    page: Page, saved: str, *, live: bool = False, anywhere: bool = False, scoped: bool = False
) -> tuple[list[dict[str, Any]], bool]:
    """Read the page's controls. `anywhere` reads wherever the scout reached (not only the saved
    link); `scoped` keeps each row's `scope` (page, dialog, cookie, chrome or search)."""
    if not anywhere and not _same_page(page.url, saved):
        raise WorkspaceStateError("The page left the application's saved link.")
    if len(page.frames) > MAX_FRAMES:
        raise WorkspaceStateError("This form has more browser frames than can be reviewed together.")
    fields: list[dict[str, Any]] = []
    radio: dict[tuple[int, int, str], dict[str, Any]] = {}
    seen: dict[tuple[Any, ...], int] = {}
    seen_legacy: dict[tuple[Any, ...], int] = {}
    fee = False
    hosted = greenhouse.posting(saved) is not None
    for frame_index, frame in enumerate(page.frames, start=1):
        try:
            frame_hidden = frame != page.main_frame and not frame.frame_element().is_visible()
            if not fee and not frame_hidden:
                fee = frame.evaluate(
                    r"""() => new RegExp('\\b(?:application|processing|submission|registration)\\s+fees?\\b'
                           + '|\\bpay to apply\\b', 'i')
                           .test(document.body?.innerText.slice(0, 100_000) || '')"""
                )
            rows = frame.evaluate(READ_FIELDS, hosted)
        except Error as exc:
            if frame != page.main_frame and "detached" in str(exc):
                continue  # The page took it away meanwhile, as adverts do: it holds nothing to fill in.
            raise
        checkboxes = Counter(
            (row["form"], row["submit_name"])
            for row in rows
            if row["kind"] == "checkbox" and row["submit_name"]
        )
        group_slots: dict[int, str] = {}
        for row in rows:
            # Captcha plumbing is read the same way when a form is scanned and when it is checked
            # again, so its answer, which a solved captcha changes, is never compared.
            if _CAPTCHA.fullmatch(row["submit_name"]) or _CAPTCHA.fullmatch(row["dom_id"]):
                continue
            if (
                len(fields) >= MAX_FIELDS
                or len(row["options"]) > MAX_OPTIONS
                or len(row["label"]) + len(row["description"]) > 60_000
            ):
                raise WorkspaceStateError(
                    "This form has too many controls or choices, or a field is too long to review."
                )
            row["frame"] = frame_index
            row["hidden"] = row["hidden"] or frame_hidden
            scope = row.pop("scope")
            if scoped:
                row["scope"] = scope
            slot = row.pop("slot")
            mirror = group_slots.get(row.pop("mirror_slot", -1))
            checked = row.pop("checked_value", None)
            current = row.pop("current")
            stable = row.pop("stable")
            name = row.pop("submit_name")
            dom_id = row.pop("dom_id")
            legacy_label = row.pop("legacy_label")
            legacy_group = row.pop("legacy_group_label")
            if row["kind"] == "checkbox":
                row["group_label"] = re.sub(r"\s*[*\u2731\uff0a]+$", "", row["group_label"])
                if row["group_label"] or checkboxes[row["form"], name] > 1:
                    # Individual controls still need their option labels for browser review; `choice`
                    # keeps the option's own words for its group (see `checkbox_groups`).
                    row.update(grouped_checkbox=True, question=row["group_label"], choice=row["label"])
                if row["group_label"] and row["group_label"] != row["label"]:
                    row["label"] = f"{row['group_label']}: {row['label']}"
                if legacy_group and legacy_group != legacy_label:
                    legacy_label = f"{legacy_group}: {legacy_label}"
            if row["kind"] == "radio" and row["name"]:
                key = (frame_index, row["form"], name or row["name"])
                option = {"value": row["option"], "label": row["label"], "disabled": row["disabled"]}
                if (group := radio.get(key)) is not None:
                    group["options"].append(option)
                    group["required"] |= row["required"]
                    group["disabled"] &= row["disabled"]
                    group["hidden"] &= row["hidden"]
                    group["offscreen"] &= row["offscreen"]
                    if live:
                        group["_slots"].append(slot)
                    if current:
                        group["_current"] = row["option"]
                    continue
                radio[key] = row
                row["options"] = [option]
                row["label"] = row["group_label"] or row["name"]
                legacy_label = legacy_group or row["name"]
                current = row["option"] if current else ""
            if row["kind"] == "radio":
                row["question"] = row["group_label"]
            identity = (
                frame_index,
                row["form"],
                row["kind"],
                row["role"],
                _VISIT.sub("", name) or stable or dom_id or row["label"],
            )
            ordinal = seen.get(identity, 0)
            seen[identity] = ordinal + 1
            row["identity"] = _signature([identity, ordinal])
            if row["role"] == "radiogroup" and row["kind"] == "custom":
                group_slots[slot] = row["identity"]
                if live:
                    row["_checked_value"] = checked
            legacy_identity = (*identity[:4], name or stable or dom_id or legacy_label)
            legacy_ordinal = seen_legacy.get(legacy_identity, 0)
            seen_legacy[legacy_identity] = legacy_ordinal + 1
            if legacy_label != row["label"]:
                row["legacy"] = {
                    "label": legacy_label,
                    "identity": _signature([legacy_identity, legacy_ordinal]),
                }
            descriptor = [
                row["label"],
                row["description"],
                row["required"],
                row["hidden"],
                row["offscreen"],
                row["disabled"],
                row["multiple"],
                row["max_length"],
                row["max_words"],
                row["max_bytes"],
                row["accept"],
                row["step"],
            ]
            if mirror is not None:
                # Bind the association at review time. Moving a field changes its descriptor.
                descriptor.append(mirror)
                if live:
                    row["_radio_owner"] = mirror
            row["descriptor"] = _signature(descriptor)
            if "legacy" in row:
                row["legacy"]["descriptor"] = _signature([legacy_label, *descriptor[1:]])
            if row["hidden"] or row["offscreen"] or row["disabled"]:
                if row["kind"] == "file" and isinstance(current, int) and current:
                    current = element_at(frame, slot, hosted=hosted).evaluate(FILE_INFO)
                row["protected_value"] = _signature(current)
            if row["kind"] == "radio":
                row["_current"] = current
            if live:
                row.update(_slots=[slot], _current=current, _submit_name=name, _dom_id=dom_id)
            row["id"] = f"field-{len(fields) + 1}"
            fields.append(row)
    if not fields:
        raise WorkspaceStateError("There were no application fields at the saved link.")
    for row in fields:
        if (
            row["kind"] in {"radio", "checkbox", "select-one", "select-multiple"}
            or row["role"] == "radiogroup"
        ):
            row["descriptor"] = _signature([row["descriptor"], row["options"], row.get("option")])
            if "legacy" in row:
                legacy = row["legacy"]
                legacy["descriptor"] = _signature([legacy["descriptor"], row["options"], row.get("option")])
        if row["kind"] == "radio":
            if "protected_value" in row:
                row["protected_value"] = _signature(row["_current"])
            if not live:
                row.pop("_current")
    checkbox_groups(fields)
    return fields, fee


_OTHER = re.compile(r"^\s*other\b", re.I)


def checkbox_groups(fields: list[dict[str, Any]]) -> None:
    """Mark each "select all that apply" group: its question, exact option labels, order, many choices.

    A group is two or more checkboxes of one form that share a question (their fieldset's legend
    or group label), or, without one, a submit name. Each checkbox stays its own control, filled
    and checked on the page as before, and carries `group`: the group's key, question, option
    labels in page order, that several may be chosen, its own position, and `signature`, a hash
    of the labels and order that a later look at the live form compares. A text box of the same
    question that follows an "Other" option is marked with `group_other`, the group's key.
    """
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    for row in fields:
        if row["kind"] == "checkbox" and row.get("grouped_checkbox"):
            question = row.get("question") or ""
            key = (row["frame"], row["form"], row.get("step"), question, "" if question else row["name"])
            groups.setdefault(key, []).append(row)
    for parts, members in groups.items():
        if len(members) < 2:
            continue
        options = [str(member.get("choice") or member["label"]) for member in members]
        group = {
            "key": _signature(["checkbox-group", *parts]),
            # A list nothing introduces is named by the form's own word for it, such as "pronouns".
            "question": parts[3] or (parts[4].capitalize() if re.fullmatch("[a-z]{4,}", parts[4]) else ""),
            "options": options,
            "multiple": True,
            "signature": _signature(options),
        }
        for position, member in enumerate(members):
            member["group"] = {**group, "position": position}
        if not any(_OTHER.match(option) for option in options):
            continue
        last = fields.index(members[-1])
        for row in fields[last + 1 : last + 3]:
            if row["kind"] not in {"text", "textarea"} or row["frame"] != members[0]["frame"]:
                continue
            same_question = bool(parts[3]) and row.get("group_label") == parts[3]
            if same_question or _OTHER.match(row.get("label") or "") or "other" in row["name"].casefold():
                row["group_other"] = group["key"]
                break


def scan(url: str) -> tuple[list[dict[str, Any]], bool]:
    """Open the confirmed URL in a clean browser context and read descriptors only."""
    try:
        _address(url)
    except ValueError:
        raise WorkspaceStateError("Save a public HTTP or HTTPS application link before scanning.") from None
    try:
        with sync_playwright() as playwright:
            browser: Browser
            try:
                browser = playwright.chromium.launch(channel="chrome", headless=True, chromium_sandbox=True)
            except Error:
                browser = playwright.chromium.launch(channel="msedge", headless=True, chromium_sandbox=True)
            try:
                context = browser.new_context(service_workers="block", accept_downloads=False)
                page = context.new_page()
                _guard(page, url)
                response = page.goto(url, wait_until="domcontentloaded", timeout=15_000)
                if response is not None and response.status in GONE:
                    raise JobGone(REMOVED)
                if response is not None and turned_away(response.status, response.headers):
                    raise WorkspaceStateError(TURNED_AWAY)
                if response is None or response.status >= 400:
                    raise WorkspaceStateError("The saved link did not load a readable application page.")
                # A slow asset need not prevent reading the fields already present.
                with suppress(TimeoutError):
                    page.wait_for_load_state("load", timeout=3000)
                if moved_on(url, page.url):
                    raise JobGone(REMOVED)
                return _extract(page, url)
            finally:
                browser.close()
    except Error:
        raise WorkspaceStateError(
            "Chrome or Edge could not read a form at the application's saved link."
        ) from None
