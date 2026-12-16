from file_governance.core.paths import glob_regex, is_excluded


def test_glob_semantics():
    assert glob_regex("a/**/cache").match("a/cache")
    assert glob_regex("a/**/cache").match("a/x/y/cache")
    assert not glob_regex("a/*/cache").match("a/x/y/cache")
    assert glob_regex("**/photo-?.jpg").match("x/photo-1.jpg")
    assert not glob_regex("**/photo-?.jpg").match("x/photo-12.jpg")


def test_exclusion_explain_uses_most_specific():
    match = is_excluded("a/cache/file.tmp", [("r1", "**/*.tmp"), ("r2", "a/cache/*.tmp")])
    assert match == ("r2", "a/cache/*.tmp")
