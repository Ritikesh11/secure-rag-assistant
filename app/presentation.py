"""Display-only formatting; never removes policy conditions or changes retrieval."""

import re


def starters(user):
    prompts = {
        "finance": "Compare Q2 and Q3 2026 revenue and margin",
        "hr": "How do I fix a mistake on my payslip?",
        "marketing": "What did we spend on UAE partner events?",
        "legal": "Who can sign the non-disclosure agreement?",
        "engineering": "How long do we keep database copies?",
        "all": "Compare Q2 and Q3 2026 revenue and margin",
    }
    specific = next((prompts[d] for d in user.departments if d in prompts), None)
    return [specific or "How early should I register an office guest?",
            "Is doing my job from my apartment okay?", "Get a copy of the employee handbook"]


def chat_markdown(text):
    """Keep text styling but disable untrusted Markdown links and automatic image loads."""
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def clean_answer(answer, sources=()):
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", answer.strip())
    references = set()
    for source in sources:
        title = source.title
        if not title:
            continue
        suffix = rf",?\s*page\s+{source.page}" if source.page else ""
        label = re.escape(title) + suffix
        text = re.sub(rf"(?:\u3010{label}\u3011|\({label}\))", "", text, flags=re.I)
        references.add(re.sub(r"\s+", "", title).casefold())
        if source.page:
            references.add(re.sub(r"\s+", "", f"{title} (page {source.page})").casefold())

    lines = []
    for line in text.splitlines():
        if line.startswith("Sources: "):
            labels = [re.sub(r"\s+", "", item).casefold() for item in line[9:].split(";")]
            if labels and all(item in references for item in labels):
                continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"[^\S\n]+([.,])", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def filter_documents(sources, query="", department="All departments", file_type="All types"):
    from pathlib import Path

    query = query.strip().casefold()
    return sorted(
        (
            source
            for source in sources
            if (department == "All departments" or source.department == department)
            and (file_type == "All types" or Path(source.source).suffix.lower() == file_type)
            and (not query or query in f"{source.title} {Path(source.source).name}".casefold())
        ),
        key=lambda source: (source.title.casefold(), source.source),
    )
