import pytest

from agent.text import normalize_prose

EM_DASH = chr(0x2014)
EN_DASH = chr(0x2013)
NB_HYPHEN = chr(0x2011)
RIGHT_QUOTE = chr(0x2019)
LEFT_DOUBLE = chr(0x201C)
RIGHT_DOUBLE = chr(0x201D)
ELLIPSIS = chr(0x2026)
NBSP = chr(0x00A0)
ZERO_WIDTH = chr(0x200B)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (f"a {EM_DASH} b", "a - b"),
        (f"a {EN_DASH} b", "a - b"),
        (f"non{NB_HYPHEN}breaking", "non-breaking"),
        (f"don{RIGHT_QUOTE}t", "don't"),
        (f"{LEFT_DOUBLE}quoted{RIGHT_DOUBLE}", '"quoted"'),
        (f"wait{ELLIPSIS}", "wait..."),
        (f"hard{NBSP}space", "hard space"),
        (f"zero{ZERO_WIDTH}width", "zerowidth"),
    ],
)
def test_typographic_punctuation_is_folded_to_ascii(raw, expected):
    assert normalize_prose(raw) == expected


def test_plain_text_is_left_alone():
    text = "Guard the loop bound, since index can reach len(items)."

    assert normalize_prose(text) == text


def test_the_result_survives_a_windows_console_encoding():
    folded = normalize_prose(f"a {EM_DASH} b, don{RIGHT_QUOTE}t {ELLIPSIS} stop")

    assert folded.encode("cp1252").decode("cp1252") == folded


def test_code_and_symbols_are_untouched():
    text = "if x <= 3 and y != 'a': return x_y[0]  # 100% fine"

    assert normalize_prose(text) == text


def test_every_translation_maps_to_printable_ascii():
    from agent.text import TRANSLATIONS

    for replacement in TRANSLATIONS.values():
        assert replacement.isascii()
