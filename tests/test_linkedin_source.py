from __future__ import annotations

import unittest

from unittest.mock import MagicMock

from job_hunter.sources.linkedin import (
    LinkedInSource,
    _build_row,
    _canonical_linkedin_job_url,
    _clean_company,
    _is_card_older_than_lookback,
    _is_external_ats_url,
    _is_linkedin_closed,
    _is_reposted_text,
    _is_valid_company,
    _normalize_search_url,
    _parse_card_text,
    _parse_detail_text,
    _partition_linkedin_urls,
    _relative_age_to_iso,
)


CARD_TEXT = """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Reposted 2 days ago
"""

COMPANY_FIRST_CARD_TEXT = """DoorDash
Machine Learning Engineer, Marketplace Optimization
Sunnyvale, CA
Compartido hace 1 día
"""

VERIFIED_DUPLICATE_CARD_TEXT = """Machine Learning Applied Researcher (Empleo verificado)
Machine Learning Applied Researcher
Archetype AI
San Mateo, CA (Híbrido)
Publicado hace 9 horas
"""

MERCOR_CARD_TEXT = """Machine Learning Engineer, Marketplace
Mercor
San Francisco, CA (Presencial)
130K USD/yr - 500K USD/yr
Publicado hace 18 horas
"""

TIKTOK_CARD_TEXT = """AI/ML Software Engineer Intern (Data Platform) - 2026 Summer (BS/MS) (Empleo verificado)
AI/ML Software Engineer Intern (Data Platform) - 2026 Summer (BS/MS)

TikTok 2

San José, CA

Prestación de servicios médicos

1 contacto trabaja aquí

Visto

 ·

Adelántate a solicitar el empleo

 ·

Publicado hace 14 horas
hace 14 horas
"""

THREEM_CARD_TEXT = """Data Science Intern
3M
Remote
Posted 6 hours ago
"""

NOISY_CARD_TEXT = """Skip to main content
AI Engineer Intern
Athena
United States
Posted 3 hours ago
"""

DETAIL_TEXT = """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Reposted 2 days ago
About the job
We are looking for a machine learning intern to build production models, evaluate experiments, and work with Python and SQL.
This role supports applied ML systems and data pipelines in production.
Seniority level
Internship
"""

CHROME_HEAVY_DETAIL_TEXT = """Intern - AI/ML Data Engineering - St. Louis (Verified job)Intern - AI/ML Data Engineering - St. Louis
Core & Main
St Louis, MO
1 hour ago
Save
Apply
Show match details
Tailor my resume
Create cover letter
About the job
The AI/ML Intern will support the Data Engineering team in developing and applying machine learning and artificial intelligence solutions.
This role will assist in building data pipelines and experimenting with machine learning models.
People you can reach out to
About the company
Core & Main is a leader in advancing reliable infrastructure.
"""

LEADING_NOISE_DETAIL_TEXT = """0 notifications
Skip to main content
Jobs
Core & Main
Intern - AI/ML Data Engineering - St. Louis
St Louis, MO
1 hour ago
About the job
The AI/ML Intern will support the Data Engineering team in developing and applying machine learning solutions.
Acerca de la empresa
Core & Main is a leader in advancing reliable infrastructure.
"""

SPANISH_LEADING_NOISE_DETAIL_TEXT = """0 notificaciones
Ir a contenido principal
Ir a al margen
Ir a pie de página
Inicio
Mi red
Empleos
Mensajes
Notificaciones
Más
Para negocios
Learning
First Solar
AI Intern (Fall 2026)
Perrysburg, OH
Publicado hace 5 días
Acerca del empleo
Build data pipelines and machine learning models with Python and SQL.
The fall internship can last up to 3 months.
"""

ENGLISH_LEADING_NOISE_DETAIL_TEXT = """Skip to primary content
Skip to aside
Jobs
LinkedIn
Machine Learning Scientist Intern
Mountain View, CA
Posted 3 hours ago
About the job
We are looking for a machine learning intern to build production models.
About the company
LinkedIn
"""

CISCO_DETAIL_TEXT = """Cisco

Machine Learning Engineer

San José, CA  · hace 15 horas · Más de 100 personas han hecho clic en «Solicitar»

Promocionado por técnico de selección · Respuestas gestionadas fuera de LinkedIn

Jornada completa
Solicitar
Guardar
Personas con las que puedes hablar

Antitta y otros miembros de tu red

Mostrar todo
Acerca del empleo

We are seeking a Machine Learning Engineer to build dynamic troubleshooting agents.
"""

MERCOR_DETAIL_TEXT = """Mercor

Machine Learning Engineer, Marketplace

San Francisco, CA  · hace 17 horas · Más de 100 personas han hecho clic en «Solicitar»

Promocionado por técnico de selección · Respuestas gestionadas fuera de LinkedIn

130K USD/yr - 500K USD/yr
Presencial
Jornada completa
Solicitar
Guardar
Personas con las que puedes hablar

Antiguos alumnos de University of Southern California y otras personas de tu red

Mostrar todo
Acerca del empleo

As a Machine Learning Engineer on the Marketplace team, you will build the models and decision systems that power Mercor's hiring engine.
"""

NOISY_HEADER_DETAIL_TEXT = """Save
Use AI to assess how you fit
San Francisco, CA
Posted 3 hours ago
About the job
We are looking for a machine learning intern to build production models.
"""

CLOSED_DETAIL_TEXT = """Innovaccer

Data Ops-Intern

United States · Posted 8 hours ago
No longer accepting applications

About the job
We are looking for a Data Ops - Intern to help customers explore healthcare data.
"""

POLLUTED_COMPANY_DETAIL_TEXT = """Machine Learning Scientist Intern
Skip to main content LinkedIn
Mountain View, CA
Posted 3 hours ago
About the job
We are looking for a machine learning intern to build production models.
"""


class LinkedInSourceTests(unittest.TestCase):
    def test_partition_linkedin_urls_separates_search_and_job_urls(self) -> None:
        search_urls, job_urls = _partition_linkedin_urls(
            [
                "https://www.linkedin.com/jobs/search/?keywords=data",
                "https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
            ]
        )
        self.assertEqual(search_urls, ["https://www.linkedin.com/jobs/search/?keywords=data"])
        self.assertEqual(job_urls, ["https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc"])

    def test_normalize_search_url_forces_newest_sort(self) -> None:
        normalized = _normalize_search_url("https://www.linkedin.com/jobs/search/?keywords=data&sortBy=R")
        self.assertIn("sortBy=DD", normalized)
        self.assertNotIn("sortBy=R", normalized)

    def test_canonical_linkedin_job_url_strips_tracking_query(self) -> None:
        canonical = _canonical_linkedin_job_url("https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc")
        self.assertEqual(canonical, "https://www.linkedin.com/jobs/view/1234567890")
        canonical_from_search = _canonical_linkedin_job_url(
            "https://www.linkedin.com/jobs/search-results/?currentJobId=1234567890&keywords=data"
        )
        self.assertEqual(canonical_from_search, "https://www.linkedin.com/jobs/view/1234567890")

    def test_parse_card_text_prefers_live_locator_job_url_when_supplied(self) -> None:
        parsed = _parse_card_text(
            CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/9999999999/?trackingId=stale",
        )
        self.assertEqual(parsed["url"], "https://www.linkedin.com/jobs/view/9999999999")

    def test_parse_card_text(self) -> None:
        parsed = _parse_card_text(
            CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        self.assertEqual(parsed["title"], "Machine Learning Scientist Intern")
        self.assertEqual(parsed["company"], "LinkedIn")
        self.assertEqual(parsed["location"], "Mountain View, CA")
        self.assertTrue(parsed["posted_at"])
        self.assertTrue(parsed["is_reposted"])
        self.assertEqual(parsed["url"], "https://www.linkedin.com/jobs/view/1234567890")

    def test_parse_card_text_company_first_layout(self) -> None:
        parsed = _parse_card_text(
            COMPANY_FIRST_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4356782624",
        )
        self.assertEqual(parsed["company"], "DoorDash")
        self.assertEqual(parsed["title"], "Machine Learning Engineer, Marketplace Optimization")
        self.assertEqual(parsed["location"], "Sunnyvale, CA")
        self.assertTrue(parsed["posted_at"])

    def test_parse_card_text_strips_verified_duplicate_title(self) -> None:
        parsed = _parse_card_text(
            VERIFIED_DUPLICATE_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4406254905",
        )
        self.assertEqual(parsed["title"], "Machine Learning Applied Researcher")
        self.assertEqual(parsed["company"], "Archetype AI")
        self.assertEqual(parsed["location"], "San Mateo, CA (Híbrido)")

    def test_parse_card_text_keeps_role_like_title_with_comma(self) -> None:
        parsed = _parse_card_text(
            MERCOR_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4435372215",
        )
        self.assertEqual(parsed["title"], "Machine Learning Engineer, Marketplace")
        self.assertEqual(parsed["company"], "Mercor")
        self.assertEqual(parsed["location"], "San Francisco, CA (Presencial)")

    def test_parse_card_text_ignores_leading_navigation_noise(self) -> None:
        parsed = _parse_card_text(
            NOISY_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4435408803",
        )
        self.assertEqual(parsed["title"], "AI Engineer Intern")
        self.assertEqual(parsed["company"], "Athena")
        self.assertEqual(parsed["location"], "United States")

    def test_build_row_strips_spurious_trailing_company_count(self) -> None:
        card = _parse_card_text(
            TIKTOK_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4405987988",
        )
        row = _build_row(
            card=card,
            detail_text="",
            search_url="https://www.linkedin.com/jobs/search/?keywords=data+engineer+intern",
            detail_fetch_attempted=False,
        )
        assert row is not None
        self.assertEqual(row["company"], "TikTok")

    def test_build_row_keeps_legitimate_numeric_company_name(self) -> None:
        card = _parse_card_text(
            THREEM_CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/4400000000",
        )
        row = _build_row(
            card=card,
            detail_text="",
            search_url="https://www.linkedin.com/jobs/search/?keywords=data+science+intern",
            detail_fetch_attempted=False,
        )
        assert row is not None
        self.assertEqual(row["company"], "3M")

    def test_parse_detail_text(self) -> None:
        parsed = _parse_detail_text(DETAIL_TEXT)
        self.assertEqual(parsed["title"], "Machine Learning Scientist Intern")
        self.assertEqual(parsed["company"], "LinkedIn")
        self.assertEqual(parsed["location"], "Mountain View, CA")
        self.assertTrue(parsed["is_reposted"])
        self.assertIn("production models", parsed["description"])

    def test_parse_detail_text_strips_linkedin_page_chrome(self) -> None:
        parsed = _parse_detail_text(CHROME_HEAVY_DETAIL_TEXT)
        self.assertEqual(parsed["title"], "Intern - AI/ML Data Engineering - St. Louis (Verified job)Intern - AI/ML Data Engineering - St. Louis")
        self.assertEqual(parsed["company"], "Core & Main")
        self.assertEqual(parsed["location"], "St Louis, MO")
        self.assertIn("support the Data Engineering team", parsed["description"])
        self.assertNotIn("People you can reach out to", parsed["description"])

    def test_parse_detail_text_strips_leading_navigation_noise(self) -> None:
        parsed = _parse_detail_text(LEADING_NOISE_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "Core & Main")
        self.assertEqual(parsed["title"], "Intern - AI/ML Data Engineering - St. Louis")
        self.assertEqual(parsed["location"], "St Louis, MO")
        self.assertIn("machine learning solutions", parsed["description"])
        self.assertNotIn("0 notifications", parsed["description"])

    def test_parse_detail_text_strips_spanish_navigation_noise(self) -> None:
        parsed = _parse_detail_text(SPANISH_LEADING_NOISE_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "First Solar")
        self.assertEqual(parsed["title"], "AI Intern (Fall 2026)")
        self.assertEqual(parsed["location"], "Perrysburg, OH")
        self.assertEqual(parsed["posted_line"], "Publicado hace 5 días")
        self.assertIn("data pipelines", parsed["description"])
        self.assertNotIn("0 notificaciones", parsed["description"])

    def test_parse_detail_text_strips_english_skip_navigation_noise(self) -> None:
        parsed = _parse_detail_text(ENGLISH_LEADING_NOISE_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "LinkedIn")
        self.assertEqual(parsed["title"], "Machine Learning Scientist Intern")
        self.assertEqual(parsed["location"], "Mountain View, CA")
        self.assertIn("production models", parsed["description"])
        self.assertNotIn("Skip to primary content", parsed["description"])

    def test_parse_detail_text_company_then_role_cisco_shape(self) -> None:
        parsed = _parse_detail_text(CISCO_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "Cisco")
        self.assertEqual(parsed["title"], "Machine Learning Engineer")
        self.assertEqual(parsed["location"], "San José, CA")

    def test_parse_detail_text_company_then_role_with_salary_line(self) -> None:
        parsed = _parse_detail_text(MERCOR_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "Mercor")
        self.assertEqual(parsed["title"], "Machine Learning Engineer, Marketplace")
        self.assertEqual(parsed["location"], "San Francisco, CA")

    def test_parse_detail_text_detects_closed_job(self) -> None:
        parsed = _parse_detail_text(CLOSED_DETAIL_TEXT)
        self.assertEqual(parsed["company"], "Innovaccer")
        self.assertEqual(parsed["title"], "Data Ops-Intern")
        self.assertEqual(parsed["location"], "United States")
        self.assertFalse(parsed["accepting_applications"])

    def test_build_row_prefers_detail_fields(self) -> None:
        card = _parse_card_text(
            """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Posted 2 days ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text="""Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Posted 2 days ago
About the job
We are looking for a machine learning intern to build production models, evaluate experiments, and work with Python and SQL.
This role supports applied ML systems and data pipelines in production.
Seniority level
Internship
""",
            search_url="https://www.linkedin.com/jobs/search/?keywords=machine+learning",
            detail_fetch_attempted=True,
        )
        assert row is not None
        self.assertEqual(row["source"], "linkedin")
        self.assertEqual(row["title"], "Machine Learning Scientist Intern")
        self.assertEqual(row["company"], "LinkedIn")
        self.assertEqual(row["url"], "https://www.linkedin.com/jobs/view/1234567890")
        self.assertEqual(row["source_metadata"]["detail_quality_status"], "detail_partial")

    def test_build_row_falls_back_to_card_fields_when_detail_header_is_noise(self) -> None:
        card = _parse_card_text(
            """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Posted 3 hours ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text=NOISY_HEADER_DETAIL_TEXT,
            search_url="https://www.linkedin.com/jobs/search/?keywords=machine+learning",
            detail_fetch_attempted=True,
        )
        assert row is not None
        self.assertEqual(row["title"], "Machine Learning Scientist Intern")
        self.assertEqual(row["company"], "LinkedIn")

    def test_build_row_marks_closed_linkedin_job(self) -> None:
        card = _parse_card_text(
            """Data Ops-Intern
Innovaccer
United States
Posted 8 hours ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text=CLOSED_DETAIL_TEXT,
            search_url="https://www.linkedin.com/jobs/search/?keywords=data",
            detail_fetch_attempted=True,
        )
        assert row is not None
        self.assertFalse(bool(row["source_metadata"]["accepting_applications"]))

    def test_build_row_drops_polluted_company_and_falls_back_to_card_company(self) -> None:
        card = _parse_card_text(
            """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Posted 3 hours ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text=POLLUTED_COMPANY_DETAIL_TEXT,
            search_url="https://www.linkedin.com/jobs/search/?keywords=machine+learning",
            detail_fetch_attempted=True,
        )
        assert row is not None
        self.assertEqual(row["company"], "LinkedIn")

    def test_build_row_persists_external_apply_url(self) -> None:
        card = _parse_card_text(
            """Software Engineer Intern
Example
Austin, TX
Posted 8 hours ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text="""Software Engineer Intern
Example
Austin, TX
Posted 8 hours ago
About the job
Build backend systems and APIs with Python.
""",
            search_url="https://www.linkedin.com/jobs/search/?keywords=software+engineer+intern",
            detail_fetch_attempted=True,
            external_apply_url="https://careers.example.com/jobs/123",
        )
        assert row is not None
        self.assertEqual(
            row["source_metadata"]["external_apply_url"],
            "https://careers.example.com/jobs/123",
        )

    def test_build_row_skips_reposted_card(self) -> None:
        card = _parse_card_text(
            CARD_TEXT,
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text="",
            search_url="https://www.linkedin.com/jobs/search/?keywords=machine+learning",
            detail_fetch_attempted=False,
        )
        self.assertIsNone(row)

    def test_build_row_skips_reposted_card_without_parsable_age_line(self) -> None:
        card = _parse_card_text(
            """Deep Learning Engineer Intern
Bot Auto
Houston, TX
Reposted recently
Internship""",
            fallback_url="https://www.linkedin.com/jobs/view/4436438186",
        )
        self.assertEqual(card["age_line"], "")
        self.assertTrue(card["is_reposted"])
        row = _build_row(
            card=card,
            detail_text="About the job\nDeep learning internship.",
            search_url="https://www.linkedin.com/jobs/search-results/?keywords=ml+intern",
            detail_fetch_attempted=True,
        )
        self.assertIsNone(row)

    def test_closed_posting_patterns_cover_linkedin_unavailable_banner(self) -> None:
        self.assertTrue(_is_linkedin_closed(["This job is no longer available."]))

    def test_build_row_skips_reposted_detail(self) -> None:
        card = _parse_card_text(
            """Machine Learning Scientist Intern
LinkedIn
Mountain View, CA
Posted 3 hours ago
""",
            fallback_url="https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc",
        )
        row = _build_row(
            card=card,
            detail_text=DETAIL_TEXT,
            search_url="https://www.linkedin.com/jobs/search/?keywords=machine+learning",
            detail_fetch_attempted=True,
        )
        self.assertIsNone(row)

    def test_build_row_skips_spanish_reposted_card(self) -> None:
        card = _parse_card_text(
            """Data Engineer Intern (E-commerce) - 2026 Summer (BS/MS)
TikTok
San José, CA
Compartido hace 12 horas
""",
            fallback_url="https://www.linkedin.com/jobs/view/4281120423",
        )
        row = _build_row(
            card=card,
            detail_text="",
            search_url="https://www.linkedin.com/jobs/search/?keywords=data+platform+intern",
            detail_fetch_attempted=False,
        )
        self.assertIsNone(row)

    def test_parse_detail_text_finds_reposted_line_beyond_initial_header_slot(self) -> None:
        parsed = _parse_detail_text(
            """Hendrickson
Machine Learning Co-Op (Fall 2026)
Canton, Ohio, United States
Benefits found in job post
401(k)
Vision insurance
Reposted 12 hours ago
About the job
Build machine learning and analytics solutions with Python and SQL.
"""
        )
        self.assertTrue(parsed["posted_at"])
        self.assertTrue(parsed["is_reposted"])

    def test_relative_age_to_iso(self) -> None:
        self.assertIsNotNone(_relative_age_to_iso("Reposted 2 days ago"))
        self.assertIsNotNone(_relative_age_to_iso("Posted 3 hours ago"))
        self.assertIsNotNone(_relative_age_to_iso("Publicado hace 3 horas"))
        self.assertIsNotNone(_relative_age_to_iso("hace 2 días"))
        self.assertIsNone(_relative_age_to_iso("No age here"))

    def test_card_within_lookback(self) -> None:
        card = {"posted_at": _relative_age_to_iso("2 days ago") or ""}
        self.assertFalse(_is_card_older_than_lookback(card, 7))

    def test_parse_detail_text_with_spanish_headers(self) -> None:
        parsed = _parse_detail_text(
            """Software Engineer Intern
SK hynix memory solutions America Inc.
San José, CA
12 antiguos alumnos trabajan aquí
Publicado hace 7 horas
Descripción del empleo
Develop storage testing tools using C++, Python and JavaScript.
Automate build and deployment pipelines.
Seniority level
Internship
"""
        )
        self.assertEqual(parsed["title"], "Software Engineer Intern")
        self.assertEqual(parsed["company"], "SK hynix memory solutions America Inc.")
        self.assertIn("Develop storage testing tools using C++, Python and JavaScript.", parsed["description"])
        self.assertNotIn("12 antiguos alumnos trabajan aquí", parsed["description"])

    def test_extract_description_skips_chrome_header_lines_when_no_marker(self) -> None:
        parsed = _parse_detail_text(
            """Software Engineer Intern
SK hynix memory solutions America Inc.
San José, CA
12 antiguos alumnos trabajan aquí
Adelántate a solicitar el empleo
Publicado hace 7 horas
We are looking for a software engineer intern to build storage validation tools and APIs with Python and C++.
"""
        )
        self.assertIn("We are looking for a software engineer intern", parsed["description"])
        self.assertNotIn("12 antiguos alumnos", parsed["description"])
        self.assertNotIn("Adelántate a solicitar", parsed["description"])

    def test_is_external_ats_url_detects_known_ats_domains(self) -> None:
        self.assertTrue(_is_external_ats_url("https://qdusa.wd108.myworkdayjobs.com/quantumdesigncareers/job/foo"))
        self.assertTrue(_is_external_ats_url("https://copart.wd12.myworkdayjobs.com/copart/job/bar"))
        self.assertTrue(_is_external_ats_url("https://job-boards.greenhouse.io/acme/jobs/12345"))
        self.assertTrue(_is_external_ats_url("https://jobs.ashbyhq.com/company/abc"))
        self.assertTrue(_is_external_ats_url("https://jobs.lever.co/company/abc123"))

    def test_is_external_ats_url_rejects_linkedin_and_empty(self) -> None:
        self.assertFalse(_is_external_ats_url("https://www.linkedin.com/jobs/view/12345"))
        self.assertFalse(_is_external_ats_url(""))
        self.assertFalse(_is_external_ats_url("https://careers.somecompany.com/jobs/123"))

    def test_build_row_marks_detail_partial_when_description_short(self) -> None:
        card = {
            "title": "Software Engineering Intern",
            "company": "Quantum Design",
            "location": "San Diego, CA",
            "posted_at": "",
            "url": "https://www.linkedin.com/jobs/view/4438833520",
            "card_text": "Software Engineering Intern Quantum Design San Diego, CA Publicado hace 22 horas",
        }
        detail_text = "Software Engineering Intern Quantum Design San Diego, CA Adelántate a solicitar el empleo"
        row = _build_row(
            card=card,
            detail_text=detail_text,
            search_url="https://www.linkedin.com/jobs/search/?keywords=software",
            detail_fetch_attempted=True,
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["source_metadata"]["detail_quality_status"], "detail_partial")

    def test_build_row_marks_detail_complete_when_description_long(self) -> None:
        card = {
            "title": "Software Engineering Intern",
            "company": "Acme Corp",
            "location": "Dallas, TX",
            "posted_at": "",
            "url": "https://www.linkedin.com/jobs/view/9999999999",
            "card_text": "",
        }
        long_description = "We are looking for a Software Engineering Intern. " * 10
        detail_text = f"Software Engineering Intern\nAcme Corp\nDallas, TX\nPosted 1 hour ago\nAbout the job\n{long_description}"
        row = _build_row(
            card=card,
            detail_text=detail_text,
            search_url="https://www.linkedin.com/jobs/search/?keywords=software",
            detail_fetch_attempted=True,
        )
        self.assertIsNotNone(row)
        self.assertEqual(row["source_metadata"]["detail_quality_status"], "detail_complete")

    def test_is_reposted_text_variations(self) -> None:
        self.assertTrue(_is_reposted_text("Tennessee, United States · Reposted 13 hours ago · Over 100 people clicked apply"))
        self.assertTrue(_is_reposted_text("Re-posted 2 days ago"))
        self.assertTrue(_is_reposted_text("Compartido hace 1 día"))
        self.assertTrue(_is_reposted_text("se volvió a publicar hace 3 días"))
        self.assertTrue(_is_reposted_text("vuelto a publicar"))
        self.assertFalse(_is_reposted_text("Posted 2 days ago"))
        self.assertFalse(_is_reposted_text("Publicado hace 3 horas"))

    def test_fetch_detail_text_redirect_treated_as_closed(self) -> None:
        source = LinkedInSource(
            search_urls=["https://www.linkedin.com/jobs/search"],
            profile_dir="/tmp/fake_profile",
            headless=True,
            max_results=10,
            page_timeout_seconds=5,
            max_posting_age_days=3,
        )
        mock_context = MagicMock()
        mock_page = MagicMock()
        mock_context.new_page.return_value = mock_page
        mock_page.url = "https://www.linkedin.com/jobs/search-results/?keywords=Applied%20AI&origin=JOB_DETAILS_SIMILAR_JOBS_SEE_MORE"

        detail_text, external_apply_url, is_closed, is_reposted = source._fetch_detail_text_from_job_url(
            mock_context,
            "https://www.linkedin.com/jobs/view/4463900869",
        )
        self.assertEqual(detail_text, "")
        self.assertEqual(external_apply_url, "")
        self.assertTrue(is_closed)
        self.assertFalse(is_reposted)


    def test_expand_more_script_safety_and_patterns(self) -> None:
        from job_hunter.sources.linkedin import EXPAND_MORE_SCRIPT
        self.assertNotIn("'a',", EXPAND_MORE_SCRIPT)
        self.assertNotIn('"a",', EXPAND_MORE_SCRIPT)
        self.assertIn("node.closest('a[href]')", EXPAND_MORE_SCRIPT)
        self.assertIn("forbiddenPatterns", EXPAND_MORE_SCRIPT)
        self.assertIn("'like this'", EXPAND_MORE_SCRIPT)

    def test_fetch_detail_text_redirect_after_expand_returns_empty(self) -> None:
        source = LinkedInSource(
            search_urls=["https://www.linkedin.com/jobs/search"],
            profile_dir="/tmp/fake_profile",
            headless=True,
            max_results=10,
            page_timeout_seconds=5,
            max_posting_age_days=3,
        )
        mock_context = MagicMock()
        mock_page = MagicMock()
        mock_context.new_page.return_value = mock_page
        # Initial url is valid /jobs/view/
        mock_page.url = "https://www.linkedin.com/jobs/view/4470319974"
        # Simulate evaluate navigating to search results
        def fake_evaluate(script, *args):
            if "EXPAND_MORE_SCRIPT" in str(script) or "forbiddenPatterns" in str(script):
                mock_page.url = "https://www.linkedin.com/jobs/search-results/?keywords=Applied%20AI"
                return 1
            return 0
        mock_page.evaluate.side_effect = fake_evaluate

        detail_text, external_apply_url, is_closed, is_reposted = source._fetch_detail_text_from_job_url(
            mock_context,
            "https://www.linkedin.com/jobs/view/4470319974",
        )
        self.assertEqual(detail_text, "")
        self.assertFalse(is_closed)

    def test_parse_card_text_standard_layout_with_city_in_company_name(self) -> None:
        card_text = """Software Development Engineer Intern
Boston Scientific
Waltham, MA (Hybrid)
1 company alumni works here
Be an early applicant · Posted 11 hours ago 11 hours ago"""
        parsed = _parse_card_text(
            card_text,
            fallback_url="https://www.linkedin.com/jobs/view/4471636508",
        )
        self.assertEqual(parsed["title"], "Software Development Engineer Intern")
        self.assertEqual(parsed["company"], "Boston Scientific")
        self.assertEqual(parsed["location"], "Waltham, MA (Hybrid)")
        self.assertTrue(parsed["posted_at"])
        self.assertFalse(parsed["is_reposted"])

    def test_clean_company_filters_alumni_and_works_here(self) -> None:
        from job_hunter.sources.linkedin import _clean_company, _is_valid_company
        self.assertEqual(_clean_company("1 company alumni works here"), "")
        self.assertEqual(_clean_company("1,045 school alumni work here"), "")
        self.assertEqual(_clean_company("Be an early applicant"), "")
        self.assertEqual(_clean_company("Easy"), "")
        self.assertEqual(_clean_company("Company"), "")
        self.assertEqual(_clean_company("Remote"), "")
        self.assertFalse(_is_valid_company("Easy"))
        self.assertFalse(_is_valid_company("Company"))
        self.assertFalse(_is_valid_company("Remote"))
        self.assertEqual(_clean_company("Boston Scientific"), "Boston Scientific")
        self.assertEqual(_clean_company("Google"), "Google")

    def test_build_row_preserves_card_company_when_detail_has_noise(self) -> None:
        card = {
            "title": "Data Engineering Intern",
            "company": "POET",
            "location": "Sioux Falls, SD",
            "url": "https://www.linkedin.com/jobs/view/4472794076",
        }
        # Simulate detail_text starting with filter bar noise
        noisy_detail = """Company
Easy
Remote
Past 24 hours
About the job
Join POET as a data engineering intern working on data pipelines with Python and SQL.
"""
        row = _build_row(
            card=card,
            detail_text=noisy_detail,
            search_url="https://www.linkedin.com/jobs/search-results/?keywords=data+engineer+intern",
            detail_fetch_attempted=True,
            external_apply_url="",
        )
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["company"], "POET")
        self.assertEqual(row["title"], "Data Engineering Intern")

    def test_connection_badge_not_valid_company(self) -> None:
        self.assertFalse(_is_valid_company("• 3rd+"))
        self.assertFalse(_is_valid_company("• 2nd"))
        self.assertFalse(_is_valid_company("1st"))
        self.assertFalse(_is_valid_company("3rd+"))
        self.assertEqual(_clean_company("• 3rd+"), "")
        self.assertEqual(_clean_company("• 2nd"), "")
        self.assertEqual(_clean_company("Datadog • 2nd"), "Datadog")

    def test_build_row_ignores_connection_badge_company_in_detail(self) -> None:
        card = {
            "title": "Software Engineer",
            "company": "Datadog",
            "location": "New York, NY",
            "url": "https://www.linkedin.com/jobs/view/123456",
        }
        detail = """Software Engineer
• 2nd
New York, NY
About the job
Datadog is looking for a Software Engineer.
"""
        row = _build_row(
            card=card,
            detail_text=detail,
            search_url="https://www.linkedin.com/jobs/search-results/?keywords=software+engineer",
            detail_fetch_attempted=True,
            external_apply_url="",
        )
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["company"], "Datadog")

    def test_fetch_search_page_skips_reposted_in_pane(self) -> None:
        source = LinkedInSource(
            search_urls=["https://www.linkedin.com/jobs/search"],
            profile_dir="/tmp/fake_profile",
            headless=True,
            max_results=5,
            page_timeout_seconds=5,
            max_posting_age_days=2,
            fetch_details=True,
        )
        mock_page = MagicMock()
        mock_page.url = "https://www.linkedin.com/jobs/search-results/?keywords=data+engineer"
        source._goto_linkedin_page = MagicMock()
        source._load_search_candidates = MagicMock(return_value=[
            {
                "card_text": "Data Engineer Intern\nActivision\nSanta Monica, CA\nPosted 20 hours ago\n",
                "card_url": "https://www.linkedin.com/jobs/view/4463959066",
                "raw_index": 0,
            }
        ])
        source.max_results = 5
        source.max_posting_age_days = 2
        source.fetch_details = True

        locator_mock = MagicMock()
        mock_page.locator.return_value.nth.return_value = locator_mock
        source._extract_card_job_url = MagicMock(return_value="https://www.linkedin.com/jobs/view/4463959066")

        def eval_side_effect(script):
            if "repostRegex" in script and "minLeft" in script:
                return {"is_reposted": True, "is_closed": False}
            if "job-details" in script:
                return "Job Description: Activision is looking for talented interns for summer 2027. All interns will receive meaningful work and mentoring. " * 3
            return 0
        mock_page.evaluate.side_effect = eval_side_effect

        rows = source._fetch_search_page(mock_page, "https://www.linkedin.com/jobs/search-results/?keywords=data+engineer")
        self.assertEqual(len(rows), 0)


if __name__ == "__main__":
    unittest.main()

