"""Conservative literal checks, not unit conversion or a fact checker."""

import re

NUMBER_WORDS = {
    word: str(i)
    for i, word in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
    )
}
COUNT = re.compile(
    r"\b("
    + "|".join(NUMBER_WORDS)
    + r")(?=\s+(?:(?:business|working|calendar)\s+)?(?:days?|weeks?|months?|years?|hours?|minutes?|rows?|dollars?|percent|requests?|records?|employees?)\b)",
    re.I,
)
NUMBER = re.compile(
    r"(?<!\w)[+-]?\d+(?:[.,]\d+)*(?:\s?(?:million|billion|thousand|percent|[kmb])\b|\s?%|(?=\b))",
    re.I,
)


def numeric_constraints(text):
    text = COUNT.sub(lambda match: NUMBER_WORDS[match[0]], text.lower())
    values = set()
    for match in NUMBER.finditer(text):
        value = re.sub(r"\s+", "", match[0]).replace(",", "")
        for word, suffix in (
            ("million", "m"),
            ("billion", "b"),
            ("thousand", "k"),
            ("percent", "%"),
        ):
            value = value.replace(word, suffix)
        values.add(value)
    return values
