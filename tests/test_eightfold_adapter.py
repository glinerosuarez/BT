from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from job_hunter.apply.adapters.base import AdapterContext
from job_hunter.apply.adapters.eightfold import EightfoldAdapter
from job_hunter.apply.browser import BrowserManager
from job_hunter.apply.profile_loader import load_application_inputs
from job_hunter.apply.resolver import AnswerResolver
from job_hunter.config import load_settings


class _FakeLocator:
    def __init__(self, page, selector: str, *, exists: bool = True) -> None:
        self.page = page
        self.selector = selector
        self._exists = exists

    def count(self) -> int:
        return 1 if self._exists else 0

    def is_visible(self) -> bool:
        return self._exists

    def click(self) -> None:
        self.page.clicked.append(self.selector)

    def select_option(self, *, label: str = "", value: str = "") -> None:
        self.page.selected[self.selector] = label or value

    def set_input_files(self, path: str) -> None:
        self.page.uploaded[self.selector] = path

    def inner_text(self, timeout: int = 0) -> str:
        return self.page._body_text

    @property
    def first(self):
        return self


class _FakeEightfoldPage:
    def __init__(
        self,
        *,
        url: str,
        body_text: str = "",
        steps_fields: list[list[dict[str, object]]] | None = None,
        has_login_wall: bool = False,
        job_closed: bool = False,
        confirmation: dict[str, object] | None = None,
    ) -> None:
        self.url = url
        self._body_text = body_text
        self._steps_fields = list(steps_fields or [[]])
        self._step_idx = 0
        self._has_login_wall = has_login_wall
        self._job_closed = job_closed
        self._confirmation = confirmation or {}
        self.filled: dict[str, str] = {}
        self.selected: dict[str, str] = {}
        self.uploaded: dict[str, str] = {}
        self.clicked: list[str] = []
        self._submitted = False

    def content(self) -> str:
        return self._body_text

    def locator(self, selector: str) -> _FakeLocator:
        if selector == "input[type='file']":
            return _FakeLocator(self, selector, exists=not self._submitted)
        if selector == "body" or "data-jobhunter-eightfold-index" in selector:
            return _FakeLocator(self, selector, exists=True)
        return _FakeLocator(self, selector, exists=False)

    def fill(self, selector: str, value: str) -> None:
        self.filled[selector] = value

    def wait_for_timeout(self, ms: int) -> None:
        pass

    def wait_for_selector(self, selector: str, timeout: int = 0) -> None:
        pass

    def detect_login_wall(self) -> bool:
        return self._has_login_wall

    def detect_job_closed(self) -> bool:
        return self._job_closed

    def extract_fields(self) -> list[dict[str, object]]:
        if self._submitted:
            return []
        return list(self._steps_fields[min(self._step_idx, len(self._steps_fields) - 1)])

    def next_action(self) -> str:
        if self._step_idx < len(self._steps_fields) - 1:
            return "next"
        return "submit"

    def click_button(self, labels: tuple[str, ...]) -> bool:
        self.clicked.append("|".join(labels))
        if "Next" in labels and self._step_idx < len(self._steps_fields) - 1:
            self._step_idx += 1
            return True
        if "Submit" in labels:
            self._submitted = True
            return True
        return False

    def extract_confirmation(self) -> dict[str, object]:
        if self._submitted:
            return self._confirmation or {"message": "Application Submitted", "url": self.url}
        return {}


class EightfoldAdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = EightfoldAdapter()
        profile, answers = load_application_inputs("profiles", "backend")
        self.resolver = AnswerResolver(profile=profile, answers=answers)
        self.tmp = tempfile.TemporaryDirectory()
        resume = Path(self.tmp.name) / "resume.pdf"
        cover = Path(self.tmp.name) / "cover_letter.pdf"
        resume.write_bytes(b"%PDF-1.4\n")
        cover.write_bytes(b"%PDF-1.4\n")
        self.context = AdapterContext(
            resume_pdf_path=str(resume),
            cover_letter_pdf_path=str(cover),
            output_dir=Path(self.tmp.name),
            profile=profile,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_is_eightfold_target(self) -> None:
        self.assertTrue(self.adapter.is_eightfold_target("https://apply.careers.microsoft.com/careers/job/1970393557074534"))
        self.assertTrue(self.adapter.is_eightfold_target("https://acme.eightfold.ai/careers/apply?pid=123"))
        self.assertFalse(self.adapter.is_eightfold_target("https://apply.careers.microsoft.com/static/offer.pdf"))
        self.assertFalse(self.adapter.is_eightfold_target("https://jobs.ashbyhq.com/illumio/123"))

    def test_detects_closed_job(self) -> None:
        page = _FakeEightfoldPage(
            url="https://apply.careers.microsoft.com/careers/job/1970393557074534",
            body_text="No longer accepting applications.",
            job_closed=True,
        )
        result = self.adapter.submit(page=page, resolver=self.resolver, context=self.context)
        self.assertEqual(result.status, "blocked")
        self.assertIsNotNone(result.blocker)
        self.assertEqual(result.blocker.reason, "job_closed")

    def test_blocks_on_sso_login_gate(self) -> None:
        page = _FakeEightfoldPage(
            url="https://apply.careers.microsoft.com/careers/apply?pid=1970393557074534",
            body_text="Select a method below to Sign in. Sign in using Microsoft.",
            has_login_wall=True,
        )
        result = self.adapter.submit(page=page, resolver=self.resolver, context=self.context)
        self.assertEqual(result.status, "blocked")
        self.assertIsNotNone(result.blocker)
        self.assertEqual(result.blocker.reason, "login_wall")

    def test_submits_multistep_authenticated_form(self) -> None:
        page = _FakeEightfoldPage(
            url="https://apply.careers.microsoft.com/careers/apply?pid=1970393557074534",
            steps_fields=[
                [
                    {
                        "selector": "[data-jobhunter-eightfold-index='0']",
                        "field_name": "first_name",
                        "field_type": "text",
                        "question_text": "First Name*",
                        "required": True,
                        "current_value": "",
                    },
                ],
                [
                    {
                        "selector": "[data-jobhunter-eightfold-index='1']",
                        "field_name": "work_auth",
                        "field_type": "select-one",
                        "native_select": True,
                        "question_text": "Are you legally authorized to work in the United States?*",
                        "required": True,
                        "current_value": "",
                        "options": [{"label": "Yes", "value": "Yes"}, {"label": "No", "value": "No"}],
                    },
                ],
            ],
        )
        result = self.adapter.submit(page=page, resolver=self.resolver, context=self.context)
        self.assertEqual(result.status, "submitted")
        self.assertEqual(result.adapter_name, "eightfold")
        self.assertEqual(page.filled["[data-jobhunter-eightfold-index='0']"], "Gabriel")
        self.assertEqual(page.selected["[data-jobhunter-eightfold-index='1']"], "Yes")
        self.assertIn("input[type='file']", page.uploaded)

    def test_browser_manager_uses_dedicated_eightfold_profile_dir(self) -> None:
        settings = load_settings(load_dotenv=False)
        bm = BrowserManager(settings)
        self.assertEqual(bm._profile_dir("eightfold"), Path(settings.eightfold_profile_dir).expanduser())

    def test_application_service_routes_microsoft_eightfold_target(self) -> None:
        from unittest.mock import MagicMock
        from job_hunter.apply.service import ApplicationService

        settings = load_settings(load_dotenv=False)
        service = ApplicationService(
            settings=settings,
            store=MagicMock(),
            tailoring_service=MagicMock(),
        )
        page = _FakeEightfoldPage(
            url="https://apply.careers.microsoft.com/careers/job/1970393557074534"
        )
        job = {"source": "linkedin", "url": "https://www.linkedin.com/jobs/view/4491585191", "source_metadata": "{}"}
        adapter_name, adapter, target_url = service._resolve_adapter(
            job,
            page,
            "https://apply.careers.microsoft.com/careers/job/1970393557074534",
        )
        self.assertEqual(adapter_name, "eightfold")
        self.assertIs(adapter, service.eightfold_adapter)
        self.assertEqual(target_url, "https://apply.careers.microsoft.com/careers/job/1970393557074534")
