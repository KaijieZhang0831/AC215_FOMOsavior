from rag.chunker import chunk_markdown


def test_markdown_sections_are_chunked():
    text = """
# Stars

Star growth measures recent repository attention.

# Activity

Activity can include commits and releases.
"""

    chunks = chunk_markdown(
        text=text,
        source="test.md",
        chunk_size=200,
        overlap=20,
    )

    assert len(chunks) == 2

    assert chunks[0].section == "Stars"
    assert chunks[1].section == "Activity"


def test_long_section_is_split():
    text = "# Test\n\n" + ("abc " * 500)

    chunks = chunk_markdown(
        text=text,
        source="test.md",
        chunk_size=200,
        overlap=20,
    )

    assert len(chunks) > 1


def test_chunk_ids_are_stable():
    text = "# Test\n\nhello world"

    first = chunk_markdown(
        text,
        "test.md",
    )

    second = chunk_markdown(
        text,
        "test.md",
    )

    assert first[0].chunk_id == second[0].chunk_id