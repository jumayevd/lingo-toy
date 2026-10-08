from toy_server.text import SentenceSplitter, clean_for_speech


def split_stream(chunks: list[str]) -> list[str]:
    s = SentenceSplitter()
    out = []
    for c in chunks:
        out += s.feed(c)
    return out + s.flush()


def test_splits_streamed_sentences():
    assert split_stream(["Hello the", "re! How are", " you? I'm fine."]) == [
        "Hello there!", "How are you?", "I'm fine.",
    ]


def test_keeps_decimals_and_abbreviations_together():
    assert split_stream(["It costs 3.5 dollars, e.g. at the shop. ", "Ok."]) == [
        "It costs 3.5 dollars, e.g. at the shop.", "Ok.",
    ]


def test_keeps_closing_quotes_and_guillemets():
    assert split_stream(['The word is «Salom.» He said "hi." Then ', "we left."]) == [
        "The word is «Salom.»", 'He said "hi."', "Then we left.",
    ]


def test_breaks_very_long_clause():
    parts = split_stream(["word " * 100])
    assert len(parts) > 1
    assert all(len(p) <= 221 for p in parts)


def test_clean_for_speech_strips_markdown_and_emoji():
    assert clean_for_speech("**Great** job! 🎉 Say `apple`.") == "Great job! Say apple."
