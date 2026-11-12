import pytest

from check_style import check_file, find_violations, iter_repo_files, main


def rules(text: str, **kwargs) -> list[str]:
    return [violation.rule for violation in find_violations(text, **kwargs)]


def test_plain_ascii_prose_is_clean():
    assert find_violations("Short sentences, plain words, nothing fancy.") == []


@pytest.mark.parametrize(
    "text",
    [
        "an em dash \u2014 here",
        "an en dash \u2013 here",
        "a curly apostrophe \u2019 here",
        "a curly quote \u201c here",
        "a non-breaking\u00a0space",
    ],
)
def test_forbidden_characters_are_flagged(text):
    assert rules(text) == ["forbidden-character"]


def test_emoji_is_flagged():
    assert rules("ship it \U0001f680") == ["emoji"]


def test_banned_word_is_flagged_in_prose():
    assert rules("A robust solution.") == ["banned-word"]


def test_banned_word_inflections_are_flagged():
    assert rules("It scales seamlessly and empowers teams.") == ["banned-word", "banned-word"]


def test_python_identifiers_are_not_flagged():
    assert rules("robust_parser = 1\n", python=True) == []


def test_python_comments_are_flagged():
    assert rules("x = 1  # a comprehensive fix\n", python=True) == ["banned-word"]


def test_python_docstrings_are_flagged():
    assert rules('def f():\n    """Leverage the cache."""\n', python=True) == ["banned-word"]


def test_unparseable_python_still_gets_scanned():
    assert rules("x = '''unterminated\n# a robust idea\n", python=True) == ["banned-word"]


def test_word_checking_can_be_disabled():
    assert rules("A robust solution.", check_words=False) == []


def test_violations_report_line_numbers():
    violations = find_violations("clean line\nbad \u2014 line\n")

    assert [(v.line, v.rule) for v in violations] == [(2, "forbidden-character")]


def test_check_file_reports_paths_relative_to_the_root(tmp_path):
    target = tmp_path / "docs" / "note.md"
    target.parent.mkdir()
    target.write_text("a \u2014 b\n", encoding="utf-8")

    assert check_file(target, tmp_path) == ["docs/note.md:1: forbidden-character, em dash"]


def test_check_file_skips_binary_content(tmp_path):
    target = tmp_path / "blob.bin"
    target.write_bytes(b"\x00\xff a robust idea")

    assert check_file(target, tmp_path) == []


def test_check_file_reports_undecodable_files(tmp_path):
    target = tmp_path / "bad.txt"
    target.write_bytes(b"\xff\xfe not utf-8")

    assert check_file(target, tmp_path) == ["bad.txt:0: encoding, file is not valid utf-8"]


def test_check_file_exempts_the_word_list_itself(tmp_path):
    target = tmp_path / "scripts" / "check_style.py"
    target.parent.mkdir()
    target.write_text('BANNED = ("robust",)\n', encoding="utf-8")

    assert check_file(target, tmp_path) == []


def test_iter_repo_files_skips_noise_directories_and_lockfiles(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "vendored.py").write_text("y = 2\n", encoding="utf-8")
    (tmp_path / "uv.lock").write_text("locked\n", encoding="utf-8")

    assert {path.name for path in iter_repo_files(tmp_path)} == {"app.py"}


def test_main_exits_zero_on_clean_input(tmp_path):
    target = tmp_path / "clean.md"
    target.write_text("All plain ASCII here.\n", encoding="utf-8")

    assert main([str(target)]) == 0


def test_main_exits_one_and_prints_each_violation(tmp_path, capsys):
    target = tmp_path / "dirty.md"
    target.write_text("bad \u2014 dash\n", encoding="utf-8")

    assert main([str(target)]) == 1
    assert "forbidden-character" in capsys.readouterr().out
