from scripts.progress import render


def _issue(number, state, milestone, labels=()):
    return {
        "number": number, "title": f"t{number}", "state": state, "url": f"https://x/{number}",
        "labels": [{"name": name} for name in labels],
        "milestone": {"number": milestone, "title": f"H{milestone}"} if milestone else None,
    }


def test_render_counts_and_orders_by_milestone():
    text = render([_issue(5, "OPEN", 2, ["gate"]), _issue(3, "CLOSED", 1), _issue(4, "OPEN", 1), _issue(9, "OPEN", None)])
    assert "**1 of 3 issues closed.**" in text
    assert "| H1 | 1 | 2 |" in text and "| H2 | 0 | 1 |" in text
    assert text.index("## H1") < text.index("## H2")
    assert "- [x] [#3](https://x/3) t3" in text
    assert "t5 `gate`" in text
    assert "t9" not in text
