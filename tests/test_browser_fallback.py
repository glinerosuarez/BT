from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from job_hunter import apply_jobs
from job_hunter.apply.browser_fallback import (
    export_browser_fallback_queue,
    reconcile_browser_fallback_result,
)
from job_hunter.apply.profile_loader import load_application_inputs
from job_hunter.apply.resolver import AnswerResolver
from job_hunter.apply.service import ApplicationService, UnsupportedApplyTargetError
from job_hunter.models import JobRecord
from job_hunter.storage import JobStore


class _FakeAdapter:
    def __init__(self, hosts: tuple[str, ...]) -> None:
        self._hosts = hosts

    def matches(self, url: str) -> bool:
        lower = url.lower()
        return any(host in lower for host in self._hosts)

    def is_greenhouse_target(self, url: str, page=None) -> bool:
        return self.matches(url)

    def is_ashby_target(self, url: str, page=None) -> bool:
        return self.matches(url)

    def extract_underlying_apply_url(self, page) -> str:
        return ""

    def is_workday_target(self, url: str, page=None) -> bool:
        return self.matches(url)

    def is_phenom_target(self, url: str, page=None) -> bool:
        return False

    def is_icims_target(self, url: str, page=None) -> bool:
        return False

    def is_handshake_target(self, url: str, page=None) -> bool:
        return False

    def is_handshake_fellow_target(self, url: str, page=None) -> bool:
        return False

    def is_oracle_hcm_target(self, url: str, page=None) -> bool:
        return False

    def is_successfactors_target(self, url: str, page=None) -> bool:
        return False

    def is_eightfold_target(self, url: str, page=None) -> bool:
        return False


class _FakeLocator:
    def count(self) -> int:
        return 0

    @property
    def first(self):
        return self


class _FakeBuiltInPage:
    def __init__(
        self,
        *,
        url: str,
        html: str = "",
        redirect_map: dict[str, str] | None = None,
        extracted_apply_url: str = "",
    ) -> None:
        self.url = url
        self._html = html
        self._redirect_map = dict(redirect_map or {})
        self._extracted_apply_url = extracted_apply_url
        self.visited: list[str] = []

    def goto(self, url: str, *, wait_until: str = "domcontentloaded") -> None:
        self.visited.append(url)
        self.url = self._redirect_map.get(url, url)

    def content(self) -> str:
        return self._html

    def locator(self, selector: str) -> _FakeLocator:
        return _FakeLocator()

    def extract_builtin_apply_url(self) -> str:
        return self._extracted_apply_url


class BrowserFallbackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.db_path = self.root / "job_hunter.db"
        self.store = JobStore(str(self.db_path))

    def tearDown(self) -> None:
        self.store.close()
        self.tmpdir.cleanup()

    def _make_resolver_service(self) -> ApplicationService:
        service = object.__new__(ApplicationService)
        service.store = self.store
        service.greenhouse_adapter = _FakeAdapter(("greenhouse.io", "grnh.se"))
        service.ashby_adapter = _FakeAdapter(("ashbyhq.com",))
        service.workday_adapter = _FakeAdapter(("myworkdayjobs.com",))
        service.phenom_adapter = _FakeAdapter(())
        service.icims_adapter = _FakeAdapter(())
        service.handshake_adapter = _FakeAdapter(())
        service.handshake_fellow_adapter = _FakeAdapter(())
        service.oracle_hcm_adapter = _FakeAdapter(())
        service.successfactors_adapter = _FakeAdapter(())
        service.eightfold_adapter = _FakeAdapter(())
        return service

    def _insert_job(
        self,
        *,
        company: str,
        title: str,
        location: str = "New York, NY",
        source: str = "builtin",
        url: str = "https://builtin.com/job/test/1",
        run_id: int = 204,
        dedupe_suffix: str = "1",
    ) -> int:
        record = JobRecord(
            source=source,
            external_id=dedupe_suffix,
            url=url,
            title=title,
            company=company,
            location=location,
            is_internship=True,
            posted_at=datetime.now(timezone.utc).isoformat(),
            description="Software engineering internship.",
        )
        dedupe_key = f"{source}:{dedupe_suffix}"
        self.store.insert_job(record, dedupe_key=dedupe_key, run_id=run_id)
        row = self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = ?", (dedupe_key,)).fetchone()
        return int(row["id"])

    def _create_tailoring_files(self, *, job_id: int, profile_name: str = "data_eng_fulltime", with_resume: bool = True) -> tuple[int, Path]:
        tdir = self.root / "tailoring" / f"job_{job_id}"
        tdir.mkdir(parents=True, exist_ok=True)
        if with_resume:
            (tdir / "resume.pdf").write_bytes(b"%PDF-1.4 resume")
        (tdir / "cover_letter.pdf").write_bytes(b"%PDF-1.4 cover")
        artifact_id, _ = self.store.upsert_tailoring_artifact(
            job_id=job_id,
            profile_name=profile_name,
            provider_name="anthropic",
            model_name="fake-claude",
            prompt_version="tailoring_v1",
            resume_source_hash="rhash",
            cover_letter_source_hash="chash",
            preferences_source_hash="phash",
            job_context_hash=f"jhash-{job_id}",
            resume_markdown="# Resume",
            cover_letter_markdown="# Cover Letter",
            highlight_requirements=["Python"],
            evidence_map=[],
            output_dir=str(tdir),
        )
        return artifact_id, tdir

    def _create_app_run(
        self,
        *,
        job_id: int,
        artifact_id: int | None,
        status: str = "blocked",
        blocked_reason: str | None = "unsupported_portal",
        target_url: str = "https://builtin.com/job/test/1",
        current_url: str = "",
        adapter_name: str = "unsupported",
        source: str = "builtin",
        profile_name: str = "data_eng_fulltime",
    ) -> tuple[int, Path]:
        app_dir = self.root / "applications" / f"job_{job_id}"
        app_dir.mkdir(parents=True, exist_ok=True)
        if blocked_reason:
            (app_dir / "blocker.json").write_text(json.dumps({"reason": blocked_reason}), encoding="utf-8")
        run_id = self.store.create_application_run(
            job_id=job_id,
            profile_name=profile_name,
            tailoring_artifact_id=artifact_id,
            adapter_name=adapter_name,
            source=source,
            target_url=target_url,
            current_url=current_url or target_url,
            status=status,
            blocked_reason=blocked_reason,
            blocked_payload={"reason": blocked_reason} if blocked_reason else None,
            confirmation_payload={"submitted": True} if status == "submitted" else None,
            output_dir=str(app_dir),
            submitted_at=datetime.now(timezone.utc).isoformat() if status == "submitted" else None,
        )
        return run_id, app_dir

    def test_builtin_anchor_redirect_resolves_to_workday(self) -> None:
        service = self._make_resolver_service()
        workday_url = "https://comcast.wd5.myworkdayjobs.com/Comcast_Careers/job/Philadelphia/Data-Intern_R1"
        redirect_url = "https://builtin.com/job/data-intern/123?handler=ApplyRedirect"
        page = _FakeBuiltInPage(
            url="https://builtin.com/job/data-intern/123",
            html=f'<div><a href="/job/data-intern/123?handler=ApplyRedirect" aria-label="Apply to job">Apply</a></div>',
            redirect_map={redirect_url: workday_url},
        )
        adapter_name, _, resolved_url = service._resolve_adapter(
            {"id": 1, "source": "builtin"},
            page,
            "https://builtin.com/job/data-intern/123",
        )
        self.assertEqual(adapter_name, "workday")
        self.assertEqual(resolved_url, workday_url)
        self.assertEqual(page.visited, [redirect_url])

    def test_builtin_postinit_apply_url_resolves_to_greenhouse(self) -> None:
        service = self._make_resolver_service()
        gh_url = "https://job-boards.greenhouse.io/example/jobs/999"
        redirect_url = "https://builtin.com/job/ml-intern/456?handler=ApplyRedirect"
        page = _FakeBuiltInPage(
            url="https://builtin.com/job/ml-intern/456",
            html='<script>PostInit({"job":{"isEasyApply":false,"applyUrl":"/job/ml-intern/456?handler=ApplyRedirect"}})</script>',
            redirect_map={redirect_url: gh_url},
        )
        adapter_name, _, resolved_url = service._resolve_adapter(
            {"id": 2, "source": "builtin"},
            page,
            "https://builtin.com/job/ml-intern/456",
        )
        self.assertEqual(adapter_name, "greenhouse")
        self.assertEqual(resolved_url, gh_url)

    def test_builtin_removed_job_raises_job_closed(self) -> None:
        service = self._make_resolver_service()
        page = _FakeBuiltInPage(
            url="https://builtin.com/job/removed/789",
            html="<div><h1>Sorry, this job was removed</h1></div>",
        )
        with self.assertRaises(UnsupportedApplyTargetError) as ctx:
            service._resolve_adapter({"id": 3, "source": "builtin"}, page, page.url)
        self.assertEqual(ctx.exception.blocker_reason, "job_closed")

    def test_builtin_easy_apply_login_wall_raises_login_wall(self) -> None:
        service = self._make_resolver_service()
        page = _FakeBuiltInPage(
            url="https://builtin.com/job/easy/101",
            html='<div class="force-login-before-apply"><a href="/auth/login?destination=/job/easy/101">Log In to Easy Apply</a></div>',
        )
        with self.assertRaises(UnsupportedApplyTargetError) as ctx:
            service._resolve_adapter({"id": 4, "source": "builtin"}, page, page.url)
        self.assertEqual(ctx.exception.blocker_reason, "login_wall")

    def test_builtin_unsupported_external_portal_carries_resolved_url(self) -> None:
        service = self._make_resolver_service()
        sr_url = "https://jobs.smartrecruiters.com/Solidigm/7440001"
        redirect_url = "https://builtin.com/job/intern/202?handler=ApplyRedirect"
        page = _FakeBuiltInPage(
            url="https://builtin.com/job/intern/202",
            extracted_apply_url="/job/intern/202?handler=ApplyRedirect",
            redirect_map={redirect_url: sr_url},
        )
        with self.assertRaises(UnsupportedApplyTargetError) as ctx:
            service._resolve_adapter({"id": 5, "source": "builtin"}, page, "https://builtin.com/job/intern/202")
        self.assertEqual(ctx.exception.blocker_reason, "unsupported_portal")
        self.assertEqual(ctx.exception.target_url, sr_url)

    def test_export_browser_fallback_queue_filters_duplicates_foreign_and_exclusions(self) -> None:
        # 1. Submitted prior role -> triggers duplicate_submitted_role against Blacksmith #2
        j_sub = self._insert_job(company="Blacksmith", title="Software Engineering Intern", run_id=203, dedupe_suffix="sub")
        a_sub, _ = self._create_tailoring_files(job_id=j_sub)
        self._create_app_run(job_id=j_sub, artifact_id=a_sub, status="submitted", blocked_reason=None, adapter_name="ashby")

        # 2. Eligible US unsupported_portal role (Indianapolis, IN must NOT be mistaken for India!)
        j_ok = self._insert_job(
            company="Acme AI",
            title="Software Engineer Intern",
            location="Indianapolis, IN",
            url="https://jobs.lever.co/acme/1",
            run_id=204,
            dedupe_suffix="ok",
        )
        a_ok, _ = self._create_tailoring_files(job_id=j_ok)
        self._create_app_run(job_id=j_ok, artifact_id=a_ok, target_url="https://jobs.lever.co/acme/1")

        # 3. Duplicate within queue -> skipped (duplicate_in_queue)
        j_dup_batch = self._insert_job(
            company="Acme AI",
            title="Software Engineer Intern",
            location="Remote, US",
            url="https://jobs.lever.co/acme/2",
            run_id=204,
            dedupe_suffix="dup_batch",
        )
        a_dup_batch, _ = self._create_tailoring_files(job_id=j_dup_batch)
        self._create_app_run(job_id=j_dup_batch, artifact_id=a_dup_batch, target_url="https://jobs.lever.co/acme/2")

        # 4. Duplicate of submitted Blacksmith role -> skipped (duplicate_submitted_role)
        j_dup_sub = self._insert_job(
            company="Blacksmith",
            title="Software Engineering Intern",
            location="San Francisco, CA",
            url="https://jobs.ashbyhq.com/blacksmith/1",
            run_id=204,
            dedupe_suffix="dup_sub",
        )
        a_dup_sub, _ = self._create_tailoring_files(job_id=j_dup_sub)
        self._create_app_run(job_id=j_dup_sub, artifact_id=a_dup_sub)

        # 5. Foreign India role -> skipped (foreign_location)
        j_india = self._insert_job(
            company="GlobalCorp",
            title="ML Intern",
            location="Noida, UP, IN",
            url="https://jobs.smartrecruiters.com/GlobalCorp/1",
            run_id=204,
            dedupe_suffix="india",
        )
        a_india, _ = self._create_tailoring_files(job_id=j_india)
        self._create_app_run(
            job_id=j_india,
            artifact_id=a_india,
            target_url="https://jobs.smartrecruiters.com/GlobalCorp/1",
        )

        # 6. YC workatastartup domain -> skipped (excluded_domain)
        j_yc = self._insert_job(
            company="YCStartup",
            title="SWE Intern",
            location="San Francisco, CA",
            url="https://www.workatastartup.com/jobs/999",
            run_id=204,
            dedupe_suffix="yc",
        )
        a_yc, _ = self._create_tailoring_files(job_id=j_yc)
        self._create_app_run(job_id=j_yc, artifact_id=a_yc, target_url="https://www.workatastartup.com/jobs/999")

        # 7. Wrong blocker reason -> skipped (not_unsupported_portal)
        j_login = self._insert_job(
            company="Zscaler",
            title="AI Intern",
            location="San Jose, CA",
            url="https://builtin.com/job/zscaler/1",
            run_id=204,
            dedupe_suffix="login",
        )
        a_login, _ = self._create_tailoring_files(job_id=j_login)
        self._create_app_run(job_id=j_login, artifact_id=a_login, blocked_reason="login_wall")

        # 8. Missing resume.pdf -> skipped (missing_resume_pdf)
        j_nopdf = self._insert_job(
            company="NoPdf",
            title="Backend Intern",
            location="Austin, TX",
            url="https://jobs.lever.co/nopdf/1",
            run_id=204,
            dedupe_suffix="nopdf",
        )
        a_nopdf, _ = self._create_tailoring_files(job_id=j_nopdf, with_resume=False)
        self._create_app_run(job_id=j_nopdf, artifact_id=a_nopdf, target_url="https://jobs.lever.co/nopdf/1")

        result = export_browser_fallback_queue(self.store, run_id=204)
        self.assertEqual(result["eligible_count"], 1)
        self.assertEqual(result["eligible"][0]["job_id"], j_ok)
        self.assertEqual(result["eligible"][0]["target_url"], "https://jobs.lever.co/acme/1")

        reasons_by_id = {item["job_id"]: item["reason"] for item in result["skipped"]}
        self.assertEqual(reasons_by_id[j_dup_batch], "duplicate_in_queue")
        self.assertEqual(reasons_by_id[j_dup_sub], "duplicate_submitted_role")
        self.assertEqual(reasons_by_id[j_india], "foreign_location")
        self.assertEqual(reasons_by_id[j_yc], "excluded_domain")
        self.assertEqual(reasons_by_id[j_login], "not_unsupported_portal")
        self.assertEqual(reasons_by_id[j_nopdf], "missing_resume_pdf")

    def test_reconcile_submitted_and_redirected_supported_ats_and_captcha(self) -> None:
        job_id = self._insert_job(company="Solidigm", title="Data Engineering Intern", run_id=204, dedupe_suffix="sol")
        art_id, _ = self._create_tailoring_files(job_id=job_id)
        run_id, app_dir = self._create_app_run(job_id=job_id, artifact_id=art_id)

        # First mark redirected_supported_ats
        redir = reconcile_browser_fallback_result(
            self.store,
            job_id=job_id,
            status="redirected_supported_ats",
            final_url="https://revantage.wd1.myworkdayjobs.com/Careers/job/Intern",
            details="Redirected from Built In to Workday.",
        )
        self.assertEqual(redir["status"], "blocked")
        self.assertEqual(redir["blocked_reason"], "redirected_supported_ats")
        job_row = self.store._conn.execute("SELECT source_metadata FROM jobs WHERE id = ?", (job_id,)).fetchone()
        meta = json.loads(job_row["source_metadata"])
        self.assertEqual(meta["external_apply_url"], "https://revantage.wd1.myworkdayjobs.com/Careers/job/Intern")

        # Mark blocked_captcha
        cap = reconcile_browser_fallback_result(
            self.store,
            job_id=job_id,
            status="blocked_captcha",
            details="Cloudflare Turnstile presented.",
        )
        self.assertEqual(cap["blocked_reason"], "captcha")
        self.assertTrue((app_dir / "blocker.json").is_file())

        # Reconcile as submitted
        sub = reconcile_browser_fallback_result(
            self.store,
            job_id=job_id,
            status="submitted",
            final_url="https://jobs.smartrecruiters.com/Solidigm/thanks",
            adapter_name="smartrecruiters_browser",
            confirmation_message="Application submitted!",
            gmail_id="msg-123",
        )
        self.assertEqual(sub["status"], "submitted")
        self.assertEqual(sub["adapter_name"], "smartrecruiters_browser")
        run_row = self.store.get_application_run(run_id)
        self.assertEqual(run_row["status"], "submitted")
        self.assertIsNone(run_row["blocked_reason"])
        self.assertIsNone(run_row["blocked_payload"])
        self.assertFalse((app_dir / "blocker.json").exists())
        self.assertTrue((app_dir / "confirmation.json").is_file())

    def test_cli_export_and_reconcile_commands(self) -> None:
        job_id = self._insert_job(company="LeverCo", title="Platform Intern", run_id=301, dedupe_suffix="cli")
        art_id, _ = self._create_tailoring_files(job_id=job_id)
        self._create_app_run(job_id=job_id, artifact_id=art_id, target_url="https://jobs.lever.co/leverco/1")
        self.store.close()  # Allow CLI commands to open SQLite cleanly.

        fake_settings = SimpleNamespace(db_path=str(self.db_path))

        with patch("job_hunter.apply_jobs.load_settings", return_value=fake_settings):
            out = io.StringIO()
            with patch.object(sys, "argv", ["apply_jobs", "export-browser-queue", "--run-id", "301"]):
                with redirect_stdout(out):
                    rc = apply_jobs.main()
            self.assertEqual(rc, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["eligible_count"], 1)
            self.assertEqual(payload["eligible"][0]["job_id"], job_id)

            out2 = io.StringIO()
            with patch.object(
                sys,
                "argv",
                [
                    "apply_jobs",
                    "reconcile-browser-result",
                    "--job-id",
                    str(job_id),
                    "--status",
                    "ineligible",
                    "--details",
                    "Requires US Citizenship",
                ],
            ):
                with redirect_stdout(out2):
                    rc2 = apply_jobs.main()
            self.assertEqual(rc2, 0)
            payload2 = json.loads(out2.getvalue())
            self.assertEqual(payload2["blocked_reason"], "ineligible")

    def test_resolver_answers_yes_for_legal_name_match_question(self) -> None:
        profile, answers = load_application_inputs("profiles", "data_intern")
        resolver = AnswerResolver(profile=profile, answers=answers, enable_llm_fallback=False)
        res = resolver.resolve(
            field_name="legal_name_check",
            field_type="select",
            question_text=(
                "Do the first and last names provided on the first page match your legal name "
                "as shown on your passport, driver's license, Social Security card, or other government-issued identification?*"
            ),
            options=["Select One", "Yes", "No"],
        )
        self.assertEqual(res.answer, "Yes")
        self.assertEqual(res.source, "computed:identity.legal_name_match")

    def test_handshake_click_discovery_extracts_step2_external_href(self) -> None:
        service = self._make_resolver_service()
        target_href = "https://apply.careers.microsoft.com/careers/apply?pid=12345"

        class _Step2Locator:
            def __init__(self, href: str) -> None:
                self._href = href

            def count(self) -> int:
                return 1

            @property
            def first(self):
                return self

            def get_attribute(self, name: str) -> str:
                return self._href if name == "href" else ""

            def click(self) -> None:
                pass

        class _ExtBtnLocator:
            def count(self) -> int:
                return 1

            @property
            def first(self):
                return self

            def click(self) -> None:
                pass

        class _ClickPage:
            url = "https://app.joinhandshake.com/jobs/12091549"
            context = SimpleNamespace(pages=[])

            def locator(self, selector: str):
                if "Apply externally" in selector:
                    return _ExtBtnLocator()
                if "External Application" in selector:
                    return _Step2Locator(target_href)
                return _FakeLocator()

            def wait_for_timeout(self, ms: int) -> None:
                pass

        resolved = service._discover_external_apply_url_from_click(_ClickPage(), _ClickPage.url)
        self.assertEqual(resolved, target_href)

    def test_phenom_adapter_excludes_oracle_hcm_urls(self) -> None:
        from job_hunter.apply.adapters.phenom import PhenomAdapter

        adapter = PhenomAdapter()
        oracle_url = "https://fa-exhh-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/StaplesInc/job/78151"
        page = _FakeBuiltInPage(url=oracle_url, html="<html><body>apply phenom</body></html>")
        self.assertFalse(adapter.is_phenom_target(oracle_url, page=page))

    def test_first_external_popup_url_ignores_about_blank_until_resolved(self) -> None:
        service = self._make_resolver_service()

        class _ResolvingPopup:
            def __init__(self) -> None:
                self.url = "about:blank"
                self._ticks = 0

            def wait_for_load_state(self, state: str, timeout: int = 3000) -> None:
                pass

            def wait_for_timeout(self, ms: int) -> None:
                self._ticks += 1
                if self._ticks >= 2:
                    self.url = "https://tapestry.wd5.myworkdayjobs.com/en-US/Tapestry/job/Intern"

        popup = _ResolvingPopup()
        context = SimpleNamespace(pages=[popup])
        resolved = service._first_external_popup_url(context, [])
        self.assertEqual(resolved, "https://tapestry.wd5.myworkdayjobs.com/en-US/Tapestry/job/Intern")


if __name__ == "__main__":
    unittest.main()
