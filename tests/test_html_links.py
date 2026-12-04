"""Html notes keep the targets of their links when they become text."""

import pytest

from mstodo_mcp.model import html_to_text

DOC = "https://example.com/doc"


@pytest.mark.parametrize(
    ("html", "text"),
    [
        (f'<p>See <a href="{DOC}">the document</a>.</p>', f"See the document ({DOC})."),
        (f'<a href="{DOC}"><b>bold</b> words</a>', f"bold words ({DOC})"),
        (f'<a href="{DOC}">{DOC}</a>', DOC),  # the text is the target: said once
        (f'<a href=" {DOC} ">\n {DOC} </a>', DOC),
        (f'<a href="{DOC}"></a> next', f"{DOC} next"),  # no text: the target stands in for it
        (f'<a href="{DOC}"><img src="logo.png"></a>', DOC),
        ('<a href="HTTP://example.com">site</a>', "site (HTTP://example.com)"),
        ('<a href="mailto:dana@example.com">Dana</a>', "Dana (mailto:dana@example.com)"),
        ('<a href="mailto:dana@example.com">dana@example.com</a>', "dana@example.com"),
        (
            '<p><a href="https://a.example">one</a></p><p><a href="https://b.example">two</a></p>',
            "one (https://a.example)\ntwo (https://b.example)",
        ),
    ],
)
def test_a_link_keeps_its_target(html, text):
    assert html_to_text(html) == text


@pytest.mark.parametrize(
    "html",
    [
        '<a href="javascript:alert(1)">click</a>',
        '<a href="file:///etc/passwd">click</a>',
        '<a href="#top">click</a>',
        '<a href="/relative/page">click</a>',
        '<a href="">click</a>',
        '<a name="anchor">click</a>',
    ],
)
def test_only_web_and_mail_targets_are_kept(html):
    assert html_to_text(html) == "click"
