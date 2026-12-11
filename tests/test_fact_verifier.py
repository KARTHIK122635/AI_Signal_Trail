"""Tests for independent deterministic fact verification and conservative review policy."""

from __future__ import annotations

from datetime import datetime, timezone

from app.extraction.schemas import (
    ExtractionCategory,
    FundraisingData,
    StartupsHiringData,
    TalentLeadershipMovesData,
)
from app.schemas.article import ArticleRecord, compute_content_hash
from app.schemas.story import StoryCluster
from app.verification.fact_verifier import FactVerifier


def _make_cluster(articles_spec: list[tuple[str, str, str]]) -> StoryCluster:
    articles = []
    for idx, (title, url, text) in enumerate(articles_spec):
        articles.append(
            ArticleRecord(
                title=title,
                url=url,
                normalized_url=url,
                published_at=datetime(2026, 12, 9, 9 + idx, 0, tzinfo=timezone.utc),
                source_name=f"Source {idx + 1}",
                clean_text=text,
                fetched_at=datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc),
                content_hash=compute_content_hash(title, text),
            )
        )
    return StoryCluster(
        cluster_id="cluster-verify-test",
        representative_title=articles[0].title,
        representative_url=articles[0].url,
        representative_clean_text=articles[0].clean_text,
        article_count=len(articles),
        source_names=[a.source_name for a in articles],
        source_urls=[a.url for a in articles],
        normalized_urls=[a.normalized_url for a in articles],
        published_dates=[a.published_at for a in articles],
        earliest_published_at=articles[0].published_at,
        latest_published_at=articles[-1].published_at,
        articles=articles,
        cluster_reason="Test cluster",
    )


def test_supported_fundraising_and_url_integrity() -> None:
    cluster = _make_cluster(
        [
            (
                "VectorScale raises $20 million in Series B funding",
                "https://source1.example.com/vs",
                "VectorScale raised $20M in Series B funding led by Sequoia Capital.",
            )
        ]
    )
    data = FundraisingData(
        company="VectorScale",
        round="Series B",
        amount="$20 million",
        investors=["Sequoia Capital"],
        summary="VectorScale raised $20 million in Series B funding led by Sequoia Capital.",
    )
    verifier = FactVerifier()
    res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data,
        source_urls=cluster.source_urls,
        model_confidence=0.92,
        cluster=cluster,
    )
    assert res.verified is True
    assert res.needs_review is False
    assert res.unsupported_facts == []

    # Missing URL and fabricated URL must fail even when model confidence is 0.99
    bad_url_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data,
        source_urls=["https://fabricated.example.com/fake"],
        model_confidence=0.99,
        cluster=cluster,
    )
    assert bad_url_res.verified is False
    assert bad_url_res.needs_review is True
    assert bad_url_res.checked_claims["source_urls"] is False

    empty_url_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data,
        source_urls=[],
        model_confidence=0.99,
        cluster=cluster,
    )
    assert empty_url_res.verified is False
    assert empty_url_res.needs_review is True


def test_unsupported_company_amount_investor_and_unrelated_number_context() -> None:
    # Amount "$50M" appears in an unrelated competitor/market sentence, not VectorScale's round
    cluster = _make_cluster(
        [
            (
                "VectorScale raises $20 million in Series B",
                "https://source1.example.com/vs",
                "Competitor Corp raised $50M last year while the AI market grew. VectorScale raised $20 million in Series B funding led by Sequoia Capital.",
            )
        ]
    )
    verifier = FactVerifier()

    bad_company = FundraisingData(
        company="Hallucinated Inc",
        round="Series B",
        amount="$20 million",
        investors=["Sequoia Capital"],
        summary="Raised $20 million.",
    )
    res_co = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=bad_company,
        source_urls=cluster.source_urls,
        model_confidence=0.98,
        cluster=cluster,
    )
    assert res_co.verified is False
    assert res_co.needs_review is True

    # Extracted competitor's $50M instead of VectorScale's $20M -> flagged!
    wrong_amount = FundraisingData(
        company="VectorScale",
        round="Series B",
        amount="$50M",
        investors=["Sequoia Capital"],
        summary="VectorScale raised $50M.",
    )
    res_amt = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=wrong_amount,
        source_urls=cluster.source_urls,
        model_confidence=0.98,
        cluster=cluster,
    )
    assert res_amt.verified is False
    assert res_amt.needs_review is True
    assert res_amt.checked_claims["amount"] is False

    bad_investor = FundraisingData(
        company="VectorScale",
        round="Series B",
        amount="$20 million",
        investors=["Ghost Ventures"],
        summary="VectorScale raised $20 million.",
    )
    res_inv = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=bad_investor,
        source_urls=cluster.source_urls,
        model_confidence=0.99,
        cluster=cluster,
    )
    assert res_inv.verified is False
    assert res_inv.needs_review is True


def test_talent_moves_person_previous_role_and_new_role_verification() -> None:
    cluster = _make_cluster(
        [
            (
                "VectorScale appoints Dr. Elena Vance as CTO",
                "https://source1.example.com/cto",
                "Dr. Elena Vance previously served as VP of Engineering at CloudCore before joining VectorScale as Chief Technology Officer.",
            )
        ]
    )
    verifier = FactVerifier()

    valid = TalentLeadershipMovesData(
        person="Dr. Elena Vance",
        previous_role="VP of Engineering at CloudCore",
        new_role="CTO at VectorScale",
        summary="Elena Vance became CTO at VectorScale.",
    )
    res_ok = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=valid,
        source_urls=cluster.source_urls,
        model_confidence=0.90,
        cluster=cluster,
    )
    assert res_ok.verified is True
    assert res_ok.needs_review is False

    bad_person = valid.model_copy(update={"person": "John Hallucinated"})
    assert (
        verifier.verify(
            category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
            extracted_data=bad_person,
            source_urls=cluster.source_urls,
            model_confidence=0.95,
            cluster=cluster,
        ).needs_review
        is True
    )

    bad_prev = valid.model_copy(update={"previous_role": "CEO at FakeStartup"})
    res_prev = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=bad_prev,
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert res_prev.verified is False
    assert res_prev.needs_review is True

    bad_new = valid.model_copy(update={"new_role": "CFO at VectorScale"})
    res_new = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=bad_new,
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert res_new.verified is False
    assert res_new.needs_review is True


def test_multi_source_contradiction_low_confidence_and_missing_evidence() -> None:
    contradictory_cluster = _make_cluster(
        [
            (
                "NovaCompute raises $20M Series B",
                "https://s1.example.com/nova",
                "NovaCompute raised $20M in Series B funding led by Accel.",
            ),
            (
                "NovaCompute closes $35M Series B",
                "https://s2.example.com/nova",
                "NovaCompute closed $35M in Series B funding led by Accel.",
            ),
        ]
    )
    verifier = FactVerifier(low_confidence_threshold=0.70)
    data = FundraisingData(
        company="NovaCompute",
        round="Series B",
        amount="$20M",
        investors=["Accel"],
        summary="NovaCompute raised Series B funding led by Accel.",
    )
    res_contra = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data,
        source_urls=contradictory_cluster.source_urls,
        model_confidence=0.95,
        cluster=contradictory_cluster,
    )
    assert res_contra.needs_review is True
    assert any("Multiple distinct funding amounts" in w for w in res_contra.verification_warnings)

    # Even if model sets amount=None on contradictory sources, verifier must still flag contradiction
    data_null_amt = data.model_copy(update={"amount": None})
    res_contra_null = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data_null_amt,
        source_urls=contradictory_cluster.source_urls,
        model_confidence=0.95,
        cluster=contradictory_cluster,
    )
    assert res_contra_null.needs_review is True
    assert any("Multiple distinct funding amounts" in w for w in res_contra_null.verification_warnings)

    # Valuation figure alongside raise amount must NOT trigger a false contradictory-amount warning
    val_cluster = _make_cluster(
        [
            (
                "Robotics startup Mecka raises $126M at $1.4B valuation",
                "https://s1.example.com/mecka",
                "Robotics startup Mecka raised $126M at a $1.4B valuation.",
            )
        ]
    )
    mecka_data = FundraisingData(
        company="Mecka",
        round=None,
        amount="$126M",
        investors=[],
        summary="Mecka raised $126M at a $1.4B valuation.",
    )
    res_val = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=mecka_data,
        source_urls=val_cluster.source_urls,
        model_confidence=0.92,
        cluster=val_cluster,
    )
    assert res_val.verified is True
    assert res_val.needs_review is False

    # Low model confidence sets needs_review=True even if facts match
    clean_cluster = _make_cluster(
        [
            (
                "Acme hiring ML Engineers",
                "https://s1.example.com/jobs",
                "Acme is hiring ML Engineer roles.",
            )
        ]
    )
    hiring_data = StartupsHiringData(
        company="Acme",
        stage=None,
        notable_roles=["ML Engineer"],
        apply_or_source_url="https://s1.example.com/jobs",
    )
    res_low_conf = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=hiring_data,
        source_urls=clean_cluster.source_urls,
        model_confidence=0.45,
        cluster=clean_cluster,
    )
    assert res_low_conf.verified is True
    assert res_low_conf.needs_review is True

    # Missing notable_roles sets needs_review=True
    missing_roles = StartupsHiringData(
        company="Acme",
        stage=None,
        notable_roles=[],
        apply_or_source_url="https://s1.example.com/jobs",
    )
    res_missing = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=missing_roles,
        source_urls=clean_cluster.source_urls,
        model_confidence=0.90,
        cluster=clean_cluster,
    )
    assert res_missing.needs_review is True


def test_investor_case_a_company_and_investor_in_headline() -> None:
    """Case A: Both company and investor appear in headline; reject swapped roles and uncorroborated headlines."""
    verifier = FactVerifier()

    corroborated = _make_cluster(
        [
            (
                "VectorScale raises $25M Series B led by Sequoia Capital",
                "https://s1.example.com/vs-a",
                "VectorScale confirmed it closed a $25M Series B funding round led by Sequoia Capital.",
            )
        ]
    )
    valid = FundraisingData(
        company="VectorScale",
        round="Series B",
        amount="$25M",
        investors=["Sequoia Capital"],
        summary="VectorScale raised $25M led by Sequoia Capital.",
    )
    ok = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=valid,
        source_urls=corroborated.source_urls,
        model_confidence=0.94,
        cluster=corroborated,
    )
    assert ok.verified is True
    assert ok.needs_review is False

    # Swapping investor into company or company into investors must fail even with high confidence
    swapped = FundraisingData(
        company="Sequoia Capital",
        round="Series B",
        amount="$25M",
        investors=["VectorScale"],
        summary="Sequoia Capital raised $25M.",
    )
    bad_swap = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=swapped,
        source_urls=corroborated.source_urls,
        model_confidence=0.98,
        cluster=corroborated,
    )
    assert bad_swap.verified is False
    assert bad_swap.needs_review is True
    assert any("investor" in reason.lower() for reason in bad_swap.unsupported_facts)

    # Headline mention alone without role grammar or body corroboration must set needs_review=True
    ambiguous_headline = _make_cluster(
        [
            (
                "Vertex Capital, CloudNova highlight $20M AI boom",
                "https://s1.example.com/ambig",
                "Enterprise IT buyers debated cloud budgets at a conference yesterday.",
            )
        ]
    )
    bad_headline = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="CloudNova",
            round=None,
            amount="$20M",
            investors=["Vertex Capital"],
            summary="CloudNova raised $20M from Vertex Capital.",
        ),
        source_urls=ambiguous_headline.source_urls,
        model_confidence=0.95,
        cluster=ambiguous_headline,
    )
    assert bad_headline.verified is False
    assert bad_headline.needs_review is True


def test_investor_case_b_investor_in_headline_company_in_body() -> None:
    """Case B: Reject extracting headline investor as company when startup is identified in body."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "A crypto wunderkind raised $35M from a16z, Thrive to solve AI's cybersecurity problem",
                "https://techcrunch.example.com/formal",
                "Formal, founded by Mokhtar Bacha, has wowed investors by clamping down on what AI agents are allowed to do at the network layer.",
            )
        ]
    )

    # Regression check for LLM failure mode: "Thrive" extracted as company
    false_thrive = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Thrive",
            round=None,
            amount="$35M",
            investors=["a16z"],
            summary="Thrive raised $35M from a16z.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert false_thrive.verified is False
    assert false_thrive.needs_review is True
    assert false_thrive.checked_claims["company"] is False
    assert any("investor/backer role" in reason.lower() for reason in false_thrive.unsupported_facts)

    # Properly attributing Formal (body) with a16z & Thrive (headline investor list) succeeds
    valid_formal = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Formal",
            round=None,
            amount="$35M",
            investors=["a16z", "Thrive"],
            summary="Formal raised $35M from a16z and Thrive.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.91,
        cluster=cluster,
    )
    assert valid_formal.verified is True
    assert valid_formal.needs_review is False


def test_investor_case_c_multiple_companies_and_investors_in_one_article() -> None:
    """Case C: Multiple companies and investors in one article cannot be cross-wired."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "AI infrastructure deal roundup",
                "https://s1.example.com/roundup",
                "AlphaAI raised $10M in Seed funding led by Benchmark to expand inference orchestration. "
                "Later that week, BetaCloud closed $40M in Series B funding led by Lightspeed Ventures.",
            )
        ]
    )

    # Mixing AlphaAI with BetaCloud's investor must fail verification
    cross_wired = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="AlphaAI",
            round="Seed",
            amount="$10M",
            investors=["Benchmark", "Lightspeed Ventures"],
            summary="AlphaAI raised $10M led by Benchmark and Lightspeed Ventures.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert cross_wired.verified is False
    assert cross_wired.needs_review is True
    assert cross_wired.checked_claims["investors"] is False
    assert any("Lightspeed Ventures" in r for r in cross_wired.unsupported_facts)

    # Correct pairing verifies cleanly
    valid_alpha = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="AlphaAI",
            round="Seed",
            amount="$10M",
            investors=["Benchmark"],
            summary="AlphaAI raised $10M in Seed funding led by Benchmark.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.92,
        cluster=cluster,
    )
    assert valid_alpha.verified is True
    assert valid_alpha.needs_review is False


def test_investor_case_d_investor_in_separate_funding_announcement() -> None:
    """Case D: Investor named in a separate announcement cannot validate an unattributed round."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "DataFlow closes $12M Series A funding round",
                "https://s1.example.com/dataflow",
                "DataFlow raised $12M in Series A funding to scale warehouse governance.\n\n"
                "Earlier this month, another biotech startup secured a $30M Series B round led by Sequoia Capital.",
            )
        ]
    )

    res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="DataFlow",
            round="Series A",
            amount="$12M",
            investors=["Sequoia Capital"],
            summary="DataFlow raised $12M led by Sequoia Capital.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.94,
        cluster=cluster,
    )
    assert res.verified is False
    assert res.needs_review is True
    assert res.checked_claims["investors"] is False


def test_investor_case_e_company_in_unrelated_context() -> None:
    """Case E: Company appearing as former employer or non-funding mention must fail."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "Ex-MuleSoft founder leads ContextPath round",
                "https://s1.example.com/contextpath",
                "ContextPath, founded by former Meta engineers, raised $6.5 million in seed funding.\n\n"
                "DIG Ventures led the financing. Ross Mason, former CEO of MuleSoft, joined ContextPath's board.",
            )
        ]
    )

    for wrong_company in ("MuleSoft", "Meta", "DIG Ventures"):
        res = verifier.verify(
            category=ExtractionCategory.FUNDRAISING,
            extracted_data=FundraisingData(
                company=wrong_company,
                round=None,
                amount="$6.5 million",
                investors=[],
                summary=f"{wrong_company} raised $6.5 million.",
            ),
            source_urls=cluster.source_urls,
            model_confidence=0.97,
            cluster=cluster,
        )
        assert res.verified is False
        assert res.needs_review is True
        assert res.checked_claims["company"] is False


def test_investor_case_f_correct_company_and_investor_same_event() -> None:
    """Case F: Same-event company and investors verify cleanly across bounded adjacent paragraphs."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "Ex-Meta Engineers Raise $6.5M For ContextPath",
                "https://s1.example.com/cp",
                "ContextPath, founded by two former Meta engineers, has raised $6.5 million in its first outside funding round. "
                "The startup builds workflow automation software.\n\n"
                "DIG Ventures led the financing. Blissgrowth and Caucasus Ventures also participated in the funding deal.",
            )
        ]
    )

    res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="ContextPath",
            round=None,
            amount="$6.5 million",
            investors=["DIG Ventures", "Blissgrowth", "Caucasus Ventures"],
            summary="ContextPath raised $6.5 million led by DIG Ventures.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert res.verified is True
    assert res.needs_review is False


def test_funding_amount_association_edge_cases() -> None:
    """Verify compound multi-company amounts, competitor clauses, valuations, historical raises, and multi-rounds."""
    verifier = FactVerifier()

    # 1. Two companies with different funding amounts in the SAME sentence
    two_co = _make_cluster(
        [
            (
                "AI funding roundups",
                "https://s1.example.com/two-co",
                "AlphaAI raised $15M in Series A funding while BetaLabs secured $40M in Series B funding.",
            )
        ]
    )
    wrong_amt = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="AlphaAI",
            round="Series A",
            amount="$40M",
            investors=[],
            summary="AlphaAI raised $40M.",
        ),
        source_urls=two_co.source_urls,
        model_confidence=0.95,
        cluster=two_co,
    )
    assert wrong_amt.verified is False
    assert wrong_amt.needs_review is True

    # 2. Competitor's funding amount in relative clause
    competitor_rel = _make_cluster(
        [
            (
                "StartupX raises $12M Seed round",
                "https://s1.example.com/comp-rel",
                "StartupX, which competes with RivalY that raised $50M last quarter, raised $12M in Seed funding led by Accel.",
            )
        ]
    )
    comp_amt = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="StartupX",
            round="Seed",
            amount="$50M",
            investors=["Accel"],
            summary="StartupX raised $50M.",
        ),
        source_urls=competitor_rel.source_urls,
        model_confidence=0.96,
        cluster=competitor_rel,
    )
    assert comp_amt.verified is False
    assert comp_amt.needs_review is True

    # 3. Valuation vs money raised ("values Mottu at $1.2 billion" vs "$125M deal")
    val_vs_raise = _make_cluster(
        [
            (
                "Uber backs Mottu in $125M deal",
                "https://s1.example.com/mottu",
                "The Uber-led deal values Brazilian motorcycle rental startup Mottu at $1.2 billion.",
            )
        ]
    )
    wrong_val = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Mottu",
            round=None,
            amount="$1.2 billion",
            investors=["Uber"],
            summary="Mottu raised $1.2 billion.",
        ),
        source_urls=val_vs_raise.source_urls,
        model_confidence=0.95,
        cluster=val_vs_raise,
    )
    assert wrong_val.verified is False
    assert wrong_val.needs_review is True
    assert wrong_val.checked_claims["amount"] is False

    right_raise = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Mottu",
            round=None,
            amount="$125M",
            investors=["Uber"],
            summary="Uber backed Mottu in a $125M deal.",
        ),
        source_urls=val_vs_raise.source_urls,
        model_confidence=0.93,
        cluster=val_vs_raise,
    )
    assert right_raise.verified is True
    assert right_raise.needs_review is False

    # 4. Historical funding vs current funding
    hist_cluster = _make_cluster(
        [
            (
                "CloudScale raises $30M Series B",
                "https://s1.example.com/hist",
                "CloudScale previously raised $5M in seed funding two years ago. "
                "Today, CloudScale raised $30M in Series B funding led by Benchmark.",
            )
        ]
    )
    hist_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="CloudScale",
            round="Series B",
            amount="$5M",
            investors=["Benchmark"],
            summary="CloudScale raised $5M Series B.",
        ),
        source_urls=hist_cluster.source_urls,
        model_confidence=0.94,
        cluster=hist_cluster,
    )
    assert hist_res.verified is False
    assert hist_res.needs_review is True

    # 5. Multiple funding rounds mentioned for same company triggers needs_review
    multi_round_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="CloudScale",
            round="Series B",
            amount="$30M",
            investors=["Benchmark"],
            summary="CloudScale raised $30M in Series B funding led by Benchmark.",
        ),
        source_urls=hist_cluster.source_urls,
        model_confidence=0.94,
        cluster=hist_cluster,
    )
    assert multi_round_res.needs_review is True
    assert any("Multiple distinct funding" in w for w in multi_round_res.verification_warnings)


def test_leadership_relationship_unrelated_person_and_roles() -> None:
    """Ensure person, previous_role, new_role, and company belong to the same announcement."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "BetaCo names Jordan Kim as Chief Revenue Officer",
                "https://s1.example.com/talent-mixed",
                "Analyst Alex Rivera praised cloud automation tools at the summit. "
                "Separately, Jordan Kim previously served as VP of Sales at OldCorp before joining BetaCo as Chief Revenue Officer. "
                "Meanwhile, Sam Lee is Director of Product at GammaAI.",
            )
        ]
    )

    # Person from unrelated commentary paired with someone else's leadership role must fail
    unrelated_person = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=TalentLeadershipMovesData(
            person="Alex Rivera",
            previous_role="VP of Sales at OldCorp",
            new_role="Chief Revenue Officer at BetaCo",
            summary="BetaCo appointed Alex Rivera as Chief Revenue Officer.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.96,
        cluster=cluster,
    )
    assert unrelated_person.verified is False
    assert unrelated_person.needs_review is True
    assert unrelated_person.checked_claims["person"] is False

    # Mixing Sam Lee's role into Jordan Kim's announcement must fail
    mixed_role = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=TalentLeadershipMovesData(
            person="Jordan Kim",
            previous_role="Director of Product at GammaAI",
            new_role="Chief Revenue Officer at BetaCo",
            summary="BetaCo appointed Jordan Kim as Chief Revenue Officer.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.95,
        cluster=cluster,
    )
    assert mixed_role.verified is False
    assert mixed_role.needs_review is True

    # Correctly linked leadership move passes
    valid_move = verifier.verify(
        category=ExtractionCategory.TALENT_LEADERSHIP_MOVES,
        extracted_data=TalentLeadershipMovesData(
            person="Jordan Kim",
            previous_role="VP of Sales at OldCorp",
            new_role="Chief Revenue Officer at BetaCo",
            summary="BetaCo named Jordan Kim as Chief Revenue Officer.",
        ),
        source_urls=cluster.source_urls,
        model_confidence=0.93,
        cluster=cluster,
    )
    assert valid_move.verified is True
    assert valid_move.needs_review is False


def test_hiring_verification_requires_active_recruitment_evidence() -> None:
    """Role mentions alone (engineering blogs, layoffs, speculation) must fail active hiring checks."""
    verifier = FactVerifier()

    # 1. Engineering blog mentioning roles without any active job openings
    blog_cluster = _make_cluster(
        [
            (
                "How Acme Backend Engineers migrated to Postgres",
                "https://s1.example.com/blog",
                "Acme's Backend Engineers and ML Engineers spent six months upgrading internal databases without downtime.",
            )
        ]
    )
    blog_res = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=StartupsHiringData(
            company="Acme",
            stage=None,
            notable_roles=["Backend Engineer", "ML Engineer"],
            apply_or_source_url=blog_cluster.source_urls[0],
        ),
        source_urls=blog_cluster.source_urls,
        model_confidence=0.95,
        cluster=blog_cluster,
    )
    assert blog_res.verified is False
    assert blog_res.needs_review is True
    assert blog_res.checked_claims["active_hiring"] is False

    # 2. Layoffs or speculative hiring must not verify as confirmed active hiring
    layoff_cluster = _make_cluster(
        [
            (
                "Acme cuts engineering workforce",
                "https://s1.example.com/layoffs",
                "Acme laid off 50 Software Engineers and enacted a hiring freeze across all teams.",
            )
        ]
    )
    layoff_res = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=StartupsHiringData(
            company="Acme",
            stage=None,
            notable_roles=["Software Engineer"],
            apply_or_source_url=layoff_cluster.source_urls[0],
        ),
        source_urls=layoff_cluster.source_urls,
        model_confidence=0.92,
        cluster=layoff_cluster,
    )
    assert layoff_res.verified is False
    assert layoff_res.needs_review is True

    speculative_cluster = _make_cluster(
        [
            (
                "StartupX hiring outlook for next year",
                "https://s1.example.com/spec",
                "StartupX might hire ML Engineers next year if enterprise renewals accelerate.",
            )
        ]
    )
    spec_res = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=StartupsHiringData(
            company="StartupX",
            stage=None,
            notable_roles=["ML Engineer"],
            apply_or_source_url=speculative_cluster.source_urls[0],
        ),
        source_urls=speculative_cluster.source_urls,
        model_confidence=0.90,
        cluster=speculative_cluster,
    )
    assert spec_res.verified is False
    assert spec_res.needs_review is True

    # 3. Confirmed active hiring passes cleanly
    active_cluster = _make_cluster(
        [
            (
                "StartupX actively hiring ML Engineers",
                "https://s1.example.com/careers-post",
                "Series A startup StartupX is actively hiring ML Engineers and Distributed Systems Engineers. Apply via https://startupx.example.com/careers.",
            )
        ]
    )
    active_res = verifier.verify(
        category=ExtractionCategory.STARTUPS_HIRING,
        extracted_data=StartupsHiringData(
            company="StartupX",
            stage="Series A",
            notable_roles=["ML Engineer", "Distributed Systems Engineer"],
            apply_or_source_url="https://startupx.example.com/careers",
        ),
        source_urls=active_cluster.source_urls,
        model_confidence=0.92,
        cluster=active_cluster,
    )
    assert active_res.verified is True
    assert active_res.needs_review is False


def test_source_url_completeness_rejects_silent_omissions() -> None:
    """Silently omitting one URL from a multi-source cluster must fail verification."""
    verifier = FactVerifier()
    cluster = _make_cluster(
        [
            (
                "VectorScale raises $20 million Series B",
                "https://source1.example.com/vs",
                "VectorScale raised $20M in Series B funding led by Sequoia Capital.",
            ),
            (
                "VectorScale closes $20M Series B",
                "https://source2.example.com/vs-dup",
                "VectorScale closed a $20 million Series B investment led by Sequoia Capital.",
            ),
        ]
    )
    data = FundraisingData(
        company="VectorScale",
        round="Series B",
        amount="$20M",
        investors=["Sequoia Capital"],
        summary="VectorScale raised $20M Series B.",
    )
    omitted_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=data,
        source_urls=["https://source1.example.com/vs"],  # Silently omitted source2
        model_confidence=0.99,
        cluster=cluster,
    )
    assert omitted_res.verified is False
    assert omitted_res.needs_review is True
    assert omitted_res.checked_claims["source_urls"] is False
    assert any("silently omitted" in r.lower() for r in omitted_res.unsupported_facts)


def test_investor_checks_from_and_nabs_from_with_body_corroboration() -> None:
    """Real headline investor prepositions ('checks from', 'nabs $X from') verify cleanly when body corroborates company."""
    verifier = FactVerifier()

    # 1. 'hits $1.5B valuation after checks from Sequoia, Index, a16z' + body Series B
    valkai_cluster = _make_cluster(
        [
            (
                "AI drug discovery startup Valkai hits $1.5B valuation after checks from Sequoia, Index, a16z",
                "https://techcrunch.example.com/valkai",
                "Valkai, a startup run by 29-year-old Vignesh Rajendran, announced a Series B round of funding on Wednesday that values the nearly two-year-old company at $1.5 billion.",
            )
        ]
    )
    valkai_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Valkai",
            round="Series B",
            amount=None,
            investors=["Sequoia", "Index", "a16z"],
            summary="Valkai announced a Series B round valuing it at $1.5 billion.",
        ),
        source_urls=valkai_cluster.source_urls,
        model_confidence=0.95,
        cluster=valkai_cluster,
    )
    assert valkai_res.verified is True
    assert valkai_res.checked_claims["company"] is True
    assert valkai_res.checked_claims["round"] is True
    assert valkai_res.checked_claims["investors"] is True
    assert valkai_res.needs_review is False

    # 2. 'Runlayer nabs $90M from Iconiq, Satya Nadella, and Mustafa Suleyman' + body total funding $132M
    runlayer_cluster = _make_cluster(
        [
            (
                "Runlayer nabs $90M from Iconiq, Satya Nadella, and Mustafa Suleyman",
                "https://techcrunch.example.com/runlayer",
                "This was a preemptive round that came together in under a week, according to Runlayer. It's the startup's third round in a year, bringing its total funding to $132 million.",
            )
        ]
    )
    runlayer_res = verifier.verify(
        category=ExtractionCategory.FUNDRAISING,
        extracted_data=FundraisingData(
            company="Runlayer",
            round=None,
            amount="$90M",
            investors=["Iconiq", "Satya Nadella", "Mustafa Suleyman"],
            summary="Runlayer raised $90M from Iconiq, Satya Nadella, and Mustafa Suleyman.",
        ),
        source_urls=runlayer_cluster.source_urls,
        model_confidence=0.94,
        cluster=runlayer_cluster,
    )
    assert runlayer_res.verified is True
    assert runlayer_res.checked_claims["investors"] is True
    assert runlayer_res.checked_claims["amount"] is True
    assert runlayer_res.needs_review is False
