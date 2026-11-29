"""Citation substring checks with limited typographic normalization."""

from agent.citations import normalize, quote_in_source


def test_verbatim_and_whitespace_normalized_quotes_match():
    source = "The Company shall\n have thirty (30) calendar days."
    assert quote_in_source("The Company shall have thirty (30) calendar days.", source)
    assert quote_in_source("The Company shall\n have thirty (30) calendar days.", source)


def test_typographic_quotes_and_dashes_normalize():
    assert normalize("Company’s 30—day window") == "Company's 30-day window"
    assert quote_in_source("Company's 30-day window", "Company’s 30—day window")


def test_altered_word_is_not_a_valid_citation_and_matching_is_case_sensitive():
    source = "The Company may elect to purchase shares."
    assert not quote_in_source("The Company will elect to purchase shares.", source)
    assert not quote_in_source("the Company may elect to purchase shares.", source)


def test_empty_or_missing_quote_never_matches():
    assert not quote_in_source("", "Some source text")
    assert not quote_in_source("   ", "Some source text")
    assert not quote_in_source(None, "Some source text")
