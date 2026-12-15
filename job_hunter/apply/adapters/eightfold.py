from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlparse

from job_hunter.apply.adapters.greenhouse import GreenhouseAdapter
from job_hunter.apply.resolver import ResolutionError
from job_hunter.apply.types import StepSnapshot, SubmitResult

_CLOSED_JOB_MARKERS = (
    "no longer accepting applications",
    "this job is no longer available",
    "this position is no longer available",
    "position has been filled",
    "job has expired",
    "requisition is closed",
)

_LOGIN_GATE_MARKERS = (
    "select a method below to sign in",
    "sign in using microsoft",
    "sign in using google",
    "sign in using linkedin",
    "first time here? create an account",
)

_CONFIRMATION_MARKERS = (
    "application submitted",
    "thank you for applying",
    "we have received your application",
    "your application has been submitted",
    "you have already applied",
    "application received",
)


class EightfoldAdapter(GreenhouseAdapter):
    """Apply adapter for Eightfold AI portals, including Microsoft Careers."""

    adapter_name = "eightfold"

    def is_eightfold_target(self, url: str, page=None) -> bool:
        if self._url_is_eightfold(url):
            return True
        if page is not None:
            checker = getattr(page, "detect_eightfold", None)
            if callable(checker):
                return bool(checker())
            page_url = str(getattr(page, "url", "") or "").strip()
            if page_url and self._url_is_eightfold(page_url):
                return True
            try:
                content = str(page.content() or "").lower()
            except Exception:
                return False
            return "eightfold" in content and "/careers/" in content
        return False

    @staticmethod
    def _url_is_eightfold(url: str) -> bool:
        parsed = urlparse((url or "").strip())
        if parsed.scheme not in {"http", "https"}:
            return False
        host = parsed.netloc.lower()
        path = parsed.path.lower()
        if path.endswith(".pdf"):
            return False
        if host == "apply.careers.microsoft.com":
            return True
        if host.endswith("microsoft.com") and "/careers/" in path:
            return True
        return host == "eightfold.ai" or host.endswith(".eightfold.ai")

    def submit(self, *, page, resolver, context) -> SubmitResult:
        steps: list[StepSnapshot] = []
        uploaded_resume = False

        for _ in range(10):
            self._wait_for_render(page)

            confirmation = self._extract_confirmation(page)
            if confirmation and not self._extract_fields(page):
                return SubmitResult(
                    status="submitted",
                    current_url=getattr(page, "url", ""),
                    confirmation_payload=confirmation,
                    steps=steps,
                    adapter_name=self.adapter_name,
                )

            if self._is_job_closed(page):
                return self._blocked(
                    "job_closed",
                    page,
                    steps,
                    question_text="Eightfold job requisition is closed.",
                    details={"current_url": getattr(page, "url", "")},
                )

            if self._advance_from_job_detail(page):
                continue

            if self._has_login_wall(page):
                return self._blocked(
                    "login_wall",
                    page,
                    steps,
                    question_text="Eightfold / Microsoft SSO sign-in required in .eightfold-profile.",
                    details={"provider": "eightfold", "stage": "sso_login_gate"},
                )

            if self._has_captcha(page):
                return self._blocked("captcha", page, steps)

            if not uploaded_resume:
                if self._ensure_resume_uploaded(page, context, steps):
                    uploaded_resume = True

            blocker, _ = self._fill_required_fields(
                page=page,
                resolver=resolver,
                context=context,
                steps=steps,
            )
            if blocker is not None:
                return blocker

            action = self._next_action(page)
            if action == "submit":
                if not self._click_button(page, ("Submit Application", "Submit application", "Submit")):
                    return self._blocked("submit_button_missing", page, steps)
                for _ in range(12):
                    self._wait(page, 1000)
                    if self._has_captcha(page):
                        return self._blocked("captcha", page, steps)
                    confirmation = self._extract_confirmation(page)
                    if confirmation:
                        return SubmitResult(
                            status="submitted",
                            current_url=getattr(page, "url", ""),
                            confirmation_payload=confirmation,
                            steps=steps,
                            adapter_name=self.adapter_name,
                        )
                return self._blocked("ambiguous_confirmation", page, steps)

            if action == "next":
                if not self._click_button(page, ("Next", "Continue", "Save and Continue", "Save & Continue", "Review")):
                    return self._blocked("navigation_button_missing", page, steps)
                steps.append(
                    StepSnapshot(
                        step_key=f"eightfold:next:{len(steps)}",
                        step_label="Advance application step",
                        status="completed",
                    )
                )
                self._wait(page, 2500)
                continue

            return self._blocked("unsupported_widget", page, steps)

        return self._blocked("navigation_limit_exceeded", page, steps)

    @staticmethod
    def _wait(page, ms: int) -> None:
        wait = getattr(page, "wait_for_timeout", None)
        if callable(wait):
            wait(ms)

    def _wait_for_render(self, page) -> None:
        if hasattr(page, "wait_for_selector"):
            try:
                page.wait_for_selector("input, select, textarea, button, [role='button']", timeout=8000)
            except Exception:
                pass
        self._wait(page, 1500)

    def _is_job_closed(self, page) -> bool:
        detector = getattr(page, "detect_job_closed", None)
        if callable(detector):
            return bool(detector())
        text = self._body_text(page).lower()
        return any(marker in text for marker in _CLOSED_JOB_MARKERS)

    def _has_login_wall(self, page) -> bool:
        checker = getattr(page, "detect_login_wall", None)
        if callable(checker):
            return bool(checker())
        current_url = str(getattr(page, "url", "") or "").lower()
        host = urlparse(current_url).netloc
        if any(idp in host for idp in ("login.microsoftonline.com", "login.live.com", "b2clogin.com")):
            return True
        text = self._body_text(page).lower()
        return any(marker in text for marker in _LOGIN_GATE_MARKERS)

    def _has_captcha(self, page) -> bool:
        checker = getattr(page, "detect_captcha", None)
        if callable(checker):
            return bool(checker())
        if not hasattr(page, "locator"):
            return False
        try:
            return bool(
                page.locator(
                    "iframe[title*='recaptcha challenge' i]:visible, "
                    "iframe[title*='hcaptcha challenge' i]:visible, "
                    "iframe[src*='challenges.cloudflare.com']:visible"
                ).count()
            )
        except Exception:
            return False

    def _advance_from_job_detail(self, page) -> bool:
        """Navigate from an Eightfold job listing page to its apply route."""
        if callable(getattr(page, "extract_fields", None)):
            return False
        current_url = str(getattr(page, "url", "") or "")
        parsed = urlparse(current_url)
        path = parsed.path.rstrip("/")
        if "/careers/apply" in path.lower():
            return False
        match = re.search(r"/careers/job/(\d+)", path, re.IGNORECASE)
        if hasattr(page, "locator"):
            for selector in (
                "button[data-test-id='apply-button']:visible",
                "a[href*='/careers/apply']:visible",
                "button:has-text('Apply Now'):visible",
                "button:has-text('Apply'):visible",
                "a:has-text('Apply'):visible",
            ):
                try:
                    btn = page.locator(selector).first
                    if btn.count() > 0:
                        btn.click()
                        self._wait(page, 2500)
                        return True
                except Exception:
                    continue
        if match and hasattr(page, "goto"):
            apply_url = urljoin(current_url, f"/careers/apply?pid={match.group(1)}")
            page.goto(apply_url, wait_until="domcontentloaded")
            self._wait(page, 2500)
            return True
        return False

    def _ensure_resume_uploaded(self, page, context, steps: list[StepSnapshot]) -> bool:
        resume_path = getattr(context, "resume_pdf_path", "")
        if not resume_path or not hasattr(page, "locator"):
            return False
        try:
            file_inputs = page.locator("input[type='file']")
            if file_inputs.count() == 0:
                return False
            file_inputs.first.set_input_files(resume_path)
            self._wait(page, 3000)
            steps.append(
                StepSnapshot(
                    step_key="upload:resume",
                    step_label="Upload document",
                    status="completed",
                    field_name="resume",
                    field_type="file",
                    question_text="Resume/CV",
                    answer_source="artifact",
                    answer_value=resume_path,
                )
            )
            return True
        except Exception:
            return False

    def _fill_required_fields(self, *, page, resolver, context, steps: list[StepSnapshot]) -> tuple[SubmitResult | None, int]:
        filled_count = 0
        for field in self._extract_fields(page):
            question_text = str(field.get("question_text") or field.get("label") or field.get("field_name") or "").strip()
            field_name = str(field.get("field_name") or "")
            field_type = str(field.get("field_type") or "text")
            required = bool(field.get("required", True))
            current_value = self._normalized_current_value(
                field_type=field_type,
                current_value=str(field.get("current_value") or ""),
            )
            if current_value or field_type == "file":
                continue

            options = [
                str(opt.get("label") or opt.get("value") or "").strip()
                for opt in (field.get("options") or [])
                if isinstance(opt, dict) and str(opt.get("label") or opt.get("value") or "").strip()
            ] or None

            try:
                resolution = resolver.resolve(
                    question_text=question_text,
                    field_name=field_name,
                    field_type=field_type,
                    options=options,
                )
            except ResolutionError as exc:
                if required:
                    return (
                        self._blocked(
                            exc.blocker.reason,
                            page,
                            steps,
                            field_name=field_name,
                            field_type=field_type,
                            question_text=question_text,
                            details=exc.blocker.details,
                        ),
                        filled_count,
                    )
                continue

            if not required and not resolution.answer:
                continue

            try:
                self._set_field(page, field, resolution.answer)
            except RuntimeError as exc:
                if required:
                    return (
                        self._blocked(
                            "field_interaction_failed",
                            page,
                            steps,
                            field_name=field_name,
                            field_type=field_type,
                            question_text=question_text,
                            details={"message": str(exc)},
                        ),
                        filled_count,
                    )
                continue

            steps.append(
                StepSnapshot(
                    step_key=f"eightfold:{field_name or question_text}",
                    step_label="Fill field",
                    status="completed",
                    field_name=field_name,
                    field_type=field_type,
                    question_text=question_text,
                    answer_source=resolution.source,
                    answer_value=resolution.answer,
                )
            )
            filled_count += 1
        return None, filled_count

    def _extract_fields(self, page) -> list[dict[str, object]]:
        extractor = getattr(page, "extract_fields", None)
        if callable(extractor):
            return list(extractor())
        if not hasattr(page, "evaluate"):
            return []
        try:
            fields = page.evaluate(
                """
                () => {
                  const isVisible = (el) => {
                    if (!el) return false;
                    const style = window.getComputedStyle(el);
                    if (style.display === 'none' || style.visibility === 'hidden') return false;
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                  };
                  const labelFor = (el) => {
                    const id = el.getAttribute('id');
                    if (id) {
                      const lbl = document.querySelector(`label[for="${CSS.escape(id)}"]`);
                      if (lbl && lbl.textContent.trim()) return lbl.textContent.trim();
                    }
                    const container = el.closest('[role="group"], .form-group, .field-wrapper, fieldset, div');
                    const lbl = container ? container.querySelector('label, legend') : null;
                    if (lbl && lbl.textContent.trim()) return lbl.textContent.trim();
                    return (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.getAttribute('name') || '').trim();
                  };
                  const results = [];
                  let idx = 0;
                  for (const el of Array.from(document.querySelectorAll('input, textarea, select'))) {
                    const type = (el.getAttribute('type') || '').toLowerCase();
                    if (['hidden', 'submit', 'button', 'reset'].includes(type)) continue;
                    if (type !== 'file' && !isVisible(el)) continue;
                    const q = labelFor(el);
                    const req = Boolean(el.required || el.getAttribute('aria-required') === 'true' || q.includes('*'));
                    const key = `jobhunter-eightfold-${idx++}`;
                    el.setAttribute('data-jobhunter-eightfold-index', key);
                    const selector = `[data-jobhunter-eightfold-index="${key}"]`;
                    if (el.tagName === 'SELECT') {
                      const opts = Array.from(el.options || []).map(o => ({ label: (o.textContent || '').trim(), value: (o.value || '').trim() })).filter(o => o.label);
                      const cur = el.selectedOptions && el.selectedOptions[0] ? (el.selectedOptions[0].textContent || '').trim() : '';
                      results.push({ selector, field_name: el.name || el.id || q, field_type: 'select-one', native_select: true, question_text: q, required: req, current_value: cur, options: opts });
                    } else if (type === 'checkbox') {
                      results.push({ selector, field_name: el.name || el.id || q, field_type: 'checkbox', question_text: q, required: req, current_value: el.checked ? 'true' : '' });
                    } else if (type === 'file') {
                      results.push({ selector, field_name: el.name || el.id || 'resume', field_type: 'file', question_text: q || 'Resume', required: req, current_value: '' });
                    } else {
                      const isCombobox = el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list';
                      results.push({
                        selector,
                        field_name: el.name || el.id || q,
                        field_type: isCombobox ? 'select-one' : (el.tagName === 'TEXTAREA' ? 'textarea' : 'text'),
                        question_text: q,
                        required: req,
                        current_value: (el.value || '').trim(),
                      });
                    }
                  }
                  return results;
                }
                """
            )
            return list(fields or [])
        except Exception:
            return []

    def _set_field(self, page, field: dict[str, object], value: str) -> None:
        selector = str(field.get("selector") or "")
        field_type = str(field.get("field_type") or "text")
        if field_type == "select-one" and field.get("native_select") and hasattr(page, "locator"):
            locator = page.locator(selector).first
            try:
                locator.select_option(label=value)
                self._wait(page, 200)
                return
            except Exception:
                pass
            try:
                locator.select_option(value=value)
                self._wait(page, 200)
                return
            except Exception:
                pass
        super()._set_field(page, field, value)

    def _next_action(self, page) -> str:
        detector = getattr(page, "next_action", None)
        if callable(detector):
            return str(detector() or "")
        for label in ("Submit Application", "Submit application", "Submit"):
            if self._has_visible_button(page, label):
                return "submit"
        for label in ("Next", "Continue", "Save and Continue", "Save & Continue", "Review"):
            if self._has_visible_button(page, label):
                return "next"
        return ""

    @staticmethod
    def _has_visible_button(page, text: str) -> bool:
        if not hasattr(page, "locator"):
            return False
        try:
            btn = page.locator(f"button:has-text('{text}'):visible, input[type='submit'][value*='{text}' i]:visible").first
            return btn.count() > 0
        except Exception:
            return False

    @staticmethod
    def _click_button(page, labels: tuple[str, ...]) -> bool:
        clicker = getattr(page, "click_button", None)
        if callable(clicker):
            return bool(clicker(labels))
        if not hasattr(page, "locator"):
            return False
        for label in labels:
            try:
                btn = page.locator(f"button:has-text('{label}'):visible, input[type='submit'][value*='{label}' i]:visible").first
                if btn.count() > 0:
                    btn.click()
                    return True
            except Exception:
                continue
        return False

    def _extract_confirmation(self, page) -> dict[str, object]:
        extractor = getattr(page, "extract_confirmation", None)
        if callable(extractor):
            return dict(extractor() or {})
        text = self._body_text(page).lower()
        for marker in _CONFIRMATION_MARKERS:
            if marker in text:
                return {"message": marker.title(), "url": getattr(page, "url", "")}
        return {}

    @staticmethod
    def _body_text(page) -> str:
        if not hasattr(page, "locator"):
            return ""
        try:
            return str(page.locator("body").inner_text(timeout=2000) or "")
        except Exception:
            try:
                return str(page.content() or "")
            except Exception:
                return ""
