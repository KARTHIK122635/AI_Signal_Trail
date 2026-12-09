"""Tests for clean HTML/text extraction and whitespace normalization."""

from __future__ import annotations

from app.processing.text_cleaner import clean_article_text


def test_clean_article_text_strips_tags_scripts_styles_nav_and_ads() -> None:
    raw_html = """
    <html>
      <head>
        <style>.banner { color: red; }</style>
        <script>alert("xss");</script>
      </head>
      <body>
        <nav class="navbar"><a href="/">Home</a> <a href="/jobs">Jobs</a></nav>
        <div class="advertisement">Sponsored: Buy CloudGPUs Today!</div>
        <article>
          <h1>Startup Alpha Raises $15M Series A</h1>
          <p>Startup   Alpha announced &amp; closed a $15M Series A round led by Benchmark.</p>
          <p>The company builds deterministic compilers for AI accelerators.\u200b</p>
          <p>Subscribe now</p>
        </article>
        <aside class="sidebar">Related Links</aside>
        <footer>Copyright 2026 Tech News Media</footer>
      </body>
    </html>
    """

    result = clean_article_text(raw_html)
    assert "Startup Alpha closed" in result.clean_text or "Startup Alpha announced & closed" in result.clean_text
    assert "deterministic compilers" in result.clean_text
    assert "<p>" not in result.clean_text
    assert "alert(" not in result.clean_text
    assert ".banner" not in result.clean_text
    assert "Buy CloudGPUs" not in result.clean_text
    assert "Copyright 2026" not in result.clean_text
    assert "Related Links" not in result.clean_text
    assert "Subscribe now" not in result.clean_text
    assert "   " not in result.clean_text
    assert "\u200b" not in result.clean_text
    assert "\n\n" in result.clean_text
    assert result.extraction_status == "complete"


def test_clean_article_text_falls_back_gracefully_without_fabrication() -> None:
    result = clean_article_text(
        raw_content="<script>only_js()</script>",
        fallback_summary="<p>Short RSS summary text here.</p>",
    )
    assert result.clean_text == "Short RSS summary text here."
    assert result.extraction_status == "partial"

    empty_result = clean_article_text(raw_content=None, fallback_summary=None, fallback_title=None)
    assert empty_result.clean_text == ""
    assert empty_result.word_count == 0


def test_text_cleaner_marks_title_only_content_as_fallback_not_complete() -> None:
    title = "Title Only Story Headline With More Than Twelve Words Included Here Today"
    result = clean_article_text(
        raw_content=f"<article><h1>{title}</h1></article>",
        fallback_summary=None,
        fallback_title=title,
    )
    assert result.extraction_status == "fallback"
    assert result.clean_text == title
