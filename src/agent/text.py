TRANSLATIONS = {
    0x2010: "-",  # hyphen
    0x2011: "-",  # non-breaking hyphen
    0x2012: "-",  # figure dash
    0x2013: "-",  # en dash
    0x2014: "-",  # em dash
    0x2015: "-",  # horizontal bar
    0x2018: "'",  # left single quote
    0x2019: "'",  # right single quote
    0x201A: "'",  # single low quote
    0x201B: "'",  # single high reversed quote
    0x201C: '"',  # left double quote
    0x201D: '"',  # right double quote
    0x201E: '"',  # double low quote
    0x201F: '"',  # double high reversed quote
    0x2026: "...",  # ellipsis
    0x00A0: " ",  # no-break space
    0x2007: " ",  # figure space
    0x202F: " ",  # narrow no-break space
    0x200B: "",  # zero-width space
    0x200D: "",  # zero-width joiner
    0xFEFF: "",  # byte order mark
}


def normalize_prose(text: str) -> str:
    """Fold a model's typographic punctuation to ASCII before it becomes a review comment.

    Models reach for en dashes, curly quotes, and non-breaking hyphens. Those crash a
    cp1252 console, read inconsistently on GitHub, and contradict the prose rules this
    project holds its own files to. Code points are spelled numerically because the
    repo's own style check rejects these characters appearing literally in source.
    """
    return text.translate(TRANSLATIONS)
