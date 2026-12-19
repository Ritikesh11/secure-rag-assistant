import pytest
from markdown_it import MarkdownIt
from app.presentation import chat_markdown, clean_answer, filter_documents
from app.rag import RetrievedSource


def source(title="Employee Handbook", page=2, department="company", suffix="pdf"):
    return RetrievedSource(
        "text", f"employee-handbook.{suffix}", department, "internal", title, page=page
    )


@pytest.mark.parametrize(
    "citation", ["\u3010Employee Handbook, page\u202f2\u3011", "(Employee Handbook, page 2)"]
)
def test_display_removes_only_known_citations(citation):
    text = f"The allowance is USD 600 per year {citation}.\n\nSources: Employee Handbook (page 2)"
    assert clean_answer(text, [source()]) == "The allowance is USD 600 per year."


def test_unknown_citations_and_policy_conditions_are_not_hidden():
    text = "Five days (requires approval). (Unknown Policy)\nSources: Unknown Policy"
    assert clean_answer(text, [source()]) == text


def test_incorrect_page_is_not_silently_removed():
    assert "page 9" in clean_answer("Answer (Employee Handbook, page 9).", [source()])


def test_document_filters_are_case_insensitive_and_composable():
    files = [source(), source("Marketing Plan", None, "marketing", "md")]
    assert filter_documents(files, "HANDBOOK", "company", ".pdf") == [files[0]]
    assert filter_documents(files, "absent") == []


@pytest.mark.parametrize(
    "payload",
    [
        "![tracking](https://example.invalid/pixel)",
        r"\![tracking](https://example.invalid/pixel)",
        "![tracking][ref]\n\n[ref]: https://example.invalid/pixel",
    ],
)
def test_untrusted_markdown_cannot_load_media_or_hide_links(payload):
    rendered = MarkdownIt("commonmark").render(chat_markdown("**Answer**\n\n" + payload))
    assert "<img" not in rendered and "<a " not in rendered
    assert "https://example.invalid" in rendered and "<strong>Answer</strong>" in rendered
