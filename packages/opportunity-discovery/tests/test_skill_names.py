"""5.4: the AI reads skill names from postings; the app checks them, merges names and counts
across recent searches. A fake AI and synthetic postings only."""

from datetime import UTC, datetime, timedelta

from student_workspace.state import atomic_json

from opportunity_discovery import finder, skill_names, skills
from tests.test_find_flow import root  # noqa: F401 - fixture

TEXT_A = (
    "Requirements:\n"
    "- Experience with cpp and oscilloscopes\n"
    "- No Rust needed\n"
    "Preferred qualifications:\n"
    "- KiCad layout\n"
)
TEXT_B = "Requirements:\n- Comfortable with oscilloscopes and Python\n- cpp for test fixtures\n"


def _role(identifier, text, title="Test Intern"):
    return {
        "id": identifier,
        "kind": "role",
        "title": title,
        "employer": "Synthetic Labs",
        "opening": "listed",
        "requirements_text": text,
        "evidence": {"work": {"value": ""}},
    }


A = _role("opp_" + "a" * 16, TEXT_A)
B = _role("opp_" + "b" * 16, TEXT_B)
C = _role("opp_" + "c" * 16, "Requirements:\n- Python scripting\n- Git\n")


class Reader:
    def __init__(self, answers):
        self.answers = answers
        self.sent: list[dict] = []

    def __call__(self, payload):
        self.sent.append(payload)
        return self.answers[len(self.sent) - 1], {
            "model": "fake-model",
            "input_tokens": 30,
            "output_tokens": 9,
        }


def _skill(name, as_written, required=True):
    return {"name": name, "as_written": as_written, "required": required}


def test_only_skills_in_the_postings_own_words_are_kept_and_names_are_merged(root):  # noqa: F811
    reader = Reader(
        [
            {
                "roles": [
                    {
                        "role_id": A["id"],
                        "skills": [
                            _skill("cpp", "cpp"),  # the fixed list's name: C++
                            _skill("Oscilloscope use", "oscilloscopes"),
                            _skill("Rust", "Rust"),  # negated in the posting
                            _skill("Verilog", "Verilog"),  # not in the posting
                            _skill("KiCad", "KiCad layout", required=False),  # the fixed list: PCB design
                        ],
                    },
                    {"role_id": "opp_" + "f" * 16, "skills": [_skill("Python", "Python")]},
                ]
            },
            {
                "roles": [
                    {
                        "role_id": B["id"],
                        "skills": [
                            _skill("oscilloscope USE", "oscilloscopes"),  # merged with the first name
                            _skill("Python", "python"),
                            _skill("C++", "cpp for test fixtures"),
                        ],
                    }
                ]
            },
        ]
    )
    meta = skill_names.extract(root, [A], reader)
    assert meta["calls"] == 1 and meta["kept"] == 3 and meta["refused"] == 2
    read = skill_names.for_results(root, [A])[A["id"]]
    assert set(read) == {"C++", "Oscilloscope use", "PCB design"}
    assert read["C++"]["level"] == "required" and read["PCB design"]["level"] == "preferred"
    assert read["C++"]["excerpt"] == "Experience with cpp and oscilloscopes"
    skill_names.extract(root, [A, B], reader)
    # Only the new posting was sent, with the names already known so the AI can reuse them.
    assert [row["role_id"] for row in reader.sent[1]["roles"]] == [B["id"]]
    assert "Oscilloscope use" in reader.sent[1]["known_names"]
    assert set(skill_names.for_results(root, [B])[B["id"]]) == {"Oscilloscope use", "Python", "C++"}
    # A posting whose text changed is read again.
    changed = {**A, "requirements_text": TEXT_A + "- Soldering\n"}
    assert skill_names.unread(root, [changed]) == [changed]


def test_counts_use_the_ais_names_and_fall_back_to_the_fixed_list(root):  # noqa: F811
    reader = Reader(
        [
            {
                "roles": [
                    {"role_id": A["id"], "skills": [_skill("Bench measurement", "oscilloscopes")]},
                    {"role_id": B["id"], "skills": [_skill("Bench measurement", "oscilloscopes")]},
                ]
            }
        ]
    )
    skill_names.extract(root, [A, B], reader)
    counted = skills.in_results([A, B, C], extracted=skill_names.for_results(root, [A, B, C]))
    by_name = {entry["skill"]: entry for entry in counted["skills"]}
    assert by_name["Bench measurement"]["roles"] == 2
    assert {source["role_id"] for source in by_name["Bench measurement"]["sources"]} == {A["id"], B["id"]}
    assert counted["read_by_ai"] == 2 and counted["usable"] == 3
    # A skill the AI named can be tracked; a made-up one can't.
    skills.track(root, "Bench measurement", by_name["Bench measurement"]["sources"])
    try:
        skills.track(root, "Underwater welding", [])
    except Exception as exc:  # noqa: BLE001
        assert "Choose a skill" in str(exc)
    else:
        raise AssertionError("an unknown skill was tracked")


def _run(root, identifier, results, days_ago):  # noqa: F811
    created = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat(timespec="seconds")
    path = finder._run_path(root, identifier, create=True)
    atomic_json(path, {"id": identifier, "created_at": created, "status": "done", "results": results})


def test_recent_searches_count_each_role_once_and_keep_the_roles_behind_each_count(root):  # noqa: F811
    _run(root, "find_" + "1" * 16, [A, B, C], 2)
    _run(root, "find_" + "2" * 16, [A, B, C], 1)  # the same roles found again
    _run(root, "find_" + "3" * 16, [_role("opp_" + "d" * 16, TEXT_B), _role("opp_" + "e" * 16, TEXT_B)], 40)
    recent = skill_names.recent(root)
    assert recent["searches"] == 2 and recent["usable"] == 3
    python = next(entry for entry in recent["skills"] if entry["skill"] == "Python")
    assert python["roles"] == 2 and {source["role_id"] for source in python["sources"]} == {B["id"], C["id"]}
    assert "last 30 days (2 searches), each role once" in recent["scope"]
    assert recent["hypothetical_note"] == skills.HYPOTHETICAL
