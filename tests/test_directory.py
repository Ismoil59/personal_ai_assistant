from assistant.directory import Candidate, Directory, normalize, score_candidate


def c(name, username=None, contact=True, kind="user"):
    return Candidate(1, name, username, kind, contact)


def test_normalize_cyrillic_and_apostrophes():
    assert normalize("Алишер") == "alisher"
    assert normalize("G'ayrat") == "gayrat"


def test_suffix_is_stripped():
    assert score_candidate("Alisherga", c("Alisher Karimov")) >= 0.9


def test_cyrillic_query_matches_latin_name():
    assert score_candidate("Алишер", c("Alisher")) >= 0.9


def test_unrelated_name_scores_low():
    assert score_candidate("Alisher", c("Dilnoza Rahimova")) < 0.55


def test_group_match():
    assert score_candidate("sotuv bo'limi", c("Sotuv bo'limi", kind="group", contact=False)) >= 0.9


def test_confidence():
    a = Candidate(1, "Alisher", None, "user", True, 0.95)
    b = Candidate(2, "Alisher Aka", None, "user", True, 0.93)
    assert not Directory.is_confident([a, b])
    assert Directory.is_confident([a])
