from opportunity_discovery.text_search import TextSearch


def test_every_word_counts_in_any_order_and_the_title_comes_first():
    search = TextSearch("firmware intern")
    assert search.matches(["Software Engineer Intern - Firmware", "Synthetic Labs"])
    assert search.matches(["Hardware Internship", "Bring up firmware on synthetic boards."])
    assert not search.matches(["Firmware Engineer", "Senior role"])
    assert not search.matches(["Firmware Engineer, Preinternet Systems"])
    titles = ["Hardware Internship", "Firmware Internship"]
    assert sorted(titles, key=search.missing) == ["Firmware Internship", "Hardware Internship"]
    assert TextSearch("  ").matches(["anything"]) and not TextSearch(None)
