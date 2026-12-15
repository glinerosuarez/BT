from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

from job_hunter.apply.adapters.ashby import AshbyAdapter
from job_hunter.apply.adapters.greenhouse import GreenhouseAdapter
from job_hunter.apply.adapters.handshake import HandshakeAdapter
from job_hunter.apply.adapters.handshake_fellow import HandshakeFellowAdapter
from job_hunter.apply.adapters.icims import ICIMSAdapter
from job_hunter.apply.adapters.linkedin import LinkedInEasyApplyAdapter
from job_hunter.apply.adapters.phenom import PhenomAdapter
from job_hunter.apply.adapters.workday import WorkdayAdapter
from job_hunter.apply.email_codes import extract_verification_code
from job_hunter.apply.profile_loader import ProfileValidationError, load_application_inputs
from job_hunter.apply.resolver import AnswerResolver, ResolutionError
from job_hunter.apply.service import ApplicationService, UnsupportedApplyTargetError
from job_hunter.apply.types import ApplicationAnswers, Blocker, SubmitResult, WorkdayCredential
from job_hunter.config import Settings
from job_hunter.models import JobRecord
from job_hunter.storage import JobStore
from job_hunter.tailoring.service import TailoringService
from job_hunter.tailoring.types import TailoringResult


class FakeProvider:
    provider_name = "anthropic"
    model_name = "fake-claude"

    def generate(self, *, profile, job_context) -> TailoringResult:
        return TailoringResult(
            resume_markdown="# Resume\n",
            cover_letter_markdown="# Cover Letter\n",
            highlight_requirements=["Python"],
            evidence_map=[{"job_requirement": "Python", "profile_evidence": "Python"}],
            provider_name=self.provider_name,
            model_name=self.model_name,
        )


class FakePage:
    def __init__(
        self,
        *,
        url: str,
        fields=None,
        confirmation=None,
        easy_apply=True,
        greenhouse=True,
        icims=False,
        ashby=False,
        phenom=False,
    ) -> None:
        self.url = url
        self._fields = list(fields or [])
        self._confirmation = dict(confirmation or {})
        self._easy_apply = easy_apply
        self._greenhouse = greenhouse
        self._icims = icims
        self._ashby = ashby
        self._phenom = phenom
        self._content = ""
        self._login_wall = False
        self._captcha = False
        self._unsupported_widget = False
        self._ambiguous_submit = False
        self._candidate_profile = False
        self._candidate_questions = False
        self._question_stage_kind = "candidate"
        self.external_url = ""
        self.values: dict[str, str] = {}
        self.submitted = False
        self.verification_code = ""
        self._frame_texts: list[str] = []
        self.clicked_buttons: list[str] = []
        self.professional_experience_controls: list[dict[str, object]] = []
        self.failed_field_names: set[str] = set()
        self.switch_to_questions_after_update = False

    def goto(self, url: str, *, wait_until: str = "domcontentloaded") -> None:
        self.url = url

    def content(self) -> str:
        return self._content or ("easy apply" if self._easy_apply else "external apply")

    def evaluate(self, script: str, *args):
        return None

    def extract_fields(self):
        return self._fields

    def set_field(self, field, value: str) -> None:
        if str(field.get("field_name") or "") in self.failed_field_names:
            raise RuntimeError("simulated field interaction failure")
        self.values[str(field.get("field_name") or field.get("question_text"))] = value
        field["current_value"] = value

    def set_input_files(self, selector: str, upload_path: str) -> None:
        self.values[f"file:{selector}"] = upload_path

    def submit_application(self) -> None:
        self.submitted = True

    def extract_confirmation(self):
        return self._confirmation

    def detect_easy_apply(self) -> bool:
        return self._easy_apply

    def extract_external_apply_url(self) -> str:
        return self.external_url

    def detect_greenhouse(self) -> bool:
        return self._greenhouse

    def detect_icims(self) -> bool:
        return self._icims

    def detect_ashby(self) -> bool:
        return self._ashby

    def detect_phenom(self) -> bool:
        return self._phenom

    def detect_candidate_profile(self) -> bool:
        return self._candidate_profile

    def detect_candidate_questions(self) -> bool:
        return self._candidate_questions

    def detect_login_wall(self) -> bool:
        return self._login_wall

    def detect_captcha(self) -> bool:
        return self._captcha

    def detect_unsupported_widget(self) -> bool:
        return self._unsupported_widget

    def detect_ambiguous_submit_state(self) -> bool:
        return self._ambiguous_submit

    def fill_email_verification_code(self, code: str) -> None:
        self.verification_code = code
        if code:
            self._confirmation = {"message": "Application submitted"}

    def frame_texts(self) -> list[str]:
        return list(self._frame_texts)

    def screenshot(self, *, path: str, full_page: bool = True) -> None:
        Path(path).write_bytes(b"fake-screenshot")

    def click_button(self, label: str) -> bool:
        self.clicked_buttons.append(label)
        if label == "Update Profile":
            if self.switch_to_questions_after_update:
                self._candidate_profile = False
                self._candidate_questions = True
                self._question_stage_kind = "candidate"
                self.url = "https://uscareers-medpace.icims.com/jobs/12767/questions?global=1"
                self._frame_texts = ["Candidate Questions\nPlease answer the following questions\nSubmit"]
            else:
                self._confirmation = {"message": "Application submitted"}
        if label == "Submit":
            if self._candidate_questions and self._question_stage_kind == "candidate":
                self._question_stage_kind = "job_specific"
                self.url = "https://uscareers-medpace.icims.com/jobs/12767/questions"
                self._frame_texts = ["Job Specific Questions\nRequired field\nSubmit"]
                self._fields = [
                    {"field_name": "hear_about", "question_text": "How did you hear about this position?", "field_type": "select-one", "required": True, "current_value": "Job Board"},
                    {"field_name": "hear_about_other", "question_text": "If Other, please specify", "field_type": "select-one", "required": False, "current_value": "LinkedIn"},
                    {"field_name": "undergrad_gpa", "question_text": "What is/was your undergraduate GPA on a 4.0 scale?", "field_type": "select-one", "required": True, "current_value": ""},
                ]
            else:
                self._confirmation = {"message": "Application submitted"}
        return True

    def document_file_inputs(self, section_name: str) -> list[str]:
        return [f"{section_name.lower().replace(' ', '_')}_input"]

    def extract_professional_experience_controls(self):
        return list(self.professional_experience_controls)


class FakeSession:
    def __init__(self, page: FakePage) -> None:
        self.page = page

    def new_page(self) -> FakePage:
        return self.page

    def close(self) -> None:
        return None


class FakeBrowserManager:
    def __init__(self, page: FakePage) -> None:
        self.page = page
        self.open_calls: list[str] = []
        self.headless_calls: list[bool | None] = []

    def open(self, *, adapter_name: str, headless: bool | None = None):
        self.open_calls.append(adapter_name)
        self.headless_calls.append(headless)
        return FakeSession(self.page)


class FakeWorkdayPage:
    def __init__(self, *, verification_gate: bool = False, unknown_required_field: bool = False) -> None:
        self.url = "https://iherb.wd5.myworkdayjobs.com/en-US/Careers/job/Home-Office-CA/Software-Development-Intern_R107025-1/apply/applyManually"
        self._stage = "verification" if verification_gate else "my_information"
        self._unknown_required_field = unknown_required_field
        self.values: dict[str, str] = {}
        self.clicked_actions: list[str] = []
        self.verification_code = ""
        self._steps = ["my_information", "my_experience", "review", "submitted"]
        self._fields_by_stage = {
            "my_information": [
                {"field_name": "full_name", "question_text": "What is your full name?", "field_type": "text", "required": True, "current_value": ""},
                {"field_name": "email", "question_text": "Email", "field_type": "text", "required": True, "current_value": ""},
                {"field_name": "resume", "question_text": "Upload your resume", "field_type": "file", "required": True, "current_value": ""},
                {"field_name": "cover_letter", "question_text": "Upload your cover letter", "field_type": "file", "required": True, "current_value": ""},
            ],
            "my_experience": [
                {"field_name": "work_auth", "question_text": "Are you currently authorized to work in the United States?", "field_type": "radio-group", "required": True, "current_value": "", "options": [{"selector": "#work-auth-yes", "label": "Yes", "value": "Yes", "checked": False}, {"selector": "#work-auth-no", "label": "No", "value": "No", "checked": False}]},
            ],
            "review": [],
        }
        if unknown_required_field:
            self._fields_by_stage["my_experience"].append(
                {"field_name": "favorite_snack", "question_text": "Favorite snack", "field_type": "text", "required": True, "current_value": ""}
            )

    def content(self) -> str:
        if self._stage == "verification":
            return "Enter verification code We sent a verification code Resend code Submit"
        if self._stage == "submitted":
            return "Thank you for applying. Your application has been submitted."
        stage_text = {
            "my_information": "My Information Continue",
            "my_experience": "My Experience Continue",
            "review": "Review Submit Application",
        }[self._stage]
        return f"Careers at iHerb {stage_text}"

    def has_workday_form_widgets(self) -> bool:
        return self._stage in {"my_information", "my_experience", "review"}

    def extract_workday_fields(self):
        return self._fields_by_stage.get(self._stage, [])

    def set_workday_field(self, field, value: str) -> None:
        key = str(field.get("field_name") or field.get("question_text"))
        self.values[key] = value
        field["current_value"] = value
        options = field.get("options")
        if isinstance(options, list):
            lowered = value.strip().lower()
            for option in options:
                if not isinstance(option, dict):
                    continue
                label = str(option.get("label") or option.get("value") or "").strip().lower()
                option["checked"] = label == lowered or lowered in label or label in lowered
            field["current_value"] = value

    def extract_workday_navigation_action(self) -> str:
        if self._stage == "my_information":
            return "continue"
        if self._stage == "my_experience":
            return "continue"
        if self._stage == "review":
            return "submit"
        return ""

    def click_workday_navigation(self, action: str) -> bool:
        self.clicked_actions.append(action)
        if self._stage == "my_information" and action == "continue":
            self._stage = "my_experience"
            return True
        if self._stage == "my_experience" and action == "continue":
            self._stage = "review"
            return True
        if self._stage == "review" and action == "submit":
            self._stage = "submitted"
            self.url = "https://iherb.wd5.myworkdayjobs.com/en-US/Careers/application/submitted"
            return True
        return False

    def fill_email_verification_code(self, code: str) -> None:
        self.verification_code = code
        self._stage = "my_information"

    def wait_for_timeout(self, milliseconds: int) -> None:
        return None


class FakeContext:
    def __init__(self, pages) -> None:
        self.pages = pages


class FakeButtonLocator:
    def __init__(self, page, *, available: bool) -> None:
        self._page = page
        self._available = available

    @property
    def first(self):
        return self

    def count(self) -> int:
        return 1 if self._available else 0

    def click(self) -> None:
        self._page.trigger_external_apply_button()


class FakeInteractiveLinkedInPage:
    def __init__(self, *, external_target_url: str) -> None:
        self.url = "https://www.linkedin.com/jobs/view/1"
        self._external_target_url = external_target_url
        self.context = FakeContext([self])

    def evaluate(self, script: str):
        return ""

    def locator(self, selector: str):
        page = self

        class _Locator:
            def __init__(self, *, available: bool = False) -> None:
                self._available = available

            def evaluate_all(self, script: str):
                return []

            def filter(self, *, has_text: str):
                return _Locator(available=self._available and has_text in {"Apply", "Apply now"})

            @property
            def first(self):
                return self

            def count(self) -> int:
                return 1 if self._available else 0

            def click(self) -> None:
                page.trigger_external_apply_button()

        return _Locator(available=selector in {"button", "a", '[role="button"]'})

    def wait_for_timeout(self, milliseconds: int) -> None:
        return None

    def trigger_external_apply_button(self) -> None:
        popup = type("PopupPage", (), {"url": self._external_target_url})()
        self.context.pages.append(popup)


class FakeSelectLocator:
    def __init__(self, *, options: list[dict[str, object]], fail_select_option: bool = False) -> None:
        self.options = [dict(option) for option in options]
        self.fail_select_option = fail_select_option
        self.selected_value = ""
        self.events_dispatched = 0

    def select_option(self, *, label: str | None = None, value: str | None = None, index: int | None = None) -> None:
        if self.fail_select_option:
            raise RuntimeError("select_option failed")
        if index is not None:
            option = self.options[index]
            self.selected_value = str(option.get("value") or "")
            return
        target = value if value is not None else label
        for option in self.options:
            if option.get("value") == target or option.get("label") == target:
                self.selected_value = str(option.get("value") or "")
                return
        raise RuntimeError("option not found")

    def evaluate(self, script: str, arg=None):
        if "Array.from(el.options).map" in script:
            if "index" in script:
                return [dict(option) for option in self.options]
            return [{"value": str(option.get("value") or ""), "label": str(option.get("label") or "")} for option in self.options]
        if "dispatchEvent" in script and "optionIndex" not in script:
            self.events_dispatched += 1
            return True
        if "optionIndex" in script:
            option = self.options[int(arg)]
            self.selected_value = str(option.get("value") or "")
            self.events_dispatched += 1
            return True
        raise RuntimeError("unexpected evaluate script")


class ApplyJobsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db_path = str(self.root / "test.db")
        self.profile_root = self.root / "profiles"
        self.output_root = self.root / "artifacts"
        self._write_profile("default")
        self.settings = make_settings(self.db_path, str(self.profile_root), str(self.output_root))
        self.store = JobStore(self.db_path)
        self.store.insert_job(
            JobRecord(
                source="linkedin",
                external_id="li-1",
                url="https://www.linkedin.com/jobs/view/1",
                title="ML Intern",
                company="Acme",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Build ML systems.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.95,
                profile_match_label="pass",
                job_text_version="job_text_v1",
                job_text_snapshot="TITLE: ML Intern",
            ),
            "li-1",
        )
        self.store.insert_job(
            JobRecord(
                source="greenhouse",
                external_id="gh-1",
                url="https://boards.greenhouse.io/acme/jobs/1",
                title="Data Intern",
                company="Beta",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Analyze data.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.72,
                profile_match_label="review",
            ),
            "gh-1",
        )
        self.tailoring_service = TailoringService(settings=self.settings, store=self.store, provider=FakeProvider())
        with patch("job_hunter.tailoring.service._render_markdown_pdf", side_effect=self._write_fake_pdf):
            self.tailoring_service.generate_for_job(job_id=1, profile_name="default")
            self.tailoring_service.generate_for_job(job_id=2, profile_name="default")

    def tearDown(self) -> None:
        self.store.close()
        self.temp_dir.cleanup()

    def test_schema_migration_creates_application_tables(self) -> None:
        tables = self.store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('application_runs', 'application_steps')"
        ).fetchall()
        self.assertEqual({row["name"] for row in tables}, {"application_runs", "application_steps"})

    def test_profile_loader_rejects_missing_required_fields(self) -> None:
        broken_dir = self.profile_root / "broken"
        broken_dir.mkdir(parents=True, exist_ok=True)
        (broken_dir / "application_profile.json").write_text(json.dumps({"identity": {}}), encoding="utf-8")
        (broken_dir / "application_answers.json").write_text("{}", encoding="utf-8")
        with self.assertRaises(ProfileValidationError):
            load_application_inputs(str(self.profile_root), "broken")

    def test_answer_resolver_precedence(self) -> None:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        answers.field_defaults["veteran_status"] = "Decline"
        resolver = AnswerResolver(profile=profile, answers=answers)
        self.assertEqual(resolver.resolve(question_text="What is your full name?").source, "structured:identity.full_name")
        self.assertEqual(
            resolver.resolve(question_text="Are you willing to complete a background check?").source,
            "override:exact",
        )
        self.assertEqual(
            resolver.resolve(question_text="How did you hear about us?").source,
            "override:contains",
        )
        self.assertEqual(
            resolver.resolve(question_text="Please share your pronouns").source,
            "override:regex",
        )
        self.assertEqual(
            resolver.resolve(question_text="veteran status", field_name="veteran_status").source,
            "default:veteran_status",
        )
        with self.assertRaises(ResolutionError):
            resolver.resolve(question_text="What is your favorite database?")

    def test_answer_resolver_relocation_question(self) -> None:
        resolver = self._resolver()
        res = resolver.resolve(question_text="Are you open to relocating to San Francisco, CA?")
        self.assertEqual(res.answer, "Yes")
        self.assertEqual(res.source, "computed:preferences.relocation_ok")

    def test_answer_resolver_reside_within_united_states(self) -> None:
        resolver = self._resolver()
        res = resolver.resolve(question_text="Do you reside within the United States?*")
        self.assertEqual(res.answer, "Yes")
        self.assertEqual(res.source, "computed:identity.us_resident")

    def test_answer_resolver_does_not_match_city_inside_ethnicity(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve(
            question_text="Please select the ethnicity which most accurately describes how you identify yourself.*"
        )
        self.assertEqual(resolution.source, "computed:self_identify.ethnicity")
        self.assertNotEqual(resolution.answer, resolver.profile.identity.city)

    def test_answer_resolver_uses_profile_ethnicity_for_direct_ethnicity_dropdown(self) -> None:
        resolver = self._resolver()
        resolver.answers.field_defaults["race_ethnicity"] = "Hispanic or Latino"

        resolution = resolver.resolve(
            question_text="Please select your Ethnicity from the list below:*",
            field_name="ethnicity",
            field_type="listbox-button",
        )

        self.assertEqual(resolution.answer, "Hispanic or Latino")
        self.assertEqual(resolution.source, "computed:self_identify.ethnicity")

    def test_answer_resolver_accepts_possessive_veteran_status_label(self) -> None:
        resolver = self._resolver()
        resolver.answers.field_defaults["veteran_status"] = False

        resolution = resolver.resolve(
            question_text="Please select your Veteran's Status from the list below:*",
            field_name="veteranStatus",
            field_type="listbox-button",
        )

        self.assertEqual(resolution.answer, "I am not a protected veteran.")

    def test_answer_resolver_does_not_use_school_for_university_organization_question(self) -> None:
        resolver = self._resolver()
        with self.assertRaises(ResolutionError):
            resolver.resolve(
                question_text="Have you held leadership roles through university organizations such as clubs or societies?*"
            )

    def test_answer_resolver_does_not_treat_restrictive_agreement_prompt_as_employer_name(self) -> None:
        resolver = self._resolver()
        question = (
            "Have you signed any agreements with your current or former employer(s) that could restrict "
            "your ability to work for this company?*"
        )

        with self.assertRaises(ResolutionError):
            resolver.resolve(question_text=question, field_type="radio-group")

        resolver.answers.question_overrides.append(
            type(resolver.answers.question_overrides[0])(
                match_type="contains",
                pattern="signed any agreements with your current or former employer",
                answer="No",
            )
        )
        resolution = resolver.resolve(question_text=question, field_type="radio-group")
        self.assertEqual(resolution.answer, "No")
        self.assertEqual(resolution.source, "override:contains")

    def test_answer_resolver_does_not_treat_government_employment_disclosure_as_salary(self) -> None:
        resolver = self._resolver()
        question = (
            "Have you ever worked for the U.S. Government, including military active duty, or as a civilian "
            "employee? The company may be prohibited from offering employment or providing compensation.*"
        )

        with self.assertRaises(ResolutionError):
            resolver.resolve(question_text=question, field_type="listbox-button")

    def test_answer_resolver_does_not_treat_government_agency_disclosure_as_state(self) -> None:
        resolver = self._resolver()
        question = (
            "Have you worked in the last three years for a foreign, state, or local government agency in which "
            "you occupied a position of influence on procurement matters?*"
        )

        with self.assertRaises(ResolutionError):
            resolver.resolve(question_text=question, field_type="listbox-button")

    def test_answer_resolver_does_not_treat_phone_consent_as_phone_number(self) -> None:
        resolver = self._resolver()
        question = (
            "I consent to receive telephone calls and text messages at any phone numbers I have provided for "
            "employment-related purposes.*"
        )

        with self.assertRaises(ResolutionError):
            resolver.resolve(question_text=question, field_type="listbox-button")

    def test_answer_resolver_exposes_explicit_override_without_mutating_structured_profile(self) -> None:
        resolver = self._resolver()
        original_gpa = resolver.profile.education.gpa
        resolver.answers.question_overrides.append(
            type(resolver.answers.question_overrides[0])(
                match_type="contains",
                pattern="current cumulative GPA",
                answer="3.7 or Higher",
            )
        )

        resolution = resolver.explicit_override(question_text="What is your current cumulative GPA on a 4.0 scale?*")

        self.assertIsNotNone(resolution)
        self.assertEqual(resolution.answer, "3.7 or Higher")
        self.assertEqual(resolver.profile.education.gpa, original_gpa)

    def test_answer_resolver_override_precedes_computed_salary_fallback(self) -> None:
        resolver = self._resolver()
        resolver.answers.question_overrides.append(
            type(resolver.answers.question_overrides[0])(
                match_type="exact",
                pattern="what is your desired salary range?*",
                answer="$50,000 - $65,000",
            )
        )

        resolution = resolver.resolve(question_text="What is your desired salary range?*")

        self.assertEqual(resolution.answer, "$50,000 - $65,000")
        self.assertEqual(resolution.source, "override:exact")

    def test_answer_resolver_computes_major_eligibility_from_structured_education(self) -> None:
        resolver = self._resolver()

        resolution = resolver.resolve(
            question_text="Are you currently pursuing a Major in one of the following disciplines: Computer Science or Computer Engineering*",
            field_type="select-one",
        )

        self.assertEqual(resolution.answer, "Yes")
        self.assertEqual(resolution.source, "computed:education.major_eligibility")

    def test_answer_resolver_computes_split_name_fields_when_structured_keys_are_absent(self) -> None:
        resolver = self._resolver()
        self.assertEqual(
            resolver.resolve(question_text="First Name", field_name="first_name", field_type="text").answer,
            "Ada",
        )
        self.assertEqual(
            resolver.resolve(question_text="Last Name", field_name="last_name", field_type="text").answer,
            "Lovelace",
        )
        self.assertEqual(
            resolver.resolve(question_text="Father's Family Name*", field_name="legalName--lastName", field_type="text").answer,
            "Lovelace",
        )

    def test_answer_resolver_computes_workday_phone_and_employment_answers(self) -> None:
        resolver = self._resolver()
        self.assertEqual(
            resolver.resolve(question_text="Have you previously been employed by iHerb?", field_name="previously-employed", field_type="radio-group").answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Are you currently working at Key (as an employee, intern, or contractor)?*",
                field_name="currently-working-at-key",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Are you willing to relocate?*",
                field_name="7dffeb7d325c100165da79533dca0006",
                field_type="listbox-button",
            ).answer,
            "Yes",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Are you currently running for or planning to run for public office OR do you currently hold, or have you held in the past two (2) years, a position with a government entity?*",
                field_name="public-office",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Have you ever been discharged, asked to resign, or resigned to avoid termination from any former employment?*",
                field_name="employment-termination",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Application acknowledgement: select I acknowledge to certify the application is true.*",
                field_name="application-acknowledgement",
                field_type="listbox-button",
            ).answer,
            "I acknowledge",
        )
        self.assertEqual(
            resolver.resolve(
                question_text=(
                    "I recognize that I may waive my right to receive a copy of any public record "
                    "obtained by the company from a non-CRA source pursuant to California Civil Code "
                    "section 1786, et seq. Please select the appropriate box."
                ),
                field_name="california-public-record-waiver",
                field_type="listbox-button",
            ).answer,
            "Waive",
        )
        california_profile, california_answers = load_application_inputs(str(self.profile_root), "default")
        california_profile.identity.region = "CA"
        california_resolver = AnswerResolver(profile=california_profile, answers=california_answers)
        self.assertEqual(
            california_resolver.resolve(
                question_text="Are you a California resident?*",
                field_name="california-resident",
                field_type="listbox-button",
            ).answer,
            "Yes",
        )
        self.assertEqual(
            resolver.resolve(question_text="Were you previously employed at DataRobot?", field_name="candidateIsPreviousWorker", field_type="radio-group").answer,
            "No",
        )
        resolver.answers.field_defaults["previous_employers"] = "EPAM || Perficient || Impatico"
        self.assertEqual(
            resolver.resolve(
                question_text="Have you ever worked at Crowe before?*",
                field_name="previous-employer",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        resolver.answers.field_defaults["pursue_cpa"] = "false"
        self.assertEqual(
            resolver.resolve(
                question_text="Do you plan to pursue a CPA?*",
                field_name="cpa-intent",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        resolver.answers.field_defaults["valid_drivers_license"] = "true"
        self.assertEqual(
            resolver.resolve(
                question_text="Do you have a valid driver's license?*",
                field_name="drivers-license",
                field_type="listbox-button",
            ).answer,
            "Yes",
        )
        resolver.answers.field_defaults["ai_resume_screening_opt_in"] = "true"
        self.assertEqual(
            resolver.resolve(
                question_text="We use an AI-assisted resume-screening tool to help recruiters manage applications.*",
                field_name="ai-screening-notice",
                field_type="listbox-button",
            ).answer,
            "Opt In",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Have you ever worked for EPAM?*",
                field_name="previous-employer",
                field_type="listbox-button",
            ).answer,
            "Yes",
        )
        resolver.answers.field_defaults["company_client_relationship"] = "false"
        self.assertEqual(
            resolver.resolve(
                question_text="Do you currently work at a Crowe client?*",
                field_name="company-client",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        resolver.answers.field_defaults["close_personal_relationship"] = "false"
        self.assertEqual(
            resolver.resolve(
                question_text=(
                    "Do you have a familial (by blood or marriage), romantic, or close personal relationship "
                    "with a Crowe employee or applicant?*"
                ),
                field_name="personal-relationship",
                field_type="listbox-button",
            ).answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(question_text="Phone Device Type", field_name="deviceType", field_type="select-one").answer,
            "Mobile",
        )
        self.assertEqual(
            resolver.resolve(question_text="Country Phone Code*", field_name="phoneNumber--countryPhoneCode", field_type="text").answer,
            "+555",
        )
        self.assertEqual(
            resolver.resolve(question_text="Phone Number*", field_name="phoneNumber", field_type="text").answer,
            "5550100",
        )
        company = resolver.resolve(
            question_text="Company*",
            field_name="companyName",
            field_type="text",
        )
        self.assertEqual(company.answer, "Example Co")
        self.assertEqual(company.source, "structured:employment.current_company")
        self.assertEqual(
            resolver.resolve(
                question_text="From*",
                field_name="workExperience-6--startDate-dateSectionMonth-input",
                field_type="text",
            ).answer,
            "1",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="From*",
                field_name="workExperience-6--startDate-dateSectionYear-input",
                field_type="text",
            ).answer,
            str(datetime.now().year - 2),
        )
        self.assertEqual(
            resolver.resolve(
                question_text="To*",
                field_name="workExperience-6--endDate-dateSectionMonth-input",
                field_type="text",
            ).answer,
            str(datetime.now().month),
        )
        work_auth = resolver.resolve_for_portal(
            portal="workday",
            question_text="Are you legally permitted to work in the country where this job is located?*",
            field_name="work-authorization",
            field_type="listbox-button",
        )
        self.assertEqual(work_auth.answer, "Yes")
        self.assertEqual(work_auth.source, "capability:workday:work_auth_us:safe_autofill")
        sponsorship = resolver.resolve_for_portal(
            portal="workday",
            question_text="Will you now or in the future require DataRobot sponsorship for a visa or work permit in the country where the job is located?*",
            field_name="future-sponsorship",
            field_type="listbox-button",
        )
        self.assertEqual(sponsorship.answer, "No")
        self.assertEqual(sponsorship.source, "capability:workday:future_sponsorship_us:safe_autofill")
        hispanic_or_latino = resolver.resolve(
            question_text="Please indicate if you are Hispanic or Latino.*",
            field_name="hispanicOrLatino",
            field_type="listbox-button",
        )
        self.assertEqual(hispanic_or_latino.answer, "Yes")
        self.assertEqual(hispanic_or_latino.source, "computed:self_identify.hispanic_or_latino")
        veteran_status = resolver.resolve(
            question_text="Please select the veteran status which most accurately describes your status.*",
            field_name="veteranStatus",
            field_type="listbox-button",
        )
        self.assertEqual(veteran_status.answer, "I am not a protected veteran.")
        self.assertEqual(veteran_status.source, "computed:self_identify.veteran_status")
        disability_status = resolver.resolve(
            question_text="Please check one of the boxes below:*",
            field_name="selfIdentifiedDisabilityData--disabilityStatus",
            field_type="checkbox-group",
        )
        self.assertEqual(disability_status.answer, "No")
        self.assertEqual(disability_status.source, "computed:self_identify.disability_status")
        eligibility = resolver.resolve_for_portal(
            portal="workday",
            question_text="Please select the appropriate option describing your employment eligibility.*",
            field_name="employment-eligibility",
            field_type="listbox-button",
        )
        self.assertEqual(eligibility.answer, "__work_auth_us_no_sponsorship__")
        self.assertEqual(
            eligibility.source,
            "capability:workday:employment_eligibility_us:safe_autofill",
        )

    def test_workday_splits_complete_date_override_for_date_spinbuttons(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._date_component_value(
                field={"field_name": "primaryQuestionnaire--start-dateSectionMonth-input"},
                value="06/01/2027",
            ),
            "06",
        )
        self.assertEqual(
            adapter._date_component_value(
                field={"field_name": "primaryQuestionnaire--start-dateSectionDay-input"},
                value="06/01/2027",
            ),
            "01",
        )
        self.assertEqual(
            adapter._date_component_value(
                field={"field_name": "primaryQuestionnaire--start-dateSectionYear-input"},
                value="06/01/2027",
            ),
            "2027",
        )
        self.assertEqual(
            adapter._date_component_value(
                field={"field_name": "workExperience-4--startDate-dateSectionMonth-input"},
                value="5",
            ),
            "05",
        )

    def test_workday_uses_explicit_current_employment_start_date(self) -> None:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        profile.employment.current_start_date = "2026-05"
        resolver = AnswerResolver(profile=profile, answers=answers)

        self.assertEqual(
            resolver.resolve(
                question_text="From*",
                field_name="workExperience-4--startDate-dateSectionMonth-input",
                field_type="text",
            ).answer,
            "5",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="From*",
                field_name="workExperience-4--startDate-dateSectionYear-input",
                field_type="text",
            ).answer,
            "2026",
        )

    def test_workday_fills_explicit_self_identification_signed_date(self) -> None:
        resolution = WorkdayAdapter()._signed_attestation_date_resolution(
            field_name="selfIdentifiedDisabilityData--dateSignedOn-dateSectionMonth-input",
            question_text="Date*",
        )

        self.assertIsNotNone(resolution)
        assert resolution is not None
        self.assertEqual(resolution.answer, datetime.now().strftime("%m/%d/%Y"))
        self.assertEqual(
            resolution.source,
            "capability:workday:self_identify_date_signed:current_date",
        )
        self.assertIsNone(
            WorkdayAdapter()._signed_attestation_date_resolution(
                field_name="education--graduationDate-dateSectionMonth-input",
                question_text="Graduation date",
            )
        )

    def test_workday_blocks_assessment_checkpoint_without_opening_it(self) -> None:
        page = FakePage(url="https://example.myworkdayjobs.com/apply", easy_apply=False)
        page.evaluate = lambda _script: True

        self.assertTrue(WorkdayAdapter()._has_assessment_stage(page))

    def test_workday_employment_eligibility_only_matches_explicit_sponsorship_labels(self) -> None:
        adapter = WorkdayAdapter()

        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="employment-eligibility",
                target="__work_auth_us_no_sponsorship__",
                candidate="Authorized to work in the United States and will not require sponsorship",
            ),
            0,
        )
        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="employment-eligibility",
                target="__work_auth_us_no_sponsorship__",
                candidate="I am authorized to work permanently in the country.",
            ),
            0,
        )
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="employment-eligibility",
                target="__work_auth_us_no_sponsorship__",
                candidate="United States Citizen",
            ),
            0,
        )
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="employment-eligibility",
                target="__work_auth_us_no_sponsorship__",
                candidate="I have an active temporary work permit.",
            ),
            0,
        )

    def test_workday_country_equivalence_treats_united_states_of_america_as_united_states(self) -> None:
        adapter = WorkdayAdapter()
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="country",
                current_value="United States of America",
                desired_value="United States",
            )
        )

    def test_workday_waiver_listbox_matches_portal_full_label(self) -> None:
        adapter = WorkdayAdapter()
        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="california-public-record-waiver",
                target="Waive",
                candidate=(
                    "I waive and do not wish to receive a copy of any public records "
                    "obtained by the company from a non-CRA source about me."
                ),
            ),
            0,
        )

    def test_workday_veteran_status_equivalence_ignores_case_and_punctuation(self) -> None:
        adapter = WorkdayAdapter()
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="veteranStatus",
                current_value="I AM NOT A PROTECTED VETERAN",
                desired_value="I am not a protected veteran.",
            )
        )
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="veteranStatus",
                current_value="I am not a veteran",
                desired_value="I am not a protected veteran.",
            )
        )
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="veteranStatus",
                current_value="No, I am not a protected veteran",
                desired_value="I am not a protected veteran.",
            )
        )

    def test_workday_country_listbox_prefers_equivalent_country_over_partial_match(self) -> None:
        adapter = WorkdayAdapter()

        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="country",
                target="United States",
                candidate="United States of America",
            ),
            adapter._listbox_option_match_score(
                field_name="country",
                target="United States",
                candidate="United States Minor Outlying Islands",
            ),
        )

    def test_workday_gender_listbox_matches_man_and_rejects_woman(self) -> None:
        adapter = WorkdayAdapter()
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="gender",
                target="Male",
                candidate="1. Woman",
            ),
            0,
        )
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="gender",
                target="Male",
                candidate="2. Man",
            ),
            3,
        )
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="gender",
                current_value="2. Man",
                desired_value="Male",
            )
        )
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="veteranStatus",
                target="I am not a protected veteran.",
                candidate="2. I am not a protected veteran",
            ),
            3,
        )

    def test_workday_ethnicity_listbox_does_not_match_explicit_negation(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="ethnicity",
                target="Hispanic or Latino",
                candidate="American Indian or Alaska Native (Not Hispanic or Latino)",
            ),
            0,
        )
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="ethnicity",
                current_value="Hispanic or Latino (United States of America)",
                desired_value="Hispanic or Latino",
            )
        )

    def test_workday_source_prompt_uses_job_site_hierarchy_for_linkedin(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._prompt_selection_path(
                "LinkedIn",
                field={"question_text": "How Did You Hear About Us?*"},
            ),
            ["Job Sites", "LinkedIn"],
        )

    def test_workday_source_listbox_uses_explicit_job_board_hierarchy(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._listbox_selection_path(
                "A Job Board > LinkedIn",
                field={"question_text": "How Did You Hear About Us?*"},
            ),
            ["A Job Board", "LinkedIn"],
        )

    def test_workday_source_listbox_keeps_flat_source_answer_as_a_single_value(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._listbox_selection_path(
                "A Job Board - LinkedIn",
                field={"question_text": "How Did You Hear About Us?*"},
            ),
            ["A Job Board - LinkedIn"],
        )

    def test_workday_source_accepts_tenant_specific_linkedin_label(self) -> None:
        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="source",
                current_value="Internet - LinkedIn",
                desired_value="A Job Board > LinkedIn",
            )
        )
        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="source",
                target="LinkedIn",
                candidate="Internet - LinkedIn",
            ),
            0,
        )

    def test_workday_builds_direct_manual_endpoint_for_concrete_job_url(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._direct_manual_apply_url(
                "https://copart.wd12.myworkdayjobs.com/Copart/job/Dallas-TX/Data-Engineering-Intern_JR110075"
            ),
            "https://copart.wd12.myworkdayjobs.com/Copart/job/Dallas-TX/Data-Engineering-Intern_JR110075/apply/applyManually",
        )
        self.assertEqual(adapter._direct_manual_apply_url("https://example.com/job/1"), "")

    def test_workday_state_listbox_prefers_full_state_name_over_partial_country_match(self) -> None:
        adapter = WorkdayAdapter()

        self.assertGreater(
            adapter._listbox_option_match_score(
                field_name="countryRegion",
                target="CA",
                candidate="California",
            ),
            adapter._listbox_option_match_score(
                field_name="countryRegion",
                target="CA",
                candidate="Canada (+1)",
            ),
        )
        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="countryRegion",
                current_value="California",
                desired_value="CA",
            )
        )

    def test_workday_phone_prompt_prefers_selected_country_for_shared_code(self) -> None:
        adapter = WorkdayAdapter()

        self.assertGreater(
            adapter._prompt_option_match_score(
                field_name="phoneNumber--countryPhoneCode",
                target="+1",
                candidate="United States of America (+1)",
                selected_country="United States of America",
            ),
            adapter._prompt_option_match_score(
                field_name="phoneNumber--countryPhoneCode",
                target="+1",
                candidate="Canada (+1)",
                selected_country="United States of America",
            ),
        )

    def test_workday_country_is_filled_before_phone_country_code(self) -> None:
        adapter = WorkdayAdapter()
        fields = [
            {"field_name": "phoneNumber--countryPhoneCode"},
            {"field_name": "source--source"},
            {"field_name": "countryRegion"},
            {"field_name": "country"},
        ]

        ordered = sorted(fields, key=adapter._field_fill_priority)

        self.assertEqual(ordered[0]["field_name"], "country")
        self.assertLess(
            ordered.index({"field_name": "countryRegion"}),
            ordered.index({"field_name": "phoneNumber--countryPhoneCode"}),
        )

    def test_answer_resolver_classifies_supported_intents(self) -> None:
        resolver = self._resolver()
        self.assertEqual(
            resolver.classify_intent(question_text="Please provide your consent for the storage, processing, and use of your data for employment.*"),
            "consent_required",
        )
        self.assertEqual(
            resolver.classify_intent(question_text="What is your current location?"),
            "current_location",
        )
        self.assertEqual(
            resolver.classify_intent(question_text="Are you currently authorized to work in the United States?"),
            "work_auth_us",
        )
        self.assertEqual(
            resolver.classify_intent(question_text="Are you currently eligible to legally work in the United States?"),
            "work_auth_us",
        )
        self.assertEqual(
            resolver.classify_intent(question_text="Are you legally eligible to work in the U.S.?"),
            "work_auth_us",
        )
        self.assertEqual(
            resolver.classify_intent(question_text="Are you able to work onsite in one of our offices, five days a week?"),
            "on_site_acknowledgement",
        )

    def test_answer_resolver_exposes_capability_matrix_rows(self) -> None:
        resolver = self._resolver()
        capability = resolver.capability_for_field(
            portal="linkedin",
            question_text="Please provide your consent for the storage, processing, and use of your data for employment.*",
            field_type="checkbox-group",
        )
        self.assertIsNotNone(capability)
        self.assertEqual(capability.submit_policy, "safe_autofill_if_single_option")

        capability = resolver.capability_for_field(
            portal="greenhouse",
            question_text="Are you currently authorized to work in the United States?",
            field_type="radio-group",
        )
        self.assertIsNotNone(capability)
        self.assertEqual(capability.resolver_mode, "structured_boolean_yes_no")

    def test_answer_resolver_resolves_via_capability_matrix(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve_for_portal(
            portal="workday",
            question_text="Yes, I have read and consent to the terms and conditions*",
            field_name="acceptTermsAndAgreements",
            field_type="checkbox-group",
        )
        self.assertEqual(resolution.answer, "Yes")
        self.assertIn("capability:workday:consent_required", resolution.source)

        resolution = resolver.resolve_for_portal(
            portal="linkedin",
            question_text="Please provide your consent for the storage, processing, and use of your data for employment.*",
            field_type="checkbox-group",
        )
        self.assertEqual(resolution.answer, "Yes")
        self.assertIn("capability:linkedin:consent_required", resolution.source)

        resolution = resolver.resolve_for_portal(
            portal="greenhouse",
            question_text="Are you currently authorized to work in the United States?",
            field_type="radio-group",
        )
        self.assertEqual(resolution.answer, "Yes")
        self.assertIn("capability:greenhouse:work_auth_us", resolution.source)

    def test_answer_resolver_applies_global_us_work_authorization_policy(self) -> None:
        resolver = self._resolver()

        authorization = resolver.resolve_for_portal(
            portal="ashby",
            question_text="Are you authorized to work lawfully in the United States?",
            field_type="yes-no",
        )
        sponsorship = resolver.resolve_for_portal(
            portal="ashby",
            question_text="Will you now or in the future require sponsorship for employment in the United States?",
            field_type="yes-no",
        )
        sponsorship_mixed_phrasing = resolver.resolve_for_portal(
            portal="greenhouse",
            question_text="If working in the US, will you now, or in the future, require sponsorship for employment visa status (e.g., H-1B visa) to legally work in the US?",
            field_type="select",
        )

        self.assertEqual(authorization.answer, "Yes")
        self.assertEqual(authorization.source, "policy:work_authorization.us_authorized")
        self.assertEqual(sponsorship.answer, "No")
        self.assertEqual(sponsorship.source, "policy:work_authorization.no_sponsorship")
        self.assertEqual(sponsorship_mixed_phrasing.answer, "No")
        self.assertEqual(sponsorship_mixed_phrasing.source, "policy:work_authorization.no_sponsorship")

        anchor_days = resolver.resolve_for_portal(
            portal="ashby",
            question_text="Are you able to commit to working from one of our offices on Anchor Days each week?",
            field_type="yes-no",
        )
        self.assertEqual(anchor_days.answer, "Yes")
        self.assertIn("capability:ashby:on_site_acknowledgement", anchor_days.source)

    def test_answer_resolver_computes_education_fields(self) -> None:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        resolver = AnswerResolver(profile=profile, answers=answers)
        self.assertEqual(
            resolver.resolve(question_text="Degree*", field_name="degree--0").answer,
            "Bachelor's Degree",
        )
        self.assertEqual(
            resolver.resolve(question_text="Discipline*", field_name="discipline--0").answer,
            "Computer Science",
        )
        self.assertEqual(
            resolver.resolve(question_text="School or University*", field_type="prompt-input").answer,
            "Example University",
        )
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        profile.education.degree = "M.S."
        resolver = AnswerResolver(profile=profile, answers=answers)
        self.assertEqual(
            resolver.resolve(question_text="Degree*", field_name="degree--0").answer,
            "Master's Degree",
        )
        self.assertEqual(
            resolver.resolve(question_text="Highest Level of Education Obtained *").answer,
            "Master's Degree",
        )
        self.assertEqual(
            resolver.resolve(question_text="Start date year*", field_name="start-year--0").answer,
            "2025",
        )
        self.assertEqual(
            resolver.resolve(question_text="End date year*", field_name="end-year--0").answer,
            "2027",
        )
        self.assertEqual(
            resolver.resolve(question_text="End date month*", field_name="end-month--0").answer,
            "May",
        )
        self.assertEqual(
            resolver.resolve(
                question_text=(
                    "Are you currently, or have you previously been employed by The Home Depot, "
                    "or any of our subsidiaries? For a complete listing of subsidiaries, please click here.*"
                ),
                field_type="listbox-button",
            ).answer,
            "No",
        )
        self.assertEqual(
            resolver.resolve(question_text="What is your current location?").answer,
            "New York, NY",
        )
        self.assertEqual(
            resolver.resolve(
                question_text=(
                    "Are you currently pursuing a bachelor’s or master’s degree in with an "
                    "anticipated graduation date of June 2028 or earlier?*"
                ),
                field_type="select-one",
            ).answer,
            "Yes",
        )
        self.assertEqual(
            resolver.resolve(
                question_text=(
                    "As part of the application process, you must confirm that the personal details "
                    "(e.g. name) entered in your application form match those in your identification "
                    "(ID) documents (e.g. passport). Are you happy to continue with your application*"
                ),
                field_type="listbox-button",
            ).answer,
            "Yes",
        )

    def test_answer_resolver_does_not_map_course_credit_prompt_to_school_name(self) -> None:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        answers.question_overrides.append(
            type(answers.question_overrides[0])(
                match_type="contains",
                pattern="are you seeking course credit for this internship",
                answer="No, I am not seeking course credit for this internship.",
            )
        )
        resolver = AnswerResolver(profile=profile, answers=answers)

        resolution = resolver.resolve(
            question_text=(
                "Are you seeking course credit for this internship, and if so, please list any "
                "requirements your school has in terms of hours, supervision, projects, etc.*"
            ),
            field_name="question_17156310008",
            field_type="text",
        )

        self.assertEqual(resolution.answer, "No, I am not seeking course credit for this internship.")
        self.assertEqual(resolution.source, "override:contains")

    def test_answer_resolver_computes_professional_experience_fields(self) -> None:
        resolver = self._resolver()
        self.assertEqual(
            resolver.resolve(question_text="professional experience Employer", field_name="employer", field_type="text").answer,
            "Example Co",
        )
        self.assertEqual(
            resolver.resolve(question_text="professional experience Title", field_name="title", field_type="text").answer,
            "Research Intern",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="professional experience Start Date (Month / Day / Year)",
                field_name="exp-start-month",
                field_type="select-month",
            ).answer,
            "January",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="professional experience Start Date (Month / Day / Year)",
                field_name="-1_PersonProfileFields.rcf3214_Year",
                field_type="text",
            ).answer,
            "2024",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="professional experience Country*",
                field_name="country",
                field_type="select-one",
            ).answer,
            "United States",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="professional experience State/Province*",
                field_name="state",
                field_type="select-one",
            ).answer,
            "New York",
        )
        self.assertEqual(
            resolver.resolve(question_text="Reason for Leaving", field_name="reason", field_type="text").answer,
            "Current role",
        )

    def test_answer_resolver_computes_icims_candidate_question_fields(self) -> None:
        resolver = self._resolver()
        self.assertEqual(
            resolver.resolve(
                question_text="Are you legally authorized to work in the United States?",
                field_name="work_auth",
                field_type="select-one",
            ).answer,
            "Yes",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Will you now, or in the future, require Medpace Inc. to commence ('sponsor') an immigration application in order to employ you?",
                field_name="sponsorship",
                field_type="select-one",
            ).answer,
            "No, I hold a current US Work Visa",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Please indicate your current type of US Work Visa.",
                field_name="visa_type",
                field_type="select-one",
            ).answer,
            "F-1 OPT",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="Please list the expiration date of your current US Work Visa (DD/MM/YYYY). Mark N/A if not applicable.",
                field_name="visa_expiration",
                field_type="text",
            ).answer,
            "01/05/2027",
        )
        self.assertEqual(
            resolver.resolve(
                question_text="What is/was your undergraduate GPA on a 4.0 scale?",
                field_name="undergrad_gpa",
                field_type="select-one",
            ).answer,
            "3.9",
        )
        # Test password resolution via default_account_password
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        pwd_resolver = AnswerResolver(profile=profile, answers=answers, default_account_password="SecretArgPass123!")
        self.assertEqual(
            pwd_resolver.resolve(
                question_text="Password",
                field_name="PersonProfileFields.Password",
                field_type="password",
            ).answer,
            "SecretArgPass123!",
        )
        self.assertEqual(
            pwd_resolver.resolve(
                question_text="Confirm Password",
                field_name="Password_Confirm",
                field_type="password",
            ).answer,
            "SecretArgPass123!",
        )
        # Test password resolution via field_defaults
        answers.field_defaults["account_password"] = "FieldDefaultPass123!"
        field_pwd_resolver = AnswerResolver(profile=profile, answers=answers)
        self.assertEqual(
            field_pwd_resolver.resolve(
                question_text="Password",
                field_name="PersonProfileFields.Password",
                field_type="password",
            ).answer,
            "FieldDefaultPass123!",
        )
        # Test password resolution via environment variable
        env_answers = ApplicationAnswers(question_overrides=[], field_defaults={})
        env_resolver = AnswerResolver(profile=profile, answers=env_answers)
        with patch.dict(os.environ, {"JOB_HUNTER_APPLY_DEFAULT_ACCOUNT_PASSWORD": "EnvDefaultPass123!"}):
            self.assertEqual(
                env_resolver.resolve(
                    question_text="Password",
                    field_name="PersonProfileFields.Password",
                    field_type="password",
                ).answer,
                "EnvDefaultPass123!",
            )

    def test_submit_refuses_non_pass_without_force(self) -> None:
        service = self._service(FakePage(url="https://boards.greenhouse.io/acme/jobs/1", easy_apply=False))
        with self.assertRaises(RuntimeError):
            service.submit_job(job_id=2, profile_name="default", force=False)

    def test_missing_tailoring_artifact_triggers_generation(self) -> None:
        service = self._service(
            FakePage(
                url="https://www.linkedin.com/jobs/view/1",
                fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
                confirmation={"message": "Submitted"},
            )
        )
        run = service.submit_job(job_id=1, profile_name="default", force=False)
        artifact = self.store.find_latest_tailoring_artifact(job_id=1, profile_name="default")
        self.assertIsNotNone(artifact)
        self.assertEqual(run.status, "submitted")

    def test_force_allows_non_pass_jobs(self) -> None:
        service = self._service(
            FakePage(
                url="https://boards.greenhouse.io/acme/jobs/1",
                fields=[{"field_name": "identity.full_name", "question_text": "Full name", "field_type": "text", "required": True}],
                confirmation={"message": "Submitted"},
                easy_apply=False,
            )
        )
        run = service.submit_job(job_id=2, profile_name="default", force=True)
        self.assertEqual(run.status, "submitted")

    def test_duplicate_submitted_run_is_skipped_unless_forced(self) -> None:
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
            confirmation={"message": "Submitted"},
        )
        service = self._service(page)
        first = service.submit_job(job_id=1, profile_name="default", force=False)
        second = service.submit_job(job_id=1, profile_name="default", force=False)
        third = service.submit_job(job_id=1, profile_name="default", force=True)
        self.assertEqual(first.status, "submitted")
        self.assertEqual(second.status, "skipped")
        self.assertEqual(third.status, "submitted")

    def test_linkedin_adapter_uploads_and_confirms(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[
                {"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True},
                {"field_name": "resume", "question_text": "Resume", "field_type": "file", "required": True},
                {"field_name": "cover_letter", "question_text": "Cover Letter", "field_type": "file", "required": True},
            ],
            confirmation={"message": "Application submitted"},
        )
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(result.status, "submitted")
        self.assertTrue(page.submitted)
        self.assertIn("resume", page.values)

    def test_linkedin_adapter_handles_required_consent_checkbox_group(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[
                {
                    "field_name": "consent",
                    "question_text": "Please provide your consent for the storage, processing, and use of your data for employment.*",
                    "field_type": "checkbox-group",
                    "required": True,
                    "current_value": "",
                    "options": [
                        {
                            "selector": "#consent-retain",
                            "text": "Traackr has my consent to retain my data for the purpose of considering me for employment.",
                        }
                    ],
                }
            ],
            confirmation={"message": "Application submitted"},
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["consent"], "Yes")

    def test_linkedin_adapter_blocks_on_unknown_required_question(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "favorite_snack", "question_text": "Favorite snack", "field_type": "text", "required": True}],
            confirmation={},
        )
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "missing_required_answer")

    def test_linkedin_adapter_extracts_wrapped_external_apply_url(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakePage(url="https://www.linkedin.com/jobs/view/1", easy_apply=False)
        page.external_url = (
            "https://www.linkedin.com/safety/go/?url="
            "https%3A%2F%2Fjob-boards%2Egreenhouse%2Eio%2Fpodium81%2Fjobs%2F7939921%3Fgh_src%3D8b0de3d81"
            "&urlhash=abc&mt=xyz&isSdui=true"
        )
        self.assertEqual(
            adapter.extract_external_apply_url(page),
            "https://job-boards.greenhouse.io/podium81/jobs/7939921?gh_src=8b0de3d81",
        )

    def test_linkedin_adapter_extracts_external_apply_url_from_apply_button_popup(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakeInteractiveLinkedInPage(
            external_target_url="https://job-boards.greenhouse.io/neuralink/jobs/12345"
        )

        result = adapter.extract_external_apply_url(page)

        self.assertEqual(result, "https://job-boards.greenhouse.io/neuralink/jobs/12345")

    def test_linkedin_adapter_detects_closed_job_and_blocks_with_job_closed(self) -> None:
        adapter = LinkedInEasyApplyAdapter()
        page = FakePage(url="https://www.linkedin.com/jobs/view/1", easy_apply=False)
        page._content = "<html><body><h1>Data Engineer</h1><p>Not currently accepting applications</p></body></html>"

        self.assertTrue(adapter.is_job_closed(page))
        self.assertEqual(adapter.extract_external_apply_url(page), "")

        service = self._service(page)
        job = self.store.get_job_for_application(1)
        with self.assertRaises(UnsupportedApplyTargetError) as ctx:
            service._resolve_adapter(job, page, page.url)
        self.assertEqual(ctx.exception.blocker_reason, "job_closed")

    def test_greenhouse_adapter_handles_common_fields_and_confirmation(self) -> None:
        adapter = GreenhouseAdapter()
        page = FakePage(
            url="https://boards.greenhouse.io/acme/jobs/1",
            fields=[
                {"field_name": "identity.full_name", "question_text": "Full name", "field_type": "text", "required": True},
                {"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True},
                {"field_name": "resume", "question_text": "Resume", "field_type": "file", "required": True},
            ],
            confirmation={"application_id": "gh-123"},
            easy_apply=False,
        )
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.confirmation_payload["application_id"], "gh-123")

    def test_ashby_adapter_fills_standard_fields_uploads_tailored_resume_and_confirms(self) -> None:
        adapter = AshbyAdapter()
        page = FakePage(
            url="https://jobs.ashbyhq.com/serval/job-id/application",
            fields=[
                {"field_name": "_systemfield_name", "question_text": "Name", "field_type": "text", "required": True},
                {"field_name": "_systemfield_email", "question_text": "Email", "field_type": "text", "required": True},
                {"field_name": "_systemfield_resume", "question_text": "Resume", "field_type": "file", "required": True},
                {"field_name": "linkedin", "question_text": "LinkedIn", "field_type": "text", "required": True},
                {
                    "field_name": "onsite",
                    "question_text": "Are you able and willing to work from our San Francisco HQ 5 days a week (or relocate if needed)?",
                    "field_type": "yes-no",
                    "required": True,
                    "current_value": "",
                },
            ],
            confirmation={"application_id": "ashby-123"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
            ashby=True,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertTrue(adapter.is_ashby_target(page.url, page=page))
        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["_systemfield_name"], "Ada Lovelace")
        self.assertEqual(page.values["_systemfield_email"], "ada@example.com")
        self.assertEqual(page.values["_systemfield_resume"], self._adapter_context().resume_pdf_path)
        self.assertEqual(page.values["linkedin"], "https://linkedin.com/in/ada")
        self.assertEqual(page.values["onsite"], "Yes")
        self.assertTrue(page.submitted)

    def test_ashby_adapter_blocks_on_unanswered_required_long_form_prompt(self) -> None:
        adapter = AshbyAdapter()
        page = FakePage(
            url="https://jobs.ashbyhq.com/serval/job-id/application",
            fields=[
                {
                    "field_name": "technical_areas",
                    "question_text": "What are your strongest programming languages and technical areas?",
                    "field_type": "textarea",
                    "required": True,
                    "current_value": "",
                }
            ],
            easy_apply=False,
            greenhouse=False,
            icims=False,
            ashby=True,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "missing_required_answer")
        self.assertFalse(page.submitted)

    def test_ashby_adapter_normalizes_native_option_group_labels(self) -> None:
        adapter = AshbyAdapter()

        self.assertEqual(
            adapter._matching_option_labels(["He/Him", "She/Her"], "He, him, his", multiple=False),
            ["He/Him"],
        )
        self.assertEqual(
            adapter._matching_option_labels(
                ["New York, NY", "San Francisco, CA"],
                "New York, NY || San Francisco, CA",
                multiple=True,
            ),
            ["New York, NY", "San Francisco, CA"],
        )
        self.assertEqual(
            adapter._matching_option_labels(
                ["Los Angeles, California, United States"],
                "Los Angeles, CA",
                multiple=False,
            ),
            ["Los Angeles, California, United States"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["F-1", "H-1B", "None"], "No", multiple=False),
            ["None"],
        )
        self.assertEqual(adapter._matching_option_labels(["Yes", "No"], "Maybe", multiple=False), [])

    def test_ashby_adapter_detects_unsatisfied_invisible_recaptcha_after_submit(self) -> None:
        adapter = AshbyAdapter()

        class RecaptchaPage:
            def locator(self, selector: str):
                self.selector = selector

                class Locator:
                    def evaluate_all(self, script: str) -> bool:
                        return True

                return Locator()

        page = RecaptchaPage()
        self.assertTrue(adapter._has_unsatisfied_invisible_recaptcha(page))
        self.assertEqual(page.selector, "textarea.g-recaptcha-response")

    def test_ashby_adapter_identifies_submission_spam_rejection(self) -> None:
        adapter = AshbyAdapter()
        page = FakePage(
            url="https://jobs.ashbyhq.com/serval/job-id/application",
            confirmation={},
            easy_apply=False,
            greenhouse=False,
            icims=False,
            ashby=True,
        )
        page._content = "We couldn't submit your application. Your application submission was flagged as possible spam."

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "submission_flagged")
        self.assertTrue(page.submitted)

    def test_ashby_adapter_extracts_underlying_apply_url_from_portal_page_link(self) -> None:
        adapter = AshbyAdapter()

        class _AnchorLocator:
            def __init__(self, href: str) -> None:
                self._href = href

            @property
            def first(self):
                return self

            def count(self) -> int:
                return 1 if self._href else 0

            def get_attribute(self, name: str) -> str:
                return self._href if name == "href" else ""

        class _PortalPage:
            url = "https://careers.example.com?ashby_jid=c097505b-0a28-4a33-a917-268f463641e8&utm_source=test"

            def locator(self, selector: str):
                if "c097505b-0a28-4a33-a917-268f463641e8" in selector:
                    return _AnchorLocator("https://jobs.ashbyhq.com/example/c097505b-0a28-4a33-a917-268f463641e8")
                return _AnchorLocator("")

        self.assertEqual(
            adapter.extract_underlying_apply_url(_PortalPage()),
            "https://jobs.ashbyhq.com/example/c097505b-0a28-4a33-a917-268f463641e8",
        )

    def test_phenom_adapter_fills_required_fields_uploads_artifacts_and_confirms(self) -> None:
        adapter = PhenomAdapter()
        page = FakePage(
            url=(
                "https://careers.example.com/apply?jobSeqNo=EXTERNAL123&"
                "step=1&stepname=personalInformation"
            ),
            fields=[
                {"field_name": "first_name", "question_text": "First Name", "field_type": "text", "required": True},
                {"field_name": "last_name", "question_text": "Last Name", "field_type": "text", "required": True},
                {"field_name": "email", "question_text": "Email", "field_type": "text", "required": True},
                {"field_name": "resume", "question_text": "Resume", "field_type": "file", "required": True},
                {"field_name": "cover_letter", "question_text": "Cover Letter", "field_type": "file", "required": True},
                {
                    "field_name": "work_auth",
                    "question_text": "Are you legally authorized to work in the United States?",
                    "field_type": "radio-group",
                    "required": True,
                    "current_value": "",
                    "options": [{"selector": "#work-auth-yes", "label": "Yes"}, {"selector": "#work-auth-no", "label": "No"}],
                },
            ],
            confirmation={"application_id": "phenom-123"},
            easy_apply=False,
            greenhouse=False,
            phenom=True,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertTrue(adapter.is_phenom_target(page.url, page=page))
        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.confirmation_payload["application_id"], "phenom-123")
        self.assertEqual(page.values["first_name"], "Ada")
        self.assertEqual(page.values["last_name"], "Lovelace")
        self.assertEqual(page.values["resume"], self._adapter_context().resume_pdf_path)
        self.assertEqual(page.values["cover_letter"], self._adapter_context().cover_letter_pdf_path)
        self.assertEqual(page.values["work_auth"], "Yes")
        self.assertTrue(page.submitted)

    def test_phenom_adapter_blocks_on_required_unknown_question(self) -> None:
        adapter = PhenomAdapter()
        page = FakePage(
            url="https://careers.example.com/apply?jobSeqNo=EXTERNAL123&stepname=personalInformation",
            fields=[
                {
                    "field_name": "freeform_essay",
                    "question_text": "Describe your experience running an international division.",
                    "field_type": "text",
                    "required": True,
                    "current_value": "",
                }
            ],
            easy_apply=False,
            greenhouse=False,
            phenom=True,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "missing_required_answer")
        self.assertFalse(page.submitted)

    def test_phenom_adapter_advances_before_known_final_submit(self) -> None:
        class Button:
            def __init__(self, page, action: str, available: bool) -> None:
                self.page = page
                self.action = action
                self.available = available
                self.last = self

            def count(self) -> int:
                return 1 if self.available else 0

            def click(self) -> None:
                self.page.stage += 1

        class MultiStepPage:
            url = "https://careers.example.com/apply?jobSeqNo=EXTERNAL123&step=1&stepname=personalInformation"

            def __init__(self) -> None:
                self.stage = 0
                self.values: dict[str, str] = {}

            def extract_fields(self):
                if self.stage == 0:
                    return [{"field_name": "first_name", "question_text": "First Name", "field_type": "text", "required": True}]
                if self.stage == 1:
                    return [{"field_name": "resume", "question_text": "Resume", "field_type": "file", "required": True}]
                return []

            def set_field(self, field, value: str) -> None:
                self.values[field["field_name"]] = value

            def extract_confirmation(self):
                return {"message": "Application submitted"} if self.stage == 2 else {}

            def content(self) -> str:
                return ""

            def get_by_role(self, role: str, *, name: str, exact: bool):
                _ = role, exact
                available = (self.stage == 0 and name == "Next") or (self.stage == 1 and name == "Submit Application")
                return Button(self, name, available)

            def wait_for_timeout(self, milliseconds: int) -> None:
                _ = milliseconds

        page = MultiStepPage()
        result = PhenomAdapter().submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["first_name"], "Ada")
        self.assertEqual(page.values["resume"], self._adapter_context().resume_pdf_path)
        self.assertTrue(any(step.step_key.startswith("phenom:next:") for step in result.steps))

    def test_application_service_dispatches_ashby_target(self) -> None:
        page = FakePage(
            url="https://jobs.ashbyhq.com/Serval/d7fb089c-db8a-4877-a5f3-73a09e67f54b",
            easy_apply=False,
            greenhouse=False,
            icims=False,
            ashby=True,
        )
        service = self._service(page)
        job = self.store.get_job_for_application(1)

        adapter_name, adapter, target_url = service._resolve_adapter(job, page, page.url)

        self.assertEqual(adapter_name, "ashby")
        self.assertIsInstance(adapter, AshbyAdapter)
        self.assertEqual(target_url, page.url)

    def test_application_service_dispatches_phenom_target(self) -> None:
        page = FakePage(
            url="https://careers.crowe.com/apply?jobSeqNo=CROCROUSR51782EXTERNALENUS&step=1&stepname=personalInformation",
            easy_apply=False,
            greenhouse=False,
            phenom=True,
        )
        service = self._service(page)
        job = self.store.get_job_for_application(1)

        adapter_name, adapter, target_url = service._resolve_adapter(job, page, page.url)

        self.assertEqual(adapter_name, "phenom")
        self.assertIsInstance(adapter, PhenomAdapter)
        self.assertEqual(target_url, page.url)

    def test_application_service_routes_phenom_apply_url_to_underlying_workday_adapter(self) -> None:
        page = FakePage(
            url="https://careers.crowe.com/job/CROCROUSR51782EXTERNALENUS/AI-Engineering-Intern",
            easy_apply=False,
            greenhouse=False,
            phenom=True,
        )
        page._content = (
            '{"applyUrl":"https://crowe.wd12.myworkdayjobs.com/External_Careers/'
            'job/Chicago-IL-USA/AI-Engineering-Intern_R-51782/apply"}'
        )
        service = self._service(page)
        job = self.store.get_job_for_application(1)

        adapter_name, adapter, target_url = service._resolve_adapter(job, page, page.url)

        self.assertEqual(adapter_name, "workday")
        self.assertIsInstance(adapter, WorkdayAdapter)
        self.assertEqual(target_url, page.url)

    def test_greenhouse_adapter_blocks_unknown_required_uploads(self) -> None:
        adapter = GreenhouseAdapter()
        page = FakePage(
            url="https://boards.greenhouse.io/acme/jobs/1",
            fields=[
                {
                    "field_name": "question_transcript",
                    "question_text": "Upload an unofficial undergraduate transcript",
                    "field_type": "file",
                    "required": True,
                }
            ],
            easy_apply=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "unsupported_required_document")
        self.assertFalse(page.submitted)

    def test_greenhouse_adapter_uses_configured_transcript_upload(self) -> None:
        adapter = GreenhouseAdapter()
        page = FakePage(
            url="https://boards.greenhouse.io/acme/jobs/1",
            fields=[
                {
                    "field_name": "question_transcript",
                    "question_text": "Upload an unofficial undergraduate transcript",
                    "field_type": "file",
                    "required": True,
                }
            ],
            confirmation={"application_id": "gh-transcript"},
            easy_apply=False,
        )
        context = self._adapter_context()
        context.transcript_path = "/tmp/transcript.pdf"

        result = adapter.submit(page=page, resolver=self._resolver(), context=context)

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["question_transcript"], "/tmp/transcript.pdf")

    def test_greenhouse_select_value_matching_handles_expected_graduation_dates(self) -> None:
        self.assertTrue(GreenhouseAdapter._select_values_match(expected="2027-05", actual="May 2027"))
        self.assertTrue(GreenhouseAdapter._select_values_match(expected="2027-05", actual="Spring 2027"))
        self.assertTrue(GreenhouseAdapter._select_values_match(expected="Computer Science", actual="Computer Science"))
        self.assertTrue(GreenhouseAdapter._select_values_match(expected="Master's Degree", actual="Master of Science"))
        self.assertTrue(GreenhouseAdapter._select_values_match(expected="Computer Science", actual="CS - Computer Science"))
        self.assertIn(
            GreenhouseAdapter._normalize_select_value("LinkedIn"),
            GreenhouseAdapter._normalize_select_value("Job Board (e.g., Indeed, Glassdoor, LinkedIn)"),
        )
        self.assertTrue(
            GreenhouseAdapter._select_values_match(
                expected="Yes",
                actual="Yes, I am legally authorized to work in the country where this role is based",
            )
        )
        self.assertTrue(
            GreenhouseAdapter._select_values_match(
                expected="No",
                actual="No, I do not require visa sponsorship",
            )
        )
        self.assertTrue(
            GreenhouseAdapter._select_values_match(
                expected="He, him, his",
                actual="He/Him",
            )
        )
        self.assertTrue(
            GreenhouseAdapter._select_values_match(
                expected="I agree",
                actual="Yes, I agree to the Privacy Policy",
                allow_acknowledgement_equivalence=True,
            )
        )
        self.assertTrue(
            GreenhouseAdapter._select_values_match(
                expected="Yes",
                actual="I will read the arbitration agreement below.",
                allow_acknowledgement_equivalence=True,
            )
        )
        self.assertFalse(
            GreenhouseAdapter._select_values_match(
                expected="I agree",
                actual="Yes, I agree to the Privacy Policy",
            )
        )
        self.assertFalse(GreenhouseAdapter._select_values_match(expected="2027-05", actual="June 2027"))
        self.assertTrue(GreenhouseAdapter._country_option_matches(expected="United States", actual="United States +1"))
        self.assertEqual(GreenhouseAdapter._select_search_value("2027-05"), "Spring 2027")
        self.assertEqual(GreenhouseAdapter._select_search_value("2027-10"), "Fall 2027")
        self.assertEqual(GreenhouseAdapter._select_search_values("2027-05"), ("Spring 2027", "2027"))
        self.assertEqual(GreenhouseAdapter._select_search_values("He, him, his"), ("He, him, his", "He/Him"))
        self.assertEqual(GreenhouseAdapter._select_search_values("Master's Degree"), ("Master's Degree", "Master"))
        self.assertEqual(GreenhouseAdapter._select_search_values("I agree"), ("I agree", "Agree", "Accept", "Yes"))

    def test_greenhouse_checkbox_group_matches_no_prefixed_option(self) -> None:
        checked: list[str] = []

        class OptLocator:
            def __init__(self, sel: str) -> None:
                self.sel = sel

            def check(self, force: bool = False, timeout: int = 0) -> None:
                checked.append(self.sel)

        class Page:
            def locator(self, selector: str):
                return OptLocator(selector)

            def wait_for_timeout(self, ms: int) -> None:
                return None

        adapter = GreenhouseAdapter()
        adapter._set_field(
            Page(),
            {
                "field_name": "question_9312647005[]",
                "field_type": "checkbox-group",
                "options": [
                    {"label": "Yes, I currently live in the Cincinnati metropolitan area", "selector": "#opt1"},
                    {"label": "No, I would need to relocate to the area for this internship.", "selector": "#opt2"},
                ],
            },
            "No",
        )
        self.assertEqual(checked, ["#opt2"])

    def test_handshake_adapter_uploads_documents_and_confirms(self) -> None:
        adapter = HandshakeAdapter()
        page = FakePage(
            url="https://app.joinhandshake.com/jobs/111",
            confirmation={"application_id": "hs-123"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.confirmation_payload["application_id"], "hs-123")
        self.assertEqual(page.values["file:attach_your_resume_input"], self._adapter_context().resume_pdf_path)
        self.assertEqual(page.values["file:attach_your_cover_letter_input"], self._adapter_context().cover_letter_pdf_path)
        self.assertTrue(page.submitted)

    def test_handshake_adapter_skips_optional_cover_letter_when_section_missing(self) -> None:
        adapter = HandshakeAdapter()

        class NoCoverLetterPage(FakePage):
            def document_file_inputs(self, section_name: str) -> list[str]:
                if "cover" in section_name.lower():
                    return []
                return super().document_file_inputs(section_name)

        page = NoCoverLetterPage(
            url="https://app.joinhandshake.com/jobs/111",
            confirmation={"application_id": "hs-123"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.confirmation_payload["application_id"], "hs-123")
        self.assertEqual(page.values["file:attach_your_resume_input"], self._adapter_context().resume_pdf_path)
        self.assertNotIn("file:attach_your_cover_letter_input", page.values)
        self.assertTrue(page.submitted)

    def test_handshake_adapter_recognizes_native_post_submit_job_page(self) -> None:
        adapter = HandshakeAdapter()

        class HandshakeSubmittedPage(FakePage):
            def content(self) -> str:
                return (
                    "Applied on July 10, 2026 "
                    "Withdraw application "
                    "Application submitted!"
                )

        page = HandshakeSubmittedPage(
            url="https://app.joinhandshake.com/jobs/111",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.confirmation_payload["source"], "handshake")

    def test_workday_sign_in_targets_foreground_dialog_not_background_create_account_form(self) -> None:
        class Locator:
            def __init__(self, *, children=None, count=1) -> None:
                self.children = children or {}
                self._count = count
                self.values: list[str] = []
                self.clicked = False
                self.evaluated: list[str] = []

            @property
            def first(self):
                return self

            def locator(self, selector: str):
                return self.children.get(selector, Locator(count=0))

            def count(self) -> int:
                return self._count

            def fill(self, value: str) -> None:
                self.values.append(value)

            def click(self, **_kwargs) -> None:
                self.clicked = True

            def evaluate(self, script: str) -> None:
                self.evaluated.append(script)

        dialog_email = Locator()
        dialog_password = Locator()
        dialog_submit = Locator()
        dialog_form = Locator()
        dialog = Locator(
            children={
                'input[data-automation-id="email"]:visible': dialog_email,
                'input[data-automation-id="password"]:visible': dialog_password,
                '[data-automation-id="click_filter"]:visible': dialog_submit,
                'button[data-automation-id="signInSubmitButton"]:visible': Locator(count=0),
                'form[data-automation-id="signInFormo"]:visible': dialog_form,
            }
        )
        background_submit = Locator()

        class SignInPage:
            url = "https://tenant.wd1.myworkdayjobs.com/en-US/Careers/login"

            def locator(self, selector: str):
                if selector == '[data-automation-id="popUpDialog"]:visible':
                    return dialog
                if selector == '[data-automation-id="click_filter"]:visible':
                    return background_submit
                return Locator(count=0)

            def wait_for_timeout(self, _milliseconds: int) -> None:
                return None

        context = self._adapter_context()
        context.profile.workday_credentials.append(
            WorkdayCredential(host="tenant.wd1.myworkdayjobs.com", email="ada@example.com", password="test-password")
        )

        signed_in = WorkdayAdapter()._sign_in_to_candidate_account(page=SignInPage(), context=context)

        self.assertTrue(signed_in)
        self.assertEqual(dialog_email.values, ["ada@example.com"])
        self.assertEqual(dialog_password.values, ["test-password"])
        self.assertEqual(dialog_form.evaluated, [])
        self.assertTrue(dialog_submit.clicked)
        self.assertFalse(background_submit.clicked)

    def test_greenhouse_adapter_handles_required_choice_groups(self) -> None:
        adapter = GreenhouseAdapter()
        page = FakePage(
            url="https://boards.greenhouse.io/acme/jobs/1",
            fields=[
                {
                    "field_name": "work_auth",
                    "question_text": "Are you currently authorized to work in the United States?",
                    "field_type": "radio-group",
                    "required": True,
                    "current_value": "",
                    "options": [{"selector": "#work-auth-yes", "label": "Yes"}, {"selector": "#work-auth-no", "label": "No"}],
                },
                {
                    "field_name": "onsite",
                    "question_text": "I understand that this position requires me to work on-site.",
                    "field_type": "radio-group",
                    "required": True,
                    "current_value": "",
                    "options": [{"selector": "#onsite-yes", "label": "Yes"}, {"selector": "#onsite-no", "label": "No"}],
                },
                {
                    "field_name": "hear_about_us",
                    "question_text": "How did you hear about us?",
                    "field_type": "checkbox-group",
                    "required": True,
                    "current_value": "",
                    "options": [{"selector": "#hear-linkedin", "label": "LinkedIn"}, {"selector": "#hear-friend", "label": "Friend"}],
                },
            ],
            confirmation={"application_id": "gh-choices"},
            easy_apply=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["work_auth"], "Yes")
        self.assertEqual(page.values["onsite"], "Yes")
        self.assertEqual(page.values["hear_about_us"], "LinkedIn")

    def test_greenhouse_adapter_detects_grnh_shortlink_target(self) -> None:
        adapter = GreenhouseAdapter()
        self.assertTrue(adapter.is_greenhouse_target("https://grnh.se/73689a903us"))

    def test_greenhouse_adapter_blocks_on_login_wall(self) -> None:
        adapter = GreenhouseAdapter()
        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1", easy_apply=False)
        page._login_wall = True
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "login_wall")

    def test_icims_adapter_detects_target_and_blocks_on_captcha(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/login", easy_apply=False, greenhouse=False, icims=True)
        page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertTrue(adapter.is_icims_target(page.url, page=page))
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "captcha")
        self.assertEqual(result.blocker.details["provider"], "hcaptcha")
        self.assertIn("frame_texts", result.blocker.details)

    def test_icims_adapter_detects_enter_your_information_welcome_gate(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://careers-hrblock.icims.com/jobs/76907/login", easy_apply=False, greenhouse=False, icims=True)
        page._frame_texts = [
            "Login | Data Privacy Policy\nEnter Your Information\nEmail\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "captcha")
        self.assertEqual(result.blocker.details["provider"], "hcaptcha")

    def test_icims_candidate_profile_uses_artifact_uploads(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._fields = [
            {
                "field_name": "first_name",
                "question_text": "First Name",
                "field_type": "text",
                "required": True,
                "current_value": "",
            },
            {
                "field_name": "email",
                "question_text": "Email",
                "field_type": "text",
                "required": True,
                "current_value": "",
            },
        ]
        context = self._adapter_context()

        result = adapter.submit(page=page, resolver=self._resolver(), context=context)

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["file:resume_input"], context.resume_pdf_path)
        self.assertEqual(page.values["file:cover_letter_input"], context.cover_letter_pdf_path)
        self.assertEqual(page.values["first_name"], "Ada")
        self.assertEqual(page.values["email"], "ada@example.com")
        self.assertIn("Update Profile", page.clicked_buttons)

    def test_icims_candidate_profile_fills_password_and_masks_in_snapshots(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://careers-hrblock.icims.com/jobs/76907/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._fields = [
            {
                "field_name": "first_name",
                "question_text": "First Name",
                "field_type": "text",
                "required": True,
                "current_value": "",
            },
            {
                "field_name": "PersonProfileFields.Password",
                "question_text": "Password",
                "field_type": "password",
                "required": True,
                "current_value": "",
            },
            {
                "field_name": "Password_Confirm",
                "question_text": "Confirm Password",
                "field_type": "password",
                "required": False,
                "current_value": "",
            },
        ]
        context = self._adapter_context()
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        resolver = AnswerResolver(profile=profile, answers=answers, default_account_password="TestPassword123!")

        result = adapter.submit(page=page, resolver=resolver, context=context)

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["PersonProfileFields.Password"], "TestPassword123!")
        self.assertEqual(page.values["Password_Confirm"], "TestPassword123!")

        # Verify passwords are never leaked in plain-text into StepSnapshot
        password_steps = [s for s in result.steps if s.field_type == "password"]
        self.assertEqual(len(password_steps), 2)
        for step in password_steps:
            self.assertEqual(step.answer_value, "********")
            self.assertEqual(step.status, "completed")

    def test_icims_candidate_profile_blocks_when_password_unresolved(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://careers-hrblock.icims.com/jobs/76907/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._fields = [
            {
                "field_name": "PersonProfileFields.Password",
                "question_text": "Password",
                "field_type": "password",
                "required": True,
                "current_value": "",
            },
        ]
        context = self._adapter_context()
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        resolver = AnswerResolver(profile=profile, answers=answers, default_account_password=None)

        with patch.dict(os.environ, {"JOB_HUNTER_APPLY_DEFAULT_ACCOUNT_PASSWORD": ""}):
            result = adapter.submit(page=page, resolver=resolver, context=context)

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "account_setup_required")
        self.assertEqual(result.blocker.field_name, "PersonProfileFields.Password")

    def test_icims_professional_experience_name_based_controls_fill(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._fields = []
        page.professional_experience_controls = [
            {"selector": "#country", "field_name": "-1_PersonProfileFields.rcf3218", "field_type": "select-one", "question_text": "Country", "current_value": ""},
            {"selector": "#state", "field_name": "-1_PersonProfileFields.rcf3217", "field_type": "select-one", "question_text": "State/Province", "current_value": ""},
            {"selector": "#start-month", "field_name": "-1_PersonProfileFields.rcf3214_Month", "field_type": "select-month", "question_text": "Start Date (Month / Day / Year)", "current_value": ""},
            {"selector": "#start-day", "field_name": "-1_PersonProfileFields.rcf3214_Date", "field_type": "select-day", "question_text": "Start Date (Month / Day / Year)", "current_value": ""},
            {"selector": "#start-year", "field_name": "-1_PersonProfileFields.rcf3214_Year", "field_type": "text", "question_text": "Start Date (Month / Day / Year)", "current_value": ""},
            {"selector": "#contact", "field_name": "-1_PersonProfileFields.rcf3269", "field_type": "select-one", "question_text": "May We Contact", "current_value": ""},
        ]
        context = self._adapter_context()

        result = adapter.submit(page=page, resolver=self._resolver(), context=context)

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3218"], "United States")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3217"], "New York")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3214_Month"], "January")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3214_Date"], "1")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3214_Year"], "2024")
        self.assertEqual(page.values["-1_PersonProfileFields.rcf3269"], "No")

    def test_icims_professional_experience_dropdowns_create_manual_checkpoint(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._fields = []
        page.failed_field_names = {"-1_PersonProfileFields.rcf3218"}
        page.professional_experience_controls = [
            {"selector": "#country", "field_name": "-1_PersonProfileFields.rcf3218", "field_type": "select-one", "question_text": "Country", "current_value": ""},
        ]

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertIsNotNone(result.blocker)
        self.assertEqual(result.blocker.reason, "manual_checkpoint_required")
        self.assertEqual(result.blocker.details["checkpoint"], "professional_experience_dropdowns")

    def test_icims_set_select_falls_back_to_dom_selection(self) -> None:
        adapter = ICIMSAdapter()
        locator = FakeSelectLocator(
            options=[
                {"index": 0, "value": "", "label": "Please select"},
                {"index": 1, "value": "US", "label": "United States"},
            ],
            fail_select_option=True,
        )

        result = adapter._set_select(locator, "United States")

        self.assertTrue(result)
        self.assertEqual(locator.selected_value, "US")
        self.assertGreaterEqual(locator.events_dispatched, 1)

    def test_icims_candidate_profile_is_not_misclassified_as_login_wall(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page._frame_texts = ["Candidate Profile\nUpdate Profile\nResume"]
        page._fields = [
            {
                "field_name": "password",
                "question_text": "Password",
                "field_type": "password",
                "required": True,
                "current_value": "",
            }
        ]

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "account_setup_required")

    def test_icims_candidate_questions_submit_and_capture_confirmation(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/questions?global=1", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_questions = True
        page._frame_texts = ["Candidate Questions\nPlease answer the following questions\nSubmit"]
        page._fields = [
            {"field_name": "work_auth", "question_text": "Are you legally authorized to work in the United States?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "over_18", "question_text": "Are you over 18?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "employed_before", "question_text": "Have you previously been employed by Medpace?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "interviewed_before", "question_text": "Have you ever interviewed with Medpace?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "relatives", "question_text": "Do you have any relatives employed by Medpace?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "sponsorship", "question_text": "Will you now, or in the future, require Medpace Inc. to commence ('sponsor') an immigration application in order to employ you?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "visa_type", "question_text": "Please indicate your current type of US Work Visa.", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "visa_expiration", "question_text": "Please list the expiration date of your current US Work Visa (DD/MM/YYYY). Mark N/A if not applicable.", "field_type": "text", "required": True, "current_value": ""},
        ]

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["work_auth"], "Yes")
        self.assertEqual(page.values["over_18"], "Yes")
        self.assertEqual(page.values["sponsorship"], "No, I hold a current US Work Visa")
        self.assertEqual(page.values["visa_type"], "F-1 OPT")
        self.assertEqual(page.values["visa_expiration"], "01/05/2027")
        self.assertIn("Submit", page.clicked_buttons)

    def test_icims_candidate_profile_hands_off_to_candidate_questions(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/candidate", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_profile = True
        page.switch_to_questions_after_update = True
        page._fields = [
            {"field_name": "work_auth", "question_text": "Are you legally authorized to work in the United States?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "over_18", "question_text": "Are you over 18?", "field_type": "select-one", "required": True, "current_value": ""},
        ]

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertIn("Update Profile", page.clicked_buttons)
        self.assertIn("Submit", page.clicked_buttons)

    def test_icims_candidate_questions_hands_off_to_job_specific_questions(self) -> None:
        adapter = ICIMSAdapter()
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/questions?global=1", easy_apply=False, greenhouse=False, icims=True)
        page._candidate_questions = True
        page._question_stage_kind = "candidate"
        page._frame_texts = ["Candidate Questions\nPlease answer the following questions\nSubmit"]
        page._fields = [
            {"field_name": "work_auth", "question_text": "Are you legally authorized to work in the United States?", "field_type": "select-one", "required": True, "current_value": ""},
            {"field_name": "over_18", "question_text": "Are you over 18?", "field_type": "select-one", "required": True, "current_value": ""},
        ]

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["undergrad_gpa"], "3.9")
        self.assertGreaterEqual(page.clicked_buttons.count("Submit"), 2)

    def test_icims_extract_confirmation_matches_medpace_submission_banner(self) -> None:
        adapter = ICIMSAdapter()
        class BannerPage:
            url = "https://uscareers-medpace.icims.com/jobs/12767/job?mode=submit_apply"

            def frame_texts(self):
                return [
                    "Your application was submitted successfully. Thank you for applying.\n"
                    "You are currently submitted to this job."
                ]

        page = BannerPage()

        confirmation = adapter._extract_confirmation(page)

        self.assertIn("application submitted", confirmation["message"].lower())
        self.assertEqual(confirmation["source"], "icims")

    def test_icims_submit_short_circuits_on_confirmation_page(self) -> None:
        adapter = ICIMSAdapter()

        class BannerPage:
            url = "https://uscareers-medpace.icims.com/jobs/12767/job?mode=submit_apply"

            def frame_texts(self):
                return [
                    "Your application was submitted successfully. Thank you for applying.\n"
                    "You are currently submitted to this job."
                ]

        result = adapter.submit(page=BannerPage(), resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertIn("application submitted", result.confirmation_payload["message"].lower())

    def test_icims_extract_confirmation_uses_submit_apply_url_heuristic(self) -> None:
        adapter = ICIMSAdapter()

        class UrlOnlyPage:
            url = "https://uscareers-medpace.icims.com/jobs/12767/job?mode=submit_apply"

        confirmation = adapter._extract_confirmation(UrlOnlyPage())

        self.assertEqual(confirmation["source"], "icims")
        self.assertEqual(confirmation["inference"], "url-based")

    def test_service_routes_linkedin_external_apply_to_icims_adapter(self) -> None:
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        page.external_url = "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn"
        page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)
        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "icims")
        self.assertEqual(shown["blocked_reason"], "captcha")
        self.assertIn("frame_texts", shown["blocked_payload"]["details"])

    def test_service_routes_linkedin_external_apply_to_workday_adapter(self) -> None:
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        page.external_url = (
            "https://iherb.wd5.myworkdayjobs.com/Careers/job/Home-Office-CA/"
            "Software-Development-Intern_R107025-1?source=LinkedIn"
        )
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)
        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "workday")
        self.assertTrue(shown["blocked_reason"] in {"apply_button_missing", "unsupported_widget"})
        self.assertEqual(service.browser_manager.open_calls[-1], "workday")
        self.assertFalse(service.browser_manager.headless_calls[-1])

    def test_workday_adapter_fills_form_fields_uploads_artifacts_and_submits(self) -> None:
        adapter = WorkdayAdapter()
        page = FakeWorkdayPage()

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.clicked_actions, ["continue", "continue", "submit"])
        self.assertEqual(page.values["full_name"], "Ada Lovelace")
        self.assertEqual(page.values["email"], "ada@example.com")
        self.assertEqual(page.values["work_auth"], "Yes")
        self.assertTrue(page.values["resume"].endswith(".pdf"))
        self.assertTrue(page.values["cover_letter"].endswith(".pdf"))
        self.assertIn("submitted", result.confirmation_payload["message"].lower())

    def test_workday_recognizes_current_page_footer_navigation_controls(self) -> None:
        class FooterOnlyPage:
            def evaluate(self, script: str) -> bool:
                return "pageFooterNextButton" in script

        adapter = WorkdayAdapter()

        self.assertTrue(adapter._has_application_form_widgets(FooterOnlyPage()))

    def test_workday_detects_visible_apply_flow_loading_overlay(self) -> None:
        class LoadingPage:
            def evaluate(self, script: str) -> bool:
                self.script = script
                return "applyFlowLoadingPage" in script

        adapter = WorkdayAdapter()

        self.assertTrue(adapter._is_apply_flow_loading(LoadingPage()))

    def test_workday_shared_footer_button_requires_matching_action_label(self) -> None:
        class Locator:
            def __init__(self, *, text: str = "", present: bool = False, clicks: list[str] | None = None) -> None:
                self.text = text
                self.present = present
                self.clicks = clicks if clicks is not None else []

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def filter(self, *, has_text):
                matches = bool(has_text.search(self.text)) if hasattr(has_text, "search") else has_text in self.text
                return Locator(text=self.text, present=self.present and matches, clicks=self.clicks)

            def click(self, **kwargs) -> None:
                _ = kwargs
                self.clicks.append(self.text)

            def inner_text(self, **kwargs) -> str:
                _ = kwargs
                return self.text

        class FooterPage:
            def __init__(self) -> None:
                self.clicks: list[str] = []

            def locator(self, selector: str):
                if selector == "body":
                    return Locator(text="My Experience Review Save and Continue", present=True, clicks=self.clicks)
                if selector == "[data-automation-id='pageFooterNextButton']":
                    return Locator(text="Save and Continue", present=True, clicks=self.clicks)
                return Locator(clicks=self.clicks)

            def wait_for_timeout(self, milliseconds: int) -> None:
                _ = milliseconds

        adapter = WorkdayAdapter()
        page = FooterPage()

        action = adapter._next_form_action(page)

        self.assertEqual(action, "save")
        self.assertTrue(adapter._click_navigation(page, action))
        self.assertEqual(page.clicks, ["Save and Continue"])

    def test_workday_listbox_verification_uses_stable_name_after_rerender(self) -> None:
        class Locator:
            def __init__(self, *, present: bool, text: str = "") -> None:
                self.present = present
                self.text = text

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def inner_text(self) -> str:
                return self.text

        class Page:
            def locator(self, selector: str):
                if selector == 'button[name="country"]':
                    return Locator(present=True, text="United States")
                return Locator(present=False)

        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._listbox_current_value(
                Page(),
                {"selector": '[data-jobhunter-field-index="stale"]', "field_name": "country"},
            ),
            "United States",
        )

    def test_workday_listbox_verification_reads_selected_item_when_button_is_empty(self) -> None:
        class Locator:
            def __init__(self, *, present: bool, text: str = "", value: str = "") -> None:
                self.present = present
                self.text = text
                self.value = value

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def inner_text(self) -> str:
                return self.text

            def get_attribute(self, name: str) -> str | None:
                return self.value if name == "value" else None

        class Page:
            def locator(self, selector: str):
                if selector == 'button[name="countryRegion"]':
                    return Locator(present=True)
                if 'data-automation-id="selectedItem"' in selector:
                    return Locator(present=True, text="California")
                return Locator(present=False)

        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._listbox_current_value(Page(), {"field_name": "countryRegion"}),
            "California",
        )

    def test_workday_phone_device_type_accepts_mobile_phone_label(self) -> None:
        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="phoneType",
                current_value="Mobile Phone",
                desired_value="Mobile",
            )
        )

    def test_workday_binary_listbox_answer_accepts_explanatory_label(self) -> None:
        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="gdit-relationship-disclosure",
                current_value="No - I am not related to any individuals employed at GDIT",
                desired_value="No",
            )
        )
        self.assertFalse(
            adapter._is_effectively_same_value(
                field_name="gdit-relationship-disclosure",
                current_value="Not applicable",
                desired_value="No",
            )
        )

    def test_workday_listbox_options_use_the_opened_button_menu(self) -> None:
        class Locator:
            def __init__(self, *, count: int, controls_id: str = "") -> None:
                self._count = count
                self._controls_id = controls_id

            def count(self) -> int:
                return self._count

            def get_attribute(self, name: str) -> str | None:
                return self._controls_id if name == "aria-controls" else None

        class Page:
            def __init__(self) -> None:
                self.selectors: list[str] = []

            def locator(self, selector: str):
                self.selectors.append(selector)
                if selector.startswith('[id="country-options"]'):
                    return Locator(count=1)
                return Locator(count=3)

        adapter = WorkdayAdapter()
        page = Page()

        options = adapter._listbox_options(page, Locator(count=1, controls_id="country-options"))

        self.assertEqual(options.count(), 1)
        self.assertTrue(page.selectors[0].startswith('[id="country-options"]'))

    def test_workday_prompt_options_use_the_active_input_popup(self) -> None:
        class Locator:
            def __init__(self, *, count: int, controls_id: str = "") -> None:
                self._count = count
                self._controls_id = controls_id

            def count(self) -> int:
                return self._count

            def get_attribute(self, name: str) -> str | None:
                return self._controls_id if name == "aria-controls" else None

        class Page:
            def __init__(self) -> None:
                self.selectors: list[str] = []

            def locator(self, selector: str):
                self.selectors.append(selector)
                if selector.startswith('[id="source-options"]'):
                    return Locator(count=1)
                return Locator(count=3)

        adapter = WorkdayAdapter()
        page = Page()

        options = adapter._prompt_options(
            page,
            {"container_id": "source-container"},
            Locator(count=1, controls_id="source-options"),
        )

        self.assertEqual(options.count(), 1)
        self.assertTrue(page.selectors[0].startswith('[id="source-options"]'))

    def test_workday_prompt_selection_path_supports_nested_choices(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._prompt_selection_path("A Job Board > LinkedIn"),
            ["A Job Board", "LinkedIn"],
        )
        self.assertEqual(adapter._prompt_selection_path("Yes"), ["Yes"])

    def test_workday_prompt_multi_values_supports_explicit_skill_choices(self) -> None:
        adapter = WorkdayAdapter()

        self.assertEqual(adapter._prompt_multi_values("Python || SQL || PyTorch"), ["Python", "SQL", "PyTorch"])
        self.assertEqual(adapter._prompt_multi_values("Yes"), ["Yes"])
        self.assertGreater(
            adapter._prompt_option_match_score(
                field_name="skills--skills",
                target="Python",
                candidate="Python (Programming Language)",
            ),
            0,
        )
        self.assertGreater(
            adapter._prompt_option_match_score(
                field_name="skills--skills",
                target="AWS",
                candidate="Amazon Web Services (AWS)",
            ),
            0,
        )

    def test_workday_listbox_treats_boolean_profile_values_as_yes_no(self) -> None:
        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="optional-practical-training",
                current_value="No",
                desired_value="False",
            )
        )

    def test_workday_degree_equivalence_accepts_workday_short_labels(self) -> None:
        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._is_effectively_same_value(
                field_name="degree",
                current_value="Master",
                desired_value="Master's Degree",
            )
        )
        self.assertFalse(
            adapter._is_effectively_same_value(
                field_name="degree",
                current_value="Bachelor",
                desired_value="Master's Degree",
            )
        )

    def test_workday_school_other_fallback_requires_portal_instruction(self) -> None:
        class Page:
            def locator(self, selector: str):
                class Body:
                    def inner_text(self, timeout: int = 0) -> str:
                        return "Please type OTHER if your school is not listed."

                return Body()

        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._should_use_other_school(
                Page(),
                {"question_text": "School or University*"},
                0,
                ["University of Southern California"],
            )
        )
        self.assertFalse(
            adapter._should_use_other_school(Page(), {"question_text": "School"}, 1, ["A", "B"]))

    def test_workday_school_other_fallback_accepts_school_isnt_available_instruction(self) -> None:
        class Page:
            def locator(self, selector: str):
                class Body:
                    def inner_text(self, timeout: int = 0) -> str:
                        return "If your school isn't available, type 'Other' and press Enter."

                return Body()

        self.assertTrue(
            WorkdayAdapter()._should_use_other_school(
                Page(),
                {"question_text": "School or University*"},
                0,
                ["University of Southern California"],
            )
        )

    def test_workday_school_other_fallback_accepts_type_in_other_instruction(self) -> None:
        class Page:
            def locator(self, selector: str):
                class Body:
                    def inner_text(self, timeout: int = 0) -> str:
                        return 'If your school is not listed, please type in "Other".'

                return Body()

        self.assertTrue(
            WorkdayAdapter()._should_use_other_school(
                Page(),
                {"question_text": "School or University*"},
                0,
                ["University of Southern California"],
            )
        )

    def test_workday_listbox_matches_no_experience_and_masters_over_craftsman(self) -> None:
        adapter = WorkdayAdapter()
        self.assertEqual(
            adapter._listbox_option_match_score(
                field_name="experience",
                target="None",
                candidate="No Experience at Jabil",
            ),
            3,
        )
        masters_score = adapter._listbox_option_match_score(
            field_name="degree",
            target="Master's Degree",
            candidate="Masters",
        )
        craftsman_score = adapter._listbox_option_match_score(
            field_name="degree",
            target="Master's Degree",
            candidate="Diploma (Federal, College, Master Craftsman)",
        )
        self.assertGreater(masters_score, craftsman_score)
        self.assertEqual(craftsman_score, 0)

    def test_workday_fills_my_work_availability_flexible_checkbox(self) -> None:
        class Checkbox:
            def __init__(self) -> None:
                self.checked = False

            @property
            def first(self):
                return self

            @property
            def last(self):
                return self

            def count(self) -> int:
                return 1

            def is_checked(self) -> bool:
                return self.checked

            def click(self, force: bool = False) -> None:
                self.checked = True

            def check(self, force: bool = False) -> None:
                self.checked = True

        class Page:
            def __init__(self) -> None:
                self.checkbox = Checkbox()

            def locator(self, selector: str):
                return self.checkbox

            def wait_for_timeout(self, ms: int) -> None:
                return None

        adapter = WorkdayAdapter()
        page = Page()
        steps = []
        filled = adapter._fill_work_availability_flexible_checkbox(page=page, steps=steps)
        self.assertEqual(filled, 1)
        self.assertTrue(page.checkbox.checked)
        self.assertEqual(len(steps), 1)
        self.assertEqual(steps[0].field_name, "availability--flexible")

    def test_workday_prompt_value_rejects_uncommitted_search_text(self) -> None:
        class Locator:
            def __init__(self, *, present: bool, text: str = "", value: str = "") -> None:
                self.present = present
                self.text = text
                self.value = value

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def inner_text(self) -> str:
                return self.text

            def input_value(self) -> str:
                return self.value

        class Page:
            def locator(self, selector: str):
                if selector == 'input[id="source--source"]':
                    return Locator(present=True, value="Career Website")
                return Locator(present=True, text="")

        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._prompt_current_value(
                Page(),
                {"container_id": "source-container", "field_name": "source--source"},
            ),
            "",
        )

    def test_workday_prompt_invalid_state_reads_stable_input(self) -> None:
        class Locator:
            def __init__(self, *, present: bool, invalid: str = "") -> None:
                self.present = present
                self.invalid = invalid

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def get_attribute(self, name: str) -> str | None:
                return self.invalid if name == "aria-invalid" else None

        class Page:
            def locator(self, selector: str):
                return Locator(
                    present=selector == 'input[id="source--source"]',
                    invalid="true",
                )

        adapter = WorkdayAdapter()

        self.assertTrue(
            adapter._prompt_is_invalid(
                Page(),
                {"field_name": "source--source"},
            )
        )

    def test_workday_prompt_value_prefers_selected_item_over_empty_label(self) -> None:
        class Locator:
            def __init__(self, *, present: bool, text: str = "") -> None:
                self.present = present
                self.text = text

            @property
            def first(self):
                return self

            def count(self) -> int:
                return int(self.present)

            def inner_text(self) -> str:
                return self.text

        class Page:
            def locator(self, selector: str):
                if 'data-automation-id="selectedItem"' in selector:
                    return Locator(present=True, text="United States of America (+1)")
                return Locator(present=True, text="")

        adapter = WorkdayAdapter()

        self.assertEqual(
            adapter._prompt_current_value(
                Page(),
                {"container_id": "phone-container", "field_name": "phoneNumber--countryPhoneCode"},
            ),
            "United States of America (+1)",
        )

    def test_workday_adapter_blocks_after_navigation_timeout(self) -> None:
        class StuckWorkdayPage(FakeWorkdayPage):
            def click_workday_navigation(self, action: str) -> bool:
                self.clicked_actions.append(action)
                return True

        adapter = WorkdayAdapter()
        page = StuckWorkdayPage()

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "manual_checkpoint_required")
        self.assertEqual(result.blocker.details["checkpoint"], "workday_navigation_timeout")
        self.assertEqual(page.clicked_actions, ["continue"])

    def test_workday_adapter_blocks_on_unknown_required_question(self) -> None:
        adapter = WorkdayAdapter()
        page = FakeWorkdayPage(unknown_required_field=True)

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "missing_required_answer")
        self.assertEqual(result.blocker.field_name, "favorite_snack")

    def test_workday_adapter_completes_email_verification_and_continues_submission(self) -> None:
        adapter = WorkdayAdapter()
        page = FakeWorkdayPage(verification_gate=True)

        initial = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())
        self.assertEqual(initial.status, "blocked")
        self.assertEqual(initial.blocker.reason, "email_verification_required")

        resumed = adapter.complete_email_verification(
            page=page,
            code="12345678",
            steps=initial.steps,
            context=self._adapter_context(),
            resolver=self._resolver(),
        )

        self.assertEqual(page.verification_code, "12345678")
        self.assertEqual(resumed.status, "submitted")
        self.assertIn("submitted", resumed.confirmation_payload["message"].lower())

    def test_workday_adapter_creates_manual_checkpoint_for_required_listbox(self) -> None:
        class PhoneTypeCheckpointPage(FakeWorkdayPage):
            def __init__(self) -> None:
                super().__init__()
                self._fields_by_stage["my_information"].append(
                    {
                        "field_name": "phoneType",
                        "question_text": "Phone Device Type*",
                        "field_type": "listbox-button",
                        "required": True,
                        "current_value": "",
                    }
                )

            def set_workday_field(self, field, value: str) -> None:
                key = str(field.get("field_name") or field.get("question_text"))
                if key == "phoneType":
                    raise RuntimeError("manual listbox intervention required")
                super().set_workday_field(field, value)

        adapter = WorkdayAdapter()
        page = PhoneTypeCheckpointPage()

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "manual_checkpoint_required")
        self.assertEqual(result.blocker.field_name, "phoneType")
        self.assertEqual(result.blocker.details["checkpoint"], "workday_required_listbox")
        self.assertEqual(result.blocker.details["expected_answer"], "Mobile")

    def test_workday_adapter_creates_manual_checkpoint_for_required_choice(self) -> None:
        class PreviousWorkerCheckpointPage(FakeWorkdayPage):
            def __init__(self) -> None:
                super().__init__()
                self._fields_by_stage["my_information"].append(
                    {
                        "field_name": "candidateIsPreviousWorker",
                        "question_text": "Have you previously been employed by iHerb? CURRENT EMPLOYEES: Please apply using your internal Workday account.*",
                        "field_type": "radio-group",
                        "required": True,
                        "current_value": "",
                        "options": [
                            {"selector": "#prev-worker-yes", "label": "Yes", "value": "Yes", "checked": False},
                            {"selector": "#prev-worker-no", "label": "No", "value": "No", "checked": False},
                        ],
                    }
                )

            def set_workday_field(self, field, value: str) -> None:
                key = str(field.get("field_name") or field.get("question_text"))
                if key == "candidateIsPreviousWorker":
                    raise RuntimeError("manual radio intervention required")
                super().set_workday_field(field, value)

        adapter = WorkdayAdapter()
        page = PreviousWorkerCheckpointPage()

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "manual_checkpoint_required")
        self.assertEqual(result.blocker.field_name, "candidateIsPreviousWorker")
        self.assertEqual(result.blocker.details["checkpoint"], "workday_required_choice")
        self.assertEqual(result.blocker.details["expected_answer"], "No")

    def test_workday_adapter_accepts_required_terms_checkbox(self) -> None:
        class ConsentPage(FakeWorkdayPage):
            def __init__(self) -> None:
                super().__init__()
                self._fields_by_stage["my_experience"].append(
                    {
                        "field_name": "acceptTermsAndAgreements",
                        "question_text": "Yes, I have read and consent to the terms and conditions*",
                        "field_type": "checkbox-group",
                        "required": True,
                        "current_value": "",
                        "options": [
                            {
                                "selector": "#terms-consent",
                                "label": "Yes, I have read and consent to the terms and conditions",
                                "value": "Yes",
                                "checked": False,
                            }
                        ],
                    }
                )

        adapter = WorkdayAdapter()
        page = ConsentPage()

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "submitted")
        self.assertEqual(page.values["acceptTermsAndAgreements"], "Yes")

    def test_workday_waits_for_progressively_rendered_required_fields(self) -> None:
        class ProgressivePage(FakeWorkdayPage):
            def __init__(self) -> None:
                super().__init__()
                self.extraction_count = 0

            def extract_workday_fields(self):
                self.extraction_count += 1
                fields = [
                    {
                        "field_name": "gender",
                        "question_text": "Please indicate your gender.",
                        "field_type": "listbox-button",
                        "required": False,
                        "current_value": "",
                    }
                ]
                if self.extraction_count >= 3:
                    fields.append(
                        {
                            "field_name": "acceptTermsAndAgreements",
                            "question_text": "Yes, I have read and consent to the terms and conditions*",
                            "field_type": "checkbox-group",
                            "required": True,
                            "current_value": "",
                            "options": [],
                        }
                    )
                return fields

        adapter = WorkdayAdapter()
        page = ProgressivePage()

        adapter._wait_for_render(page)

        self.assertGreaterEqual(page.extraction_count, 5)

    def test_service_reuses_previous_external_target_when_linkedin_guest_page_hides_it(self) -> None:
        first_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        first_page.external_url = "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn"
        first_page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service = self._service(first_page)
        first_run = service.submit_job(job_id=1, profile_name="default", force=True)
        self.assertEqual(first_run.status, "blocked")

        second_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        second_page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service.browser_manager = FakeBrowserManager(second_page)
        second_run = service.submit_job(job_id=1, profile_name="default", force=True)
        shown = service.show_run(second_run.application_run_id)
        self.assertEqual(second_run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "icims")
        self.assertEqual(
            shown["target_url"],
            "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn",
        )

    def test_service_uses_stored_external_apply_url_before_reopening_linkedin(self) -> None:
        external_url = "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn"
        self.store._conn.execute(
            "UPDATE jobs SET source_metadata = ? WHERE id = 1",
            (json.dumps({"external_apply_url": external_url}),),
        )
        self.store._conn.commit()

        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)
        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "icims")
        self.assertEqual(shown["target_url"], external_url)
        self.assertEqual(page.url, external_url)

    def test_service_routes_handshake_external_apply_to_greenhouse_adapter(self) -> None:
        self.store._conn.execute(
            """
            INSERT INTO jobs (
                dedupe_key, source, external_id, url, title, company, location, is_internship, posted_at,
                description, compensation_type, work_auth_signals, sponsorship_signals, skills, ingested_at,
                relevance_score, eligibility_confidence, eligibility_status, relevance_hits, profile_match_score,
                profile_match_label, source_metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "handshake-gh",
                "handshake",
                "hs-1",
                "https://app.joinhandshake.com/jobs/111",
                "Data Intern",
                "Handshake Co",
                "Remote",
                1,
                "2026-07-10",
                "desc",
                "unknown",
                "[]",
                "[]",
                "[]",
                "2026-07-10T00:00:00+00:00",
                0.0,
                0.0,
                "eligible",
                "[]",
                0.9,
                "pass",
                json.dumps({"external_apply_url": "https://job-boards.greenhouse.io/acme/jobs/1"}),
            ),
        )
        self.store._conn.commit()
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-gh'").fetchone()[0])

        page = FakePage(
            url="https://app.joinhandshake.com/jobs/111",
            easy_apply=False,
            greenhouse=True,
            confirmation={"message": "Application submitted"},
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "submitted")
        self.assertEqual(shown["adapter_name"], "greenhouse")

    def test_service_routes_native_handshake_to_adapter(self) -> None:
        self.store.insert_job(
            JobRecord(
                source="handshake",
                external_id="hs-native",
                url="https://app.joinhandshake.com/jobs/555",
                title="Data Fellowship",
                company="Handshake Co",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Apply in Handshake.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.9,
                profile_match_label="pass",
                job_text_version="job_text_v1",
                job_text_snapshot="TITLE: Data Fellowship",
            ),
            "handshake-native",
        )
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-native'").fetchone()[0])

        page = FakePage(
            url="https://app.joinhandshake.com/jobs/555",
            confirmation={"application_id": "hs-native-123"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "submitted")
        self.assertEqual(shown["adapter_name"], "handshake")

    def test_service_follows_started_handshake_external_application_in_ats_profile(self) -> None:
        self.store.insert_job(
            JobRecord(
                source="handshake",
                external_id="hs-started-external",
                url="https://app.joinhandshake.com/jobs/558",
                title="Data Internship",
                company="Handshake Co",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Apply externally.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.9,
                profile_match_label="pass",
                job_text_version="job_text_v1",
                job_text_snapshot="TITLE: Data Internship",
            ),
            "handshake-started-external",
        )
        self.store._conn.commit()
        handshake_job_id = int(
            self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-started-external'").fetchone()[0]
        )

        class StartedExternalHandshakePage(FakePage):
            def extract_started_external_apply_url(self) -> str:
                return "https://careers.example.com/job/data-intern/1"

            def extract_workday_apply_url(self) -> str:
                return "https://example.wd1.myworkdayjobs.com/en-US/Careers/job/Intern"

        page = StartedExternalHandshakePage(
            url="https://app.joinhandshake.com/jobs/558",
            confirmation={"message": "Application submitted"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "workday")
        self.assertEqual(shown["target_url"], "https://example.wd1.myworkdayjobs.com/en-US/Careers/job/Intern")
        self.assertEqual(service.browser_manager.open_calls, ["handshake", "workday"])

    def test_service_ignores_previous_handshake_internal_target_when_resolving_native_flow(self) -> None:
        self.store.insert_job(
            JobRecord(
                source="handshake",
                external_id="hs-native-stale",
                url="https://app.joinhandshake.com/jobs/556",
                title="Data Fellowship",
                company="Handshake Co",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Apply in Handshake.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.9,
                profile_match_label="pass",
                job_text_version="job_text_v1",
                job_text_snapshot="TITLE: Data Fellowship",
            ),
            "handshake-native-stale-target",
        )
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-native-stale-target'").fetchone()[0])
        self.store.create_application_run(
            job_id=handshake_job_id,
            profile_name="default",
            tailoring_artifact_id=1,
            adapter_name="handshake_fellow",
            source="handshake",
            target_url="https://ai.joinhandshake.com/fellow/dashboard",
            current_url="https://ai.joinhandshake.com/fellow/dashboard",
            status="blocked",
            output_dir=str(self.output_root / "applications" / "default" / "pending"),
            blocked_reason="handshake_fellow_dashboard_only",
        )

        page = FakePage(
            url="https://app.joinhandshake.com/jobs/556",
            confirmation={"application_id": "hs-native-556"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "submitted")
        self.assertEqual(shown["adapter_name"], "handshake")
        self.assertEqual(shown["target_url"], "https://app.joinhandshake.com/jobs/556")

    def test_service_keeps_native_handshake_flow_even_when_page_exposes_fellow_link(self) -> None:
        self.store.insert_job(
            JobRecord(
                source="handshake",
                external_id="hs-native-fellow-link",
                url="https://app.joinhandshake.com/jobs/557",
                title="Data Fellowship",
                company="Handshake Co",
                location="Remote",
                is_internship=True,
                posted_at="2026-06-30T00:00:00+00:00",
                description="Apply in Handshake.",
                ingested_at="2026-06-30T01:00:00+00:00",
                profile_match_score=0.9,
                profile_match_label="pass",
                job_text_version="job_text_v1",
                job_text_snapshot="TITLE: Data Fellowship",
            ),
            "handshake-native-fellow-link",
        )
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-native-fellow-link'").fetchone()[0])

        class NativeHandshakePageWithFellowLink(FakePage):
            def evaluate(self, script: str, *args):
                if "document.querySelectorAll('a[href]')" in script:
                    return "https://ai.joinhandshake.com/fellow/dashboard"
                return super().evaluate(script, *args)

        page = NativeHandshakePageWithFellowLink(
            url="https://app.joinhandshake.com/jobs/557",
            confirmation={"application_id": "hs-native-557"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "submitted")
        self.assertEqual(shown["adapter_name"], "handshake")
        self.assertEqual(shown["target_url"], "https://app.joinhandshake.com/jobs/557")

    def test_service_persists_blocked_run_for_unsupported_handshake_target(self) -> None:
        self.store._conn.execute(
            """
            INSERT INTO jobs (
                dedupe_key, source, external_id, url, title, company, location, is_internship, posted_at,
                description, compensation_type, work_auth_signals, sponsorship_signals, skills, ingested_at,
                relevance_score, eligibility_confidence, eligibility_status, relevance_hits, profile_match_score,
                profile_match_label, source_metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "handshake-unsupported",
                "handshake",
                "hs-2",
                "https://app.joinhandshake.com/jobs/222",
                "Data Intern",
                "Handshake Co",
                "Remote",
                1,
                "2026-07-10",
                "desc",
                "unknown",
                "[]",
                "[]",
                "[]",
                "2026-07-10T00:00:00+00:00",
                0.0,
                0.0,
                "eligible",
                "[]",
                0.9,
                "pass",
                json.dumps({}),
            ),
        )
        self.store._conn.commit()
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-unsupported'").fetchone()[0])

        page = FakePage(
            url="https://app.joinhandshake.com/jobs/222",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "handshake")
        self.assertEqual(shown["status"], "blocked")
        self.assertEqual(shown["blocked_reason"], "ambiguous_confirmation")

    def test_service_classifies_handshake_fellow_as_specialized_unsupported_target(self) -> None:
        service = self._service(FakePage(url="https://app.joinhandshake.com/jobs/1", easy_apply=False, greenhouse=False, icims=False))

        blocker_reason, details = service._classify_unsupported_target(
            source="handshake",
            target_url="https://ai.joinhandshake.com/fellow-home",
            current_url="https://ai.joinhandshake.com/fellow/dashboard",
        )

        self.assertEqual(blocker_reason, "handshake_fellow_unsupported")
        self.assertEqual(details["portal_family"], "handshake_fellow")

    def test_handshake_fellow_adapter_blocks_on_dashboard_only_page(self) -> None:
        adapter = HandshakeFellowAdapter()
        page = FakePage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.adapter_name, "handshake_fellow")
        self.assertEqual(result.blocker.reason, "handshake_fellow_dashboard_only")

    def test_handshake_fellow_adapter_blocks_with_manual_checkpoint_for_application_context(self) -> None:
        adapter = HandshakeFellowAdapter()

        class ApplicationPage(FakePage):
            def content(self) -> str:
                return "Review your application before submission"

        page = ApplicationPage(
            url="https://ai.joinhandshake.com/fellow/application/review",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "manual_checkpoint_required")
        self.assertEqual(result.blocker.details["checkpoint"], "handshake_fellow_apply")

    def test_handshake_fellow_adapter_requires_confirmation_path_for_submission(self) -> None:
        adapter = HandshakeFellowAdapter()

        class ConfirmationLikePage(FakePage):
            def content(self) -> str:
                return "Application submitted"

        page = ConfirmationLikePage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "handshake_fellow_dashboard_only")

    def test_handshake_fellow_adapter_ignores_script_only_submission_strings(self) -> None:
        adapter = HandshakeFellowAdapter()

        class DashboardScriptPage(FakePage):
            def content(self) -> str:
                return """
                <html>
                  <body>
                    <h1>Awaiting a project match</h1>
                    <script>
                      window.__STATE__ = {"submissionCountByFormId": {}, "activeProjectName": null};
                    </script>
                  </body>
                </html>
                """

        page = DashboardScriptPage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "handshake_fellow_dashboard_only")

    def test_handshake_fellow_adapter_treats_dashboard_copy_as_non_application_context(self) -> None:
        adapter = HandshakeFellowAdapter()

        class DashboardCopyPage(FakePage):
            def content(self) -> str:
                return """
                <html>
                  <head><title>Projects | Handshake AI</title></head>
                  <body>
                    <h1>Awaiting a project match</h1>
                    <p>We'll let you know when a project matches your profile.</p>
                    <button>Update your profile</button>
                  </body>
                </html>
                """

        page = DashboardCopyPage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )

        result = adapter.submit(page=page, resolver=self._resolver(), context=self._adapter_context())

        self.assertEqual(result.status, "blocked")
        self.assertEqual(result.blocker.reason, "handshake_fellow_dashboard_only")

    def test_service_uses_handshake_browser_profile_for_handshake_jobs(self) -> None:
        self.store._conn.execute(
            """
            INSERT INTO jobs (
                dedupe_key, source, external_id, url, title, company, location, is_internship, posted_at,
                description, compensation_type, work_auth_signals, sponsorship_signals, skills, ingested_at,
                relevance_score, eligibility_confidence, eligibility_status, relevance_hits, profile_match_score,
                profile_match_label, source_metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "handshake-profile-route",
                "handshake",
                "hs-3",
                "https://app.joinhandshake.com/jobs/333",
                "Data Intern",
                "Handshake Co",
                "Remote",
                1,
                "2026-07-10",
                "desc",
                "unknown",
                "[]",
                "[]",
                "[]",
                "2026-07-10T00:00:00+00:00",
                0.0,
                0.0,
                "eligible",
                "[]",
                0.9,
                "pass",
                json.dumps({}),
            ),
        )
        self.store._conn.commit()
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-profile-route'").fetchone()[0])

        page = FakePage(
            url="https://app.joinhandshake.com/jobs/333",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        browser_manager = FakeBrowserManager(page)
        service = ApplicationService(
            settings=self.settings,
            store=self.store,
            tailoring_service=self.tailoring_service,
            browser_manager=browser_manager,
        )

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)

        self.assertEqual(run.status, "blocked")
        self.assertEqual(browser_manager.open_calls[-1], "handshake")

    def test_service_routes_handshake_fellow_target_to_adapter(self) -> None:
        self.store._conn.execute(
            """
            INSERT INTO jobs (
                dedupe_key, source, external_id, url, title, company, location, is_internship, posted_at,
                description, compensation_type, work_auth_signals, sponsorship_signals, skills, ingested_at,
                relevance_score, eligibility_confidence, eligibility_status, relevance_hits, profile_match_score,
                profile_match_label, source_metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "handshake-fellow-route",
                "handshake",
                "hs-4",
                "https://app.joinhandshake.com/jobs/444",
                "Data Intern",
                "Handshake Co",
                "Remote",
                1,
                "2026-07-10",
                "desc",
                "unknown",
                "[]",
                "[]",
                "[]",
                "2026-07-10T00:00:00+00:00",
                0.0,
                0.0,
                "eligible",
                "[]",
                0.9,
                "pass",
                json.dumps({"external_apply_url": "https://ai.joinhandshake.com/fellow-home"}),
            ),
        )
        self.store._conn.commit()
        handshake_job_id = int(self.store._conn.execute("SELECT id FROM jobs WHERE dedupe_key = 'handshake-fellow-route'").fetchone()[0])

        page = FakePage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
        )
        service = self._service(page)

        run = service.submit_job(job_id=handshake_job_id, profile_name="default", force=True)
        shown = service.show_run(run.application_run_id)

        self.assertEqual(run.status, "blocked")
        self.assertEqual(shown["adapter_name"], "handshake_fellow")
        self.assertEqual(shown["blocked_reason"], "handshake_fellow_dashboard_only")

    def test_resume_with_manual_gate_uses_handshake_fellow_message(self) -> None:
        class SubmittedHandshakeFellowAdapter(HandshakeFellowAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": "submitted after handshake fellow checkpoint"},
                    adapter_name=self.adapter_name,
                )

        page = FakePage(
            url="https://ai.joinhandshake.com/fellow/dashboard",
            easy_apply=False,
            greenhouse=False,
            icims=False,
            confirmation={"message": "Application submitted"},
        )
        service = self._service(page)
        run_id = service.store.create_application_run(
            job_id=1,
            profile_name="default",
            tailoring_artifact_id=1,
            adapter_name="handshake_fellow",
            source="handshake",
            target_url=page.url,
            current_url=page.url,
            status="blocked",
            output_dir=str(self.output_root / "applications" / "default" / "pending"),
            blocked_reason="manual_checkpoint_required",
            blocked_payload={
                "reason": "manual_checkpoint_required",
                "details": {"checkpoint": "handshake_fellow_apply"},
            },
        )
        service.browser_manager = FakeBrowserManager(page)
        service.handshake_fellow_adapter = SubmittedHandshakeFellowAdapter()
        manual_gate_messages: list[str] = []

        resumed = service.resume_with_manual_gate(
            application_run_id=run_id,
            notify=manual_gate_messages.append,
            wait_for_user=lambda: None,
        )

        self.assertEqual(resumed.status, "submitted")
        self.assertIn("Handshake Fellow application steps", manual_gate_messages[0])

    def test_manual_gate_keeps_session_open_for_manual_or_account_checkpoints(self) -> None:
        service = self._service(FakePage(url="https://example.test", easy_apply=False, greenhouse=False))

        self.assertTrue(
            service._should_keep_manual_gate_open(
                SubmitResult(
                    status="blocked",
                    current_url="https://example.test",
                    blocker=Blocker(reason="candidate_account_bootstrap_required"),
                )
            )
        )
        self.assertTrue(
            service._should_keep_manual_gate_open(
                SubmitResult(
                    status="blocked",
                    current_url="https://example.test",
                    blocker=Blocker(reason="submission_flagged"),
                )
            )
        )
        self.assertFalse(
            service._should_keep_manual_gate_open(
                SubmitResult(
                    status="blocked",
                    current_url="https://example.test",
                    blocker=Blocker(reason="missing_required_answer"),
                )
            )
        )

    def test_resume_with_manual_gate_prefers_stored_current_url(self) -> None:
        class SubmittedICIMSAdapter(ICIMSAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": "submitted after manual gate"},
                    adapter_name=self.adapter_name,
                )

        first_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        first_page.external_url = "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn"
        first_page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service = self._service(first_page)
        blocked = service.submit_job(job_id=1, profile_name="default", force=True)
        self.assertEqual(blocked.status, "blocked")
        current_url = "https://uscareers-medpace.icims.com/jobs/12767/candidate?mode=apply"
        service.store.update_application_run(blocked.application_run_id, current_url=current_url)

        resumed_page = FakePage(
            url=current_url,
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        manual_gate_messages: list[str] = []
        service.browser_manager = FakeBrowserManager(resumed_page)
        service.icims_adapter = SubmittedICIMSAdapter()
        with patch.object(
            service,
            "_ensure_tailoring_artifact",
            side_effect=AssertionError("manual resume must reuse its stored tailoring artifact"),
        ):
            resumed = service.resume_with_manual_gate(
                application_run_id=blocked.application_run_id,
                notify=manual_gate_messages.append,
                wait_for_user=lambda: None,
            )
        shown = service.show_run(resumed.application_run_id)
        self.assertEqual(resumed.status, "submitted")
        self.assertEqual(shown["target_url"], current_url)
        self.assertIn("Manual gate continuation opened in the browser.", manual_gate_messages[0])

    def test_resume_with_manual_gate_uses_checkpoint_specific_message(self) -> None:
        class SubmittedICIMSAdapter(ICIMSAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": "submitted after manual checkpoint"},
                    adapter_name=self.adapter_name,
                )

        page = FakePage(
            url="https://uscareers-medpace.icims.com/jobs/12767/candidate?mode=apply",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        service = self._service(page)
        run_id = service.store.create_application_run(
            job_id=1,
            profile_name="default",
            tailoring_artifact_id=1,
            adapter_name="icims",
            source="linkedin",
            target_url=page.url,
            current_url=page.url,
            status="blocked",
            output_dir=str(self.output_root / "applications" / "default" / "pending"),
            blocked_reason="manual_checkpoint_required",
            blocked_payload={
                "reason": "manual_checkpoint_required",
                "details": {"checkpoint": "professional_experience_dropdowns"},
            },
        )
        service.browser_manager = FakeBrowserManager(page)
        service.icims_adapter = SubmittedICIMSAdapter()
        manual_gate_messages: list[str] = []

        resumed = service.resume_with_manual_gate(
            application_run_id=run_id,
            notify=manual_gate_messages.append,
            wait_for_user=lambda: None,
        )

        self.assertEqual(resumed.status, "submitted")
        self.assertIn("Professional Experience dropdown fields", manual_gate_messages[0])

    def test_resume_with_manual_gate_uses_job_specific_gpa_message(self) -> None:
        class SubmittedICIMSAdapter(ICIMSAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": "submitted after gpa checkpoint"},
                    adapter_name=self.adapter_name,
                )

        page = FakePage(
            url="https://uscareers-medpace.icims.com/jobs/12767/questions",
            easy_apply=False,
            greenhouse=False,
            icims=True,
        )
        service = self._service(page)
        run_id = service.store.create_application_run(
            job_id=1,
            profile_name="default",
            tailoring_artifact_id=1,
            adapter_name="icims",
            source="linkedin",
            target_url=page.url,
            current_url=page.url,
            status="blocked",
            output_dir=str(self.output_root / "applications" / "default" / "pending"),
            blocked_reason="manual_checkpoint_required",
            blocked_payload={
                "reason": "manual_checkpoint_required",
                "details": {"checkpoint": "job_specific_questions_gpa"},
            },
        )
        service.browser_manager = FakeBrowserManager(page)
        service.icims_adapter = SubmittedICIMSAdapter()
        manual_gate_messages: list[str] = []

        resumed = service.resume_with_manual_gate(
            application_run_id=run_id,
            notify=manual_gate_messages.append,
            wait_for_user=lambda: None,
        )

        self.assertEqual(resumed.status, "submitted")
        self.assertIn("undergraduate GPA answer", manual_gate_messages[0])

    def test_resume_with_manual_gate_uses_submission_flagged_message(self) -> None:
        class BlockedThenSubmittedAshbyAdapter(AshbyAdapter):
            def __init__(self):
                super().__init__()
                self.calls = 0

            def submit(self, *, page, resolver, context):
                self.calls += 1
                if self.calls == 1:
                    return SubmitResult(
                        status="blocked",
                        current_url=page.url,
                        blocker=Blocker(reason="submission_flagged"),
                        adapter_name=self.adapter_name,
                    )
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": "submitted after manual gate"},
                    adapter_name=self.adapter_name,
                )

        page = FakePage(url="https://jobs.ashbyhq.com/example/job/application", easy_apply=False, greenhouse=False)
        service = self._service(page)
        run_id = service.store.create_application_run(
            job_id=1,
            profile_name="default",
            tailoring_artifact_id=1,
            adapter_name="ashby",
            source="linkedin",
            target_url=page.url,
            current_url=page.url,
            status="blocked",
            output_dir=str(self.output_root / "applications" / "default" / "pending"),
            blocked_reason="submission_flagged",
            blocked_payload={"reason": "submission_flagged"},
        )
        service.browser_manager = FakeBrowserManager(page)
        service.ashby_adapter = BlockedThenSubmittedAshbyAdapter()
        manual_gate_messages: list[str] = []

        resumed = service.resume_with_manual_gate(
            application_run_id=run_id,
            notify=manual_gate_messages.append,
            wait_for_user=lambda: None,
        )

        self.assertEqual(resumed.status, "submitted")
        self.assertEqual(len(manual_gate_messages), 1)
        self.assertIn("Ashby bot protection flagged", manual_gate_messages[0])

    def test_handoff_job_pauses_in_visible_browser_and_resumes_same_session(self) -> None:
        class SubmittedGreenhouseAdapter(GreenhouseAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="submitted",
                    current_url=page.url,
                    confirmation_payload={"message": f"submitted after handoff at {page.url}"},
                    adapter_name=self.adapter_name,
                )

        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            easy_apply=False,
            greenhouse=True,
        )
        page.external_url = "https://boards.greenhouse.io/acme/jobs/1"
        service = self._service(page)
        service.greenhouse_adapter = SubmittedGreenhouseAdapter()
        messages: list[str] = []

        def _user_takeover() -> None:
            page.url = "https://boards.greenhouse.io/acme/jobs/1/application"

        run = service.handoff_job(
            job_id=1,
            profile_name="default",
            force=True,
            notify=messages.append,
            wait_for_user=_user_takeover,
        )

        shown = service.show_run(run.application_run_id)
        self.assertEqual(run.status, "submitted")
        self.assertEqual(shown["current_url"], "https://boards.greenhouse.io/acme/jobs/1/application")
        self.assertEqual(service.browser_manager.open_calls[-1], "greenhouse")
        self.assertEqual(service.browser_manager.headless_calls[-1], False)
        self.assertIn("Live handoff opened in the browser", messages[0])

    def test_blocked_run_persists_debug_screenshot(self) -> None:
        page = FakePage(url="https://uscareers-medpace.icims.com/jobs/12767/login", easy_apply=False, greenhouse=False, icims=True)
        page.external_url = "https://uscareers-medpace.icims.com/jobs/12767/login?iis=Job%20Board&iisn=LinkedIn"
        page._frame_texts = [
            "Welcome page\nEnter Your Information\nSoftware Powered by iCIMS",
            "Protected by hCaptcha\nVerify",
        ]
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=True)
        screenshot_path = Path(run.output_dir) / "blocked.png"
        self.assertTrue(screenshot_path.exists())

    def test_service_completes_greenhouse_email_verification_from_gmail_code(self) -> None:
        class FakeEmailCodeClient:
            def is_enabled(self) -> bool:
                return True

            def poll_for_greenhouse_code(self, *, recipient_email: str, requested_at):
                return "AB12CD34"

        class VerificationGreenhouseAdapter(GreenhouseAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="blocked",
                    current_url=page.url,
                    blocker=Blocker(
                        reason="email_verification_required",
                        field_name="email_verification",
                        field_type="verification_code",
                        question_text="Enter verification code",
                        details={"digits": 8},
                    ),
                    steps=[],
                    adapter_name=self.adapter_name,
                )

        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1", easy_apply=False)
        with patch("job_hunter.tailoring.service._render_markdown_pdf", side_effect=self._write_fake_pdf):
            service = ApplicationService(
                settings=self.settings,
                store=self.store,
                tailoring_service=self.tailoring_service,
                browser_manager=FakeBrowserManager(page),
                greenhouse_adapter=VerificationGreenhouseAdapter(),
                email_code_client=FakeEmailCodeClient(),
            )
        run = service.submit_job(job_id=2, profile_name="default", force=True)
        self.assertEqual(run.status, "submitted")
        self.assertEqual(page.verification_code, "AB12CD34")

    def test_service_persists_gmail_verification_error_when_polling_fails(self) -> None:
        class FailingEmailCodeClient:
            def is_enabled(self) -> bool:
                return True

            def poll_for_greenhouse_code(self, *, recipient_email: str, requested_at):
                raise RuntimeError("Gmail API request failed: 403 SERVICE_DISABLED")

        class VerificationGreenhouseAdapter(GreenhouseAdapter):
            def submit(self, *, page, resolver, context):
                return SubmitResult(
                    status="blocked",
                    current_url=page.url,
                    blocker=Blocker(
                        reason="email_verification_required",
                        field_name="email_verification",
                        field_type="verification_code",
                        question_text="Enter verification code",
                        details={"digits": 8},
                    ),
                    steps=[],
                    adapter_name=self.adapter_name,
                )

        page = FakePage(url="https://boards.greenhouse.io/acme/jobs/1", easy_apply=False)
        with patch("job_hunter.tailoring.service._render_markdown_pdf", side_effect=self._write_fake_pdf):
            service = ApplicationService(
                settings=self.settings,
                store=self.store,
                tailoring_service=self.tailoring_service,
                browser_manager=FakeBrowserManager(page),
                greenhouse_adapter=VerificationGreenhouseAdapter(),
                email_code_client=FailingEmailCodeClient(),
            )
        run = service.submit_job(job_id=2, profile_name="default", force=True)
        self.assertEqual(run.status, "blocked")
        shown = service.show_run(run.application_run_id)
        self.assertEqual(
            shown["blocked_payload"]["details"]["gmail_verification_error"],
            "Gmail API request failed: 403 SERVICE_DISABLED",
        )
        self.assertEqual(shown["steps"][-1]["step_key"], "greenhouse:email_verification:gmail")
        self.assertEqual(shown["steps"][-1]["status"], "failed")

    def test_extract_verification_code_returns_recent_8_char_code(self) -> None:
        text = "Hi Gabriel, Copy and paste this code into the security code field on your application: oKGwtMpC"
        self.assertEqual(extract_verification_code(text), "oKGwtMpC")

    def test_resume_retries_blocked_run(self) -> None:
        blocked_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "favorite_snack", "question_text": "Favorite snack", "field_type": "text", "required": True}],
            confirmation={},
        )
        service = self._service(blocked_page)
        blocked = service.submit_job(job_id=1, profile_name="default", force=False)
        self.assertEqual(blocked.status, "blocked")

        resumed_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
            confirmation={"message": "ok"},
        )
        service.browser_manager = FakeBrowserManager(resumed_page)
        resumed = service.resume(application_run_id=blocked.application_run_id)
        self.assertEqual(resumed.status, "submitted")

    def test_resume_retries_manual_gate_run_marked_applying(self) -> None:
        blocked_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "favorite_snack", "question_text": "Favorite snack", "field_type": "text", "required": True}],
            confirmation={},
        )
        service = self._service(blocked_page)
        blocked = service.submit_job(job_id=1, profile_name="default", force=False)
        self.store.update_application_run(
            blocked.application_run_id,
            status="applying",
            blocked_reason="manual_checkpoint_required",
        )

        resumed_page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
            confirmation={"message": "ok"},
        )
        service.browser_manager = FakeBrowserManager(resumed_page)
        resumed = service.resume(application_run_id=blocked.application_run_id)
        self.assertEqual(resumed.status, "submitted")

    def test_list_and_show_render_blocker_and_confirmation(self) -> None:
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
            confirmation={"message": "Submitted"},
        )
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=False)
        runs = service.list_runs(status="submitted", limit=5)
        shown = service.show_run(run.application_run_id)
        self.assertEqual(runs[0]["status"], "submitted")
        self.assertEqual(shown["confirmation_payload"]["message"], "Submitted")

    def test_cli_show_json_and_notifications_disabled(self) -> None:
        page = FakePage(
            url="https://www.linkedin.com/jobs/view/1",
            fields=[{"field_name": "identity.email", "question_text": "Email", "field_type": "text", "required": True}],
            confirmation={"message": "Submitted"},
        )
        service = self._service(page)
        run = service.submit_job(job_id=1, profile_name="default", force=False)
        buffer = io.StringIO()
        with patch("job_hunter.apply_jobs.load_settings", return_value=self.settings):
            with patch("job_hunter.apply_jobs.build_application_service", return_value=service):
                with patch("sys.argv", ["apply_jobs.py", "show", "--application-id", str(run.application_run_id), "--format", "json"]):
                    from job_hunter.apply_jobs import main

                    with redirect_stdout(buffer):
                        rc = main()
        self.assertEqual(rc, 0)
        payload = json.loads(buffer.getvalue())
    def test_ashby_adapter_matches_relative_date_availability(self) -> None:
        adapter = AshbyAdapter()
        labels = [
            "Immediately",
            "In 1-2 weeks",
            "Two weeks",
            "One month",
            "One month +",
            "Flexible",
        ]
        self.assertEqual(
            adapter._matching_option_labels(labels, "06/01/2027", multiple=False),
            ["One month +"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["Immediate", "1-2 weeks", "2-4 weeks", "> 1 month"], "06/01/2027", multiple=False),
            ["> 1 month"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["Immediately", "Flexible"], "06/01/2027", multiple=False),
            ["Flexible"],
        )
        self.assertEqual(
            adapter._matching_option_labels(labels, "Immediately", multiple=False),
            ["Immediately"],
        )

    def test_ashby_adapter_matches_experience_range_brackets(self) -> None:
        adapter = AshbyAdapter()
        labels = ["0-2 years", "3-5 years", "6-10 years", "11+ years"]
        self.assertEqual(
            adapter._matching_option_labels(labels, "3", multiple=False),
            ["3-5 years"],
        )
        self.assertEqual(
            adapter._matching_option_labels(labels, "3 years", multiple=False),
            ["3-5 years"],
        )
        self.assertEqual(
            adapter._matching_option_labels(labels, "6", multiple=False),
            ["6-10 years"],
        )
        self.assertEqual(
            adapter._matching_option_labels(labels, "15", multiple=False),
            ["11+ years"],
        )

    def test_ashby_adapter_matches_demographic_safe_skips(self) -> None:
        adapter = AshbyAdapter()
        labels = ["Male", "Female", "Prefer not to say"]
        self.assertEqual(
            adapter._matching_option_labels(labels, "Decline to state", multiple=False),
            ["Prefer not to say"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["Yes", "No", "I do not wish to answer"], "Prefer not to answer", multiple=False),
            ["I do not wish to answer"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["Skip (No answer)"], "Skip", multiple=False),
            ["Skip (No answer)"],
        )

    def test_ashby_adapter_matches_location_options(self) -> None:
        adapter = AshbyAdapter()
        labels = ["San Francisco, CA (Hybrid)", "New York, NY (Hybrid)", "Remote (US)"]
        self.assertEqual(
            adapter._matching_option_labels(labels, "San Francisco, California", multiple=False),
            ["San Francisco, CA (Hybrid)"],
        )
        self.assertEqual(
            adapter._matching_option_labels(["San Francisco Office", "London Office"], "San Francisco, CA", multiple=False),
            ["San Francisco Office"],
        )

    def test_answer_resolver_llm_fallback_invoked_and_persisted(self) -> None:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        resolver = AnswerResolver(
            profile=profile,
            answers=answers,
            profile_name="default",
            profile_root=str(self.profile_root),
            apply_anthropic_model="claude-3-5-sonnet-20241022",
            enable_llm_fallback=True,
            job_metadata={"company": "Acme AI", "title": "Software Engineer"},
        )

        mock_tool_use = MagicMock()
        mock_tool_use.type = "tool_use"
        mock_tool_use.name = "submit_application_answer"
        mock_tool_use.input = {
            "answer": "I engineered a distributed event extraction pipeline with Kafka and Spark, catching 95% of invalid records at ingress.",
            "rationale": "Grounded in EPAM Baker Hughes experience.",
        }
        mock_message = MagicMock()
        mock_message.content = [mock_tool_use]

        novel_question = "Tell us about a technical architecture you designed that handled scale or high throughput."

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            with patch("anthropic.Anthropic") as mock_anthropic:
                mock_client = mock_anthropic.return_value
                mock_client.messages.create.return_value = mock_message

                resolution = resolver.resolve(question_text=novel_question, field_type="textarea")

                self.assertEqual(
                    resolution.answer,
                    "I engineered a distributed event extraction pipeline with Kafka and Spark, catching 95% of invalid records at ingress.",
                )
                self.assertEqual(resolution.source, "llm:anthropic:claude-3-5-sonnet-20241022")

        answers_file = self.profile_root / "default" / "application_answers.json"
        persisted = json.loads(answers_file.read_text(encoding="utf-8"))
        saved_rules = [r for r in persisted["question_overrides"] if r["pattern"] == novel_question]
        self.assertEqual(len(saved_rules), 1)
        self.assertEqual(saved_rules[0]["answer"], resolution.answer)

        subsequent = resolver.resolve(question_text=novel_question)
        self.assertEqual(subsequent.source, "override:exact")
        self.assertEqual(subsequent.answer, resolution.answer)

    def test_ashby_adapter_fills_novel_prompt_with_llm_fallback(self) -> None:
        adapter = AshbyAdapter()
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        resolver = AnswerResolver(
            profile=profile,
            answers=answers,
            profile_name="default",
            profile_root=str(self.profile_root),
            apply_anthropic_model="claude-3-5-sonnet-20241022",
            enable_llm_fallback=True,
            job_metadata={"company": "Serval", "title": "Staff Engineer"},
        )

        mock_tool_use = MagicMock()
        mock_tool_use.type = "tool_use"
        mock_tool_use.name = "submit_application_answer"
        mock_tool_use.input = {
            "answer": "Python, TypeScript, Go, PyTorch, Kafka, Spark, Docker, AWS.",
            "rationale": "Core technical languages and distributed systems.",
        }
        mock_message = MagicMock()
        mock_message.content = [mock_tool_use]

        page = FakePage(
            url="https://jobs.ashbyhq.com/serval/job-id/application",
            fields=[
                {"field_name": "_systemfield_name", "question_text": "Name", "field_type": "text", "required": True},
                {"field_name": "_systemfield_email", "question_text": "Email", "field_type": "text", "required": True},
                {"field_name": "_systemfield_resume", "question_text": "Resume", "field_type": "file", "required": True},
                {
                    "field_name": "technical_areas",
                    "question_text": "What are your strongest programming languages and technical areas?",
                    "field_type": "textarea",
                    "required": True,
                    "current_value": "",
                },
            ],
            confirmation={"application_id": "ashby-999"},
            easy_apply=False,
            greenhouse=False,
            icims=False,
            ashby=True,
        )

        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}):
            with patch("anthropic.Anthropic") as mock_anthropic:
                mock_client = mock_anthropic.return_value
                mock_client.messages.create.return_value = mock_message

                result = adapter.submit(page=page, resolver=resolver, context=self._adapter_context())

                self.assertEqual(result.status, "submitted")
                self.assertEqual(page.values["technical_areas"], "Python, TypeScript, Go, PyTorch, Kafka, Spark, Docker, AWS.")
                self.assertTrue(page.submitted)

    def test_answer_resolver_resolves_university_prompt(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve(question_text="University", field_type="text")
        self.assertEqual(resolution.answer, "Example University")
        self.assertEqual(resolution.source, "structured:education.school")

    def test_answer_resolver_resolves_work_authorization_prompt_and_ashby_matching(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve(
            question_text="Your authorization to work in the country where you live.",
            field_type="radio-group",
        )
        self.assertEqual(resolution.answer, "Yes")
        self.assertEqual(resolution.source, "structured:work_authorization.us_work_authorized")

        options = [
            "I am authorized to work in the country due to my nationality",
            "I am authorized to work in the country based on a valid work permit and do not need a company to sponsor my visa",
            "I am authorized to work in the country based on a valid work permit which needs to be sponsored by the company I work for",
            "I am not authorized to work in the country and need visa support",
        ]
        matched = AshbyAdapter._matching_option_labels(options, resolution.answer, multiple=False)
        self.assertEqual(matched, ["I am authorized to work in the country due to my nationality"])

    def test_answer_resolver_resolves_notice_period_prompt(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve(question_text="What is your notice period to begin working with Exegy?")
        self.assertEqual(resolution.answer, "Immediately")
        self.assertEqual(resolution.source, "policy:availability.notice_period")

        labels = ["Available Immediately", "2 - 4 weeks", "4 - 8 weeks", "8 weeks +"]
        matched = AshbyAdapter._matching_option_labels(labels, resolution.answer, multiple=False)
        self.assertEqual(matched, ["Available Immediately"])

    def _service(self, page: FakePage) -> ApplicationService:
        with patch("job_hunter.tailoring.service._render_markdown_pdf", side_effect=self._write_fake_pdf):
            return ApplicationService(
                settings=self.settings,
                store=self.store,
                tailoring_service=self.tailoring_service,
                browser_manager=FakeBrowserManager(page),
            )

    def _resolver(self) -> AnswerResolver:
        profile, answers = load_application_inputs(str(self.profile_root), "default")
        return AnswerResolver(profile=profile, answers=answers)

    def _adapter_context(self):
        with patch("job_hunter.tailoring.service._render_markdown_pdf", side_effect=self._write_fake_pdf):
            artifact = self.tailoring_service.generate_for_job(job_id=1, profile_name="default")
        row = self.store.get_tailoring_artifact(artifact.artifact_id)
        service = self._service(FakePage(url="https://example.com"))
        return service._build_adapter_context(load_application_inputs(str(self.profile_root), "default")[0], str(row["output_dir"]))

    def _write_profile(self, profile_name: str) -> None:
        profile_dir = self.profile_root / profile_name
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / "resume.md").write_text("# Resume\n", encoding="utf-8")
        (profile_dir / "cover_letter.md").write_text("# Cover Letter\n", encoding="utf-8")
        (self.profile_root / "default").mkdir(parents=True, exist_ok=True)
        (self.profile_root / "default" / "preferences.md").write_text("Prefer ML roles.\n", encoding="utf-8")
        (profile_dir / "application_profile.json").write_text(
            json.dumps(
                {
                    "identity": {
                        "full_name": "Ada Lovelace",
                        "email": "ada@example.com",
                        "phone": "555-0100",
                        "city": "New York",
                        "region": "NY",
                        "country": "USA",
                        "linkedin_url": "https://linkedin.com/in/ada",
                        "github_url": "https://github.com/ada",
                        "portfolio_url": "https://ada.dev",
                    },
                    "work_authorization": {
                        "us_work_authorized": True,
                        "requires_future_sponsorship": False,
                        "cpt": False,
                        "opt": True,
                    },
                    "education": {
                        "school": "Example University",
                        "degree": "BS",
                        "major": "Computer Science",
                        "graduation_date": "2027-05",
                        "gpa": "3.9",
                    },
                    "employment": {
                        "current_company": "Example Co",
                        "current_title": "Research Intern",
                        "years_experience": "2",
                    },
                    "uploads": {},
                    "preferences": {
                        "salary_min_usd": "50000",
                        "remote_ok": True,
                        "relocation_ok": True,
                    },
                }
            ),
            encoding="utf-8",
        )
        (profile_dir / "application_answers.json").write_text(
            json.dumps(
                {
                    "question_overrides": [
                        {
                            "match_type": "exact",
                            "pattern": "are you willing to complete a background check?",
                            "answer": "Yes",
                        },
                        {
                            "match_type": "contains",
                            "pattern": "hear about us",
                            "answer": "LinkedIn",
                        },
                        {
                            "match_type": "regex",
                            "pattern": "pronouns?",
                            "answer": "They/them",
                        },
                    ],
                    "field_defaults": {
                        "gender": "Male",
                        "race_ethnicity": "Hispanic or Latino",
                        "veteran_status": False,
                        "disability_status": False,
                    },
                }
            ),
            encoding="utf-8",
        )

    def test_resolver_criminal_history_with_expunged_does_not_match_ged(self) -> None:
        resolver = self._resolver()
        resolution = resolver.resolve_for_portal(
            portal="workday",
            question_text='Have you ever been convicted of a crime other than a traffic violation? Applicants should not respond "Yes" for convictions ordered expunged, sealed or impounded.',
            field_name="convicted_crime",
            field_type="listbox-button",
        )
        self.assertEqual(resolution.answer, "No")
        self.assertEqual(resolution.source, "policy:criminal_history")

    def _write_fake_pdf(self, markdown_text: str, output_path: Path, title: str) -> None:
        output_path.write_bytes(b"%PDF-1.4\n%fake\n")


def make_settings(db_path: str, profile_root: str, output_root: str) -> Settings:
    return Settings(
        db_path=db_path,
        poll_interval_minutes=15,
        request_timeout_seconds=10,
        use_arbeitnow=False,
        use_remotive=False,
        use_themuse=False,
        use_greenhouse=False,
        use_lever=False,
        use_rss=False,
        use_github_repos=False,
        use_ashby=False,
        use_handshake=False,
        use_usajobs=False,
        use_adzuna=False,
        min_relevance_score=3.0,
        min_eligibility_confidence=0.4,
        notify_on_ambiguous_eligibility=True,
        max_posting_age_days=7,
        telegram_bot_token=None,
        telegram_chat_id=None,
        themuse_pages=2,
        greenhouse_boards=[],
        lever_companies=[],
        rss_feeds=[],
        github_repo_readmes=[],
        ashby_boards=[],
        handshake_search_urls=[],
        title_blacklist_patterns=[],
        data_role_title_patterns=[],
        non_data_title_patterns=[],
        policy_reject_patterns=[],
        min_data_signal_count=2,
        greenhouse_token_file=None,
        lever_token_file=None,
        rss_feed_file=None,
        greenhouse_quarantine_file=None,
        lever_quarantine_file=None,
        rss_quarantine_file=None,
        source_failure_quarantine_threshold=2,
        source_restore_success_threshold=2,
        source_probe_limit_per_run=5,
        handshake_profile_dir=".handshake-profile",
        handshake_headless=True,
        handshake_max_results=25,
        handshake_page_timeout_seconds=30,
        handshake_fetch_details=True,
        usajobs_user_agent=None,
        usajobs_auth_key=None,
        usajobs_results_per_page=250,
        adzuna_app_id=None,
        adzuna_app_key=None,
        adzuna_country="us",
        adzuna_pages=2,
        tailoring_profile_root=profile_root,
        tailoring_output_root=str(Path(output_root) / "tailoring"),
        tailoring_provider="anthropic",
        tailoring_anthropic_model="claude-fake",
        tailoring_batch_default_limit=10,
        apply_provider="anthropic",
        apply_anthropic_model="claude-fake",
        apply_browser_profile_dir=str(Path(output_root) / "browser"),
        apply_headless=True,
        apply_page_timeout_seconds=30,
        apply_batch_default_limit=5,
        apply_output_root=str(Path(output_root) / "applications"),
        apply_gmail_verification_enabled=False,
        apply_gmail_access_token=None,
        apply_gmail_refresh_token=None,
        apply_gmail_client_id=None,
        apply_gmail_client_secret=None,
        apply_gmail_poll_timeout_seconds=30,
        apply_gmail_poll_interval_seconds=1,
        apply_gmail_sender_filter="greenhouse",
        use_linkedin=True,
        linkedin_search_urls=[],
        linkedin_profile_dir=str(Path(output_root) / "linkedin-profile"),
        linkedin_headless=True,
        linkedin_max_results=25,
        linkedin_page_timeout_seconds=30,
        linkedin_fetch_details=True,
    )
