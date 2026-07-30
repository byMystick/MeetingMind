from scripts.evaluate_asr_benchmark import (
    normalize_text,
    parse_whispercpp_timestamp,
    timestamps_are_valid,
    word_error_rate,
)


def test_word_error_rate_normalizes_case_punctuation_and_yo() -> None:
    assert normalize_text("Ёлка, ТЕСТ!") == ["елка", "тест"]
    assert word_error_rate("Один точный текст", "один точный текст.") == 0.0
    assert word_error_rate("Один точный текст", "один другой текст") == 1 / 3


def test_timestamp_validation_rejects_reversed_or_out_of_bounds_segments() -> None:
    assert parse_whispercpp_timestamp("00:01:02,500") == 62.5
    assert timestamps_are_valid([(0.0, 2.0), (1.5, 3.0)], 3.0)
    assert not timestamps_are_valid([(2.0, 1.0)], 3.0)
    assert not timestamps_are_valid([(2.0, 2.0)], 3.0)
    assert not timestamps_are_valid([(0.0, 5.0)], 3.0)
