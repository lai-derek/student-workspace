"""What the scout's network boundary lets a page read with POST, and what it stops."""

from __future__ import annotations

from contextlib import suppress

import pytest
from playwright.sync_api import Error, sync_playwright

from scout_sites import site
from student_workspace.form_browser import ScoutGate, _names_a_write

TYPED = "Placeholder-Typed-91"
READ = (
    '{"operationName": "ApiJobPosting", '
    '"query": "query ApiJobPosting($id: String!) { jobPosting(id: $id) { id } }"}'
)

PROBE = """<!doctype html><title>Probe</title><script>
const send = (url, body, headers = {'Content-Type': 'application/json'}) =>
  fetch(url, {method: 'POST', headers, body}).then(r => r.status, () => 'blocked');
(async () => {
  window.results = {
    read: await send('/api/non-user-graphql?op=ApiJobPosting', READ),
    typed: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({search: 'TYPED'})),
    mutation: await send('/api/non-user-graphql?op=ApiThing',
      JSON.stringify({operationName: 'ApiThing', query: '\\nmutation ApiThing { x }'})),
    operation: await send('/api/non-user-graphql?op=ApiThing',
      JSON.stringify({operationName: 'ApiSaveDraft', query: '{ x }'})),
    named: await send('/api/non-user-graphql?op=ApiThing',
      JSON.stringify({query: 'query ApiSubmitForm { x }'})),
    submit: await send('/api/submit-form', READ),
    apply: await send('/api/apply?op=ApiJobPosting', READ),
    query: await send('/api/non-user-graphql?op=ApiSaveDraft', READ),
    file: await send('/api/non-user-graphql?op=ApiJobPosting', (() => {
      const form = new FormData(); form.append('f', new Blob(['x']), 'a.txt'); return form; })(), {}),
    large: await send('/api/non-user-graphql?op=ApiJobPosting', 'x'.repeat(70000),
      {'Content-Type': 'text/plain'}),
  };
  window.done = true;
})();
</script>""".replace("READ", repr(READ)).replace("TYPED", TYPED)


@pytest.fixture
def employer():
    with site() as running:
        yield running


def test_a_post_may_only_read(employer):
    employer.state.pages["/probe"] = PROBE.encode()
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        except Error:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            context = browser.new_context(service_workers="block")
            gate = ScoutGate(context, employer.url)
            gate.remember(TYPED)
            page = context.new_page()
            page.goto(employer.url + "/probe")
            page.wait_for_function("window.done === true", timeout=30_000)
            results = page.evaluate("window.results")
        finally:
            browser.close()
    assert results["read"] == 200
    assert {name: value for name, value in results.items() if name != "read"} == dict.fromkeys(
        ["typed", "mutation", "operation", "named", "submit", "apply", "query", "file", "large"], "blocked"
    )
    # Only the read reached the site, and the stopped typed value is recorded as carried.
    assert [(path, body.decode()) for path, body in employer.posts()] == [
        ("/api/non-user-graphql?op=ApiJobPosting", READ)
    ]
    assert [item.carried for item in gate.blocked if TYPED in item.url or item.carried] == [True]


@pytest.mark.parametrize(
    ("body", "content_type", "write"),
    [
        (
            '{"operationName": "ApiJobPosting", "query": "query ApiJobPosting { jobPosting { id } }"}',
            "application/json",
            False,
        ),
        ('{"query": "{ jobPosting { id title } }"}', "application/json", False),
        (
            '[{"operationName": "ApiJobPosting", "query": "query ApiJobPosting { a }"}]',
            "application/json",
            False,
        ),
        ('{"query": "mutation M { a }"}', "application/json", True),
        ('{"query": "\\n  mutation\\n M { a }"}', "application/json", True),
        ('[{"query": "{ a }"}, {"query": "query X { a }\\nmutation Y { b }"}]', "application/json", True),
        ('{"operationName": "ApiCreateThing", "query": "{ a }"}', "application/json", True),
        ('{"operation": "SubmitApplication"}', "application/json", True),
        ('{"query": "query ApiApplyNow { a }"}', "application/json", True),
        ('{"extensions": {"mutation": "x"}}', "application/json", True),
        ("query { jobPosting { id } }", "application/graphql", False),
        ("mutation { thing }", "application/graphql", True),
        ("action=search&q=python", "application/x-www-form-urlencoded", False),
        ("action=submit&q=python", "application/x-www-form-urlencoded", True),
        ("[" * 100_000 + "]" * 100_000, "application/json", True),
    ],
)
def test_bodies_that_name_a_write(body, content_type, write):
    assert _names_a_write(body, content_type) is write


LEAKS = """<!doctype html><title>Leaks</title>
<form id="f" action="/jobs/1/next" method="post">
<select name="q_auth"><option value="yes" selected>Yes</option></select></form><script>
(async () => {
  const settle = p => p.then(r => r.status, () => 'blocked');
  window.results = {
    path: await settle(fetch('/check/TYPED')),
    query: await settle(fetch('/search?q=TYPED', {method: 'POST', body: '{}',
      headers: {'Content-Type': 'application/json'}})),
  };
  window.done = true;
})();
</script>""".replace("TYPED", TYPED)


def test_typed_values_in_an_address_and_a_page_s_own_form_post_are_stopped(employer):
    employer.state.pages["/leaks"] = LEAKS.encode()
    employer.state.pages["/jobs/1/next"] = b"<p>Next step</p>"
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        except Error:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            context = browser.new_context(service_workers="block")
            gate = ScoutGate(context, employer.url)
            gate.remember(TYPED)
            page = context.new_page()
            page.goto(employer.url + "/leaks")
            page.wait_for_function("window.done === true", timeout=30_000)
            results = page.evaluate("window.results")
            # A native form post holds only a choice the scout made, no typed value: still stopped.
            with pytest.raises(Error), page.expect_navigation(timeout=10_000):
                page.evaluate("document.getElementById('f').submit()")
        finally:
            browser.close()
    assert results == {"path": "blocked", "query": "blocked"}
    assert all(TYPED not in path for _method, path, _body in employer.log)
    assert employer.posts() == []
    assert [item.url.rsplit("/", 2)[-2:] for item in gate.blocked][-1] == ["1", "next"]


CHOICES = """<!doctype html><title>Choices</title><script>
const send = (url, body, headers) =>
  fetch(url, {method: 'POST', headers, body}).then(r => r.status, () => 'blocked');
const json = {'Content-Type': 'application/json'};
(async () => {
  const form = new FormData(); form.append('q_auth', 'yes');
  window.results = {
    json: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({q_auth: 'yes'}), json),
    nested: await send('/api/non-user-graphql?op=ApiJobPosting',
      JSON.stringify({answers: [{question: 'q_auth', value: 'yes'}]}), json),
    number: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({when: 2, who: 'n'}), json),
    urlencoded: await send('/api/non-user-graphql?op=ApiJobPosting', 'q_auth=yes',
      {'Content-Type': 'application/x-www-form-urlencoded'}),
    multipart: await send('/api/non-user-graphql?op=ApiJobPosting', form, {}),
    label: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({Authorized: 'Yes'}), json),
    text: await send('/api/non-user-graphql?op=ApiJobPosting',
      'variables=' + encodeURIComponent(JSON.stringify({input: {q_auth: 'yes'}})),
      {'Content-Type': 'application/x-www-form-urlencoded'}),
    states: await fetch('/states?q_auth=yes').then(r => r.status, () => 'blocked'),
    read: await send('/api/non-user-graphql?op=ApiJobPosting', READ, json),
    unrelated: await send('/api/non-user-graphql?op=ApiJobPosting',
      JSON.stringify({board: 'acme', posting: '1234'}), json),
    value_alone: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({answer: 'yes'}), json),
    name_alone: await send('/api/non-user-graphql?op=ApiJobPosting', JSON.stringify({q_auth: 'maybe'}), json),
  };
  window.done = true;
})();
</script>""".replace("READ", repr(READ))


def test_choices_the_scout_made_are_form_data_even_without_a_typed_value_or_a_write_word(employer):
    employer.state.pages["/choices"] = CHOICES.encode()
    employer.state.pages["/states"] = b"[]"
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(channel="chrome", headless=True)
        except Error:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
        try:
            context = browser.new_context(service_workers="block")
            gate = ScoutGate(context, employer.url)
            gate.remember_choice(["q_auth", "Authorized"], ["yes"])
            gate.remember_choice(["when", "who"], ["2", "n"])
            page = context.new_page()
            page.goto(employer.url + "/choices")
            page.wait_for_function("window.done === true", timeout=30_000)
            results = page.evaluate("window.results")
            # The same choice in a form that sends itself by its address is still form data.
            with suppress(Error):
                page.evaluate("location.href = '/states?q_auth=yes'")
                page.wait_for_timeout(300)
            assert page.url.endswith("/choices")
        finally:
            browser.close()
    stopped = ["json", "nested", "number", "urlencoded", "multipart", "label", "text"]
    passed = ["read", "unrelated", "value_alone", "name_alone"]
    assert results["states"] == 200  # A list that depends on the choice is an ordinary read.
    assert {name: results[name] for name in stopped} == dict.fromkeys(stopped, "blocked")
    assert {name: results[name] for name in passed} == dict.fromkeys(passed, 200)
    # The reads reached the site; none of the stopped requests did, and each was recorded as form data.
    assert len(employer.posts()) == len(passed)
    assert all(b'q_auth":"yes' not in body and b'yes"}]' not in body for _path, body in employer.posts())
    assert len(gate.blocked) == len(stopped) + 1 and all(item.carried for item in gate.blocked)
