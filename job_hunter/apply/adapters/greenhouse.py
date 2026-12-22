from __future__ import annotations

import re
from urllib.parse import urlparse

from job_hunter.apply.resolver import AnswerResolver, ResolutionError
from job_hunter.apply.types import AnswerResolution, Blocker, StepSnapshot, SubmitResult

_EMPTY_SELECT_VALUES = {"", "select...", "select"}
_CONFIRMATION_MARKERS = (
    "application submitted",
    "thank you for applying",
    "your application has been submitted",
    "application received",
    "we've received your application",
    "we have received your application",
    "thank you for submitting",
    "thank you for your interest",
    "thank you for your application",
    "thanks for applying",
    "thank you",
    "call-to-action-get",
)
_MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)


class GreenhouseAdapter:
    adapter_name = "greenhouse"

    def is_greenhouse_target(self, url: str, page=None) -> bool:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        path = parsed.path.lower()
        if path.endswith(".pdf") or "cdn.greenhouse.io" in host or "deel.com" in host or "lever.co" in host or "eightfold.ai" in host or host == "apply.careers.microsoft.com":
            return False
        if page is not None:
            page_url = str(getattr(page, "url", "") or "").lower()
            if any(h in page_url for h in ("lever.co", "deel.com", "ashbyhq.com", "myworkdayjobs.com", "oraclecloud.com", "eightfold.ai", "apply.careers.microsoft.com")):
                return False
        if "greenhouse" in host or host == "grnh.se":
            return True
        if "gh_jid" in parsed.query or "gh_jid=" in url:
            return True
        checker = getattr(page, "detect_greenhouse", None) if page is not None else None
        if callable(checker) and checker():
            return True
        if page is not None and hasattr(page, "locator"):
            try:
                if page.locator('form#application_form, form[action*="greenhouse"], #app_form, #application-form, [data-mapped="greenhouse"]').count() > 0:
                    return True
                text = str(page.locator("body").inner_text() or "").lower()
                if "greenhouse" in text and ("apply for this job" in text or "submit application" in text or "attach" in text):
                    return True
            except Exception:
                pass
        return False

    def _dismiss_cookie_banner(self, page) -> None:
        if not hasattr(page, "locator"):
            return
        try:
            for selector in (
                "button:has-text('I accept')",
                "button:has-text('Accept All')",
                "button:has-text('Accept Cookies')",
                "button:has-text('Accept')",
                "button:has-text('Agree')",
                "#onetrust-accept-btn-handler",
                ".consent-modal button:has-text('accept' i)",
            ):
                btn = page.locator(selector).first
                if btn.count() > 0 and btn.is_visible():
                    btn.click()
                    page.wait_for_timeout(300)
                    break
        except Exception:
            pass
        if hasattr(page, "evaluate"):
            try:
                page.evaluate(
                    """
                    () => {
                        const modal = document.querySelector('.consent-modal, [aria-label="Cookie consent"]');
                        if (modal) modal.remove();
                        const backdrop = document.querySelector('.modal-backdrop');
                        if (backdrop) backdrop.remove();
                    }
                    """
                )
            except Exception:
                pass

    def submit(self, *, page, resolver: AnswerResolver, context) -> SubmitResult:
        current_url = str(getattr(page, "url", "") or "").lower()
        parsed_host = urlparse(current_url).netloc.lower()
        if not ("greenhouse.io" in parsed_host or parsed_host == "grnh.se" or parsed_host.endswith(".grnh.se")):
            embedded_url = self._extract_embedded_greenhouse_url(page)
            if embedded_url:
                try:
                    page.goto(embedded_url, wait_until="domcontentloaded", timeout=60000)
                    current_url = str(getattr(page, "url", "") or "").lower()
                except Exception:
                    pass
        if "error=true" in current_url:
            return self._blocked(
                "job_closed",
                page,
                [],
                question_text="Job posting is no longer available on Greenhouse.",
                details={"provider": "greenhouse", "current_url": current_url},
            )
        self._dismiss_cookie_banner(page)
        if self._has_login_wall(page):
            return self._blocked("login_wall", page, [])
        if self._has_captcha(page):
            return self._blocked("captcha", page, [])
        if self._has_unsupported_widget(page):
            return self._blocked("unsupported_widget", page, [])
        steps: list[StepSnapshot] = []
        page_wait = getattr(page, "wait_for_timeout", None)
        if callable(page_wait):
            page_wait(1000)
        if hasattr(page, "locator"):
            try:
                for _ in range(8):
                    if page.locator("input:not([type='hidden']), textarea, button[aria-haspopup='listbox']").count() > 0:
                        break
                    if callable(page_wait):
                        page_wait(500)
            except Exception:
                pass
        for _ in range(3):
            self._dismiss_cookie_banner(page)
            if hasattr(page, "evaluate"):
                try:
                    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                    if callable(page_wait):
                        page_wait(300)
                except Exception:
                    pass
            blocker, filled_count = self._fill_required_fields(page=page, resolver=resolver, context=context, steps=steps)
            if blocker is not None:
                return blocker
            if filled_count == 0:
                break
        self._submit(page)
        # Greenhouse may complete invisible reCAPTCHA and submit asynchronously
        # after the button click. Keep the page alive long enough to observe the
        # resulting confirmation state before treating it as ambiguous.
        wait = getattr(page, "wait_for_timeout", None)
        if callable(wait):
            wait(5000)
        verification_blocker = self._detect_email_verification_blocker(page)
        if verification_blocker is not None:
            return self._blocked(
                verification_blocker.reason,
                page,
                steps,
                field_name=verification_blocker.field_name,
                field_type=verification_blocker.field_type,
                question_text=verification_blocker.question_text,
                details=verification_blocker.details,
            )
        confirmation = self._extract_confirmation(page)
        if not confirmation:
            return self._blocked("ambiguous_confirmation", page, steps)
        return SubmitResult(
            status="submitted",
            current_url=getattr(page, "url", ""),
            confirmation_payload=confirmation,
            steps=steps,
            adapter_name=self.adapter_name,
        )

    def _fill_required_fields(self, *, page, resolver: AnswerResolver, context, steps: list[StepSnapshot]) -> tuple[SubmitResult | None, int]:
        filled_count = 0
        if hasattr(page, "locator"):
            try:
                current_role_cb = page.locator('input[id*="current-role"]:not(:checked), input[id*="current_role"]:not(:checked), input[name*="current_role"]:not(:checked)')
                if current_role_cb.count() > 0:
                    current_role_cb.first.check(force=True)
                    page.wait_for_timeout(300)
            except Exception:
                pass
        for field in self._extract_fields(page):
            question_text = str(field.get("question_text") or field.get("label") or field.get("field_name") or "").strip()
            field_name = str(field.get("field_name") or "")
            field_type = str(field.get("field_type") or "text")
            required = bool(field.get("required", True))
            current_value = self._normalized_current_value(field_type=field_type, current_value=str(field.get("current_value") or ""))
            if current_value:
                continue
            if not required:
                continue
            if field_type == "file":
                upload_path = self._artifact_for_field(context=context, question_text=question_text, field_name=field_name)
                if not upload_path:
                    return (
                        self._blocked(
                            "unsupported_required_document",
                            page,
                            steps,
                            field_name=field_name,
                            field_type=field_type,
                            question_text=question_text,
                            details={"message": "A job-specific document is required and no safe upload artifact is available."},
                        ),
                        filled_count,
                    )
                self._set_field(page, field, upload_path)
                steps.append(
                    StepSnapshot(
                        step_key=f"upload:{field_name or question_text}",
                        step_label="Upload document",
                        status="completed",
                        field_name=field_name,
                        field_type=field_type,
                        question_text=question_text,
                        answer_source="artifact",
                        answer_value=upload_path,
                    )
                )
                filled_count += 1
                continue
            try:
                resolution = self._resolve_field_value(
                    resolver=resolver,
                    question_text=question_text,
                    field_name=field_name,
                    field_type=field_type,
                )
            except ResolutionError as exc:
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
            try:
                self._set_field(page, field, resolution.answer, resolver=resolver)
            except RuntimeError as exc:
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
            steps.append(
                StepSnapshot(
                    step_key=f"field:{field_name or question_text}",
                    step_label="Fill required field",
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
        return page.evaluate(
            r"""
            () => {
              const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.visibility !== 'hidden' && style.display !== 'none' && rect.width > 0 && rect.height > 0;
              };
              const fields = [];
              let counter = 0;
              const labelTextFor = (el) => {
                const id = el.getAttribute('id') || '';
                const direct = id ? document.querySelector(`label[for="${id}"]`) : null;
                if (direct?.textContent) return direct.textContent.trim();
                const wrapped = el.closest('label');
                return (wrapped?.textContent || el.getAttribute('aria-label') || '').trim();
              };
              const pushField = (el, fieldType, extra = {}) => {
                if (fieldType !== 'file' && (!visible(el) || el.disabled)) return;
                if (fieldType === 'file' && el.disabled) return;
                if (el.getAttribute('aria-hidden') === 'true') return;
                if ((el.className || '').includes('requiredInput')) return;
                counter += 1;
                el.setAttribute('data-jobhunter-field-index', String(counter));
                const id = el.getAttribute('id') || '';
                const label = id ? document.querySelector(`label[for="${id}"]`) : null;
                const questionText = (extra.questionText || label?.textContent || el.getAttribute('aria-label') || '').trim();
                const currentValue = fieldType === 'checkbox'
                  ? (el.checked ? 'true' : '')
                  : (fieldType === 'select-one' || fieldType === 'listbox-button')
                  ? (
                      el.closest('.select__container')?.querySelector('.select__single-value')?.textContent ||
                      el.closest('[role="group"], .cYvzB, .qwjgb')?.querySelector('.GfJwj')?.textContent ||
                      el.getAttribute('value') ||
                      ''
                    ).trim()
                  : (el.value || '').trim();
                let fieldSelector = '';
                if (extra.selector) {
                  fieldSelector = extra.selector;
                } else if (id) {
                  fieldSelector = `[id="${id.replace(/"/g, '\\"')}"]`;
                } else if (el.getAttribute('name')) {
                  fieldSelector = `[name="${el.getAttribute('name').replace(/"/g, '\\"')}"]`;
                } else {
                  fieldSelector = `[data-jobhunter-field-index="${counter}"]`;
                }
                fields.push({
                  selector: fieldSelector,
                  field_name: extra.fieldName || el.getAttribute('name') || id || '',
                  field_type: fieldType,
                  question_text: questionText,
                  required: el.required || el.getAttribute('aria-required') === 'true' || extra.required === true,
                  current_value: currentValue,
                  checked: fieldType === 'checkbox' ? !!el.checked : undefined,
                });
              };

              const pushChoiceGroup = (fieldset, type) => {
                if (!visible(fieldset)) return;
                const inputs = Array.from(fieldset.querySelectorAll(`input[type="${type}"]`)).filter((el) => visible(el) && !el.disabled);
                if (!inputs.length) return;
                const legend = (fieldset.querySelector('legend')?.textContent || '').trim();
                const required = fieldset.getAttribute('aria-required') === 'true' || inputs.some((el) => el.required || el.getAttribute('aria-required') === 'true');
                const options = inputs.map((el, index) => {
                  counter += 1;
                  el.setAttribute('data-jobhunter-field-index', String(counter));
                  const id = el.getAttribute('id') || '';
                  const name = el.getAttribute('name') || '';
                  const val = el.getAttribute('value') || '';
                  let selector = '';
                  if (id) {
                    selector = `[id="${id.replace(/"/g, '\\"')}"]`;
                  } else if (name && val) {
                    selector = `input[name="${name.replace(/"/g, '\\"')}"][value="${val.replace(/"/g, '\\"')}"]`;
                  } else {
                    selector = `input[data-jobhunter-field-index="${counter}"]`;
                  }
                  return {
                    selector,
                    value: val.trim(),
                    label: labelTextFor(el),
                    checked: !!el.checked,
                    index,
                  };
                });
                const checkedLabels = options.filter((option) => option.checked).map((option) => option.label || option.value);
                fields.push({
                  selector: options[0]?.selector || '',
                  field_name: inputs[0]?.getAttribute('name') || fieldset.getAttribute('id') || legend,
                  field_type: type === 'radio' ? 'radio-group' : 'checkbox-group',
                  question_text: legend,
                  required,
                  current_value: checkedLabels.join(', '),
                  options,
                });
              };

              for (const el of Array.from(document.querySelectorAll('input, textarea'))) {
                const type = (el.getAttribute('type') || '').toLowerCase();
                if (type === 'hidden') continue;
                if (type === 'file') {
                  const group = el.closest('[role="group"]') || el.closest('.qwjgb') || el.parentElement;
                  const labelId = group?.getAttribute('aria-labelledby') || '';
                  const groupLabel = labelId ? document.getElementById(labelId) : null;
                  const labelEl = labelTextFor(el) || group?.querySelector('label')?.textContent;
                  pushField(el, 'file', {
                    required: el.required || el.getAttribute('aria-required') === 'true' || group?.getAttribute('aria-required') === 'true',
                    questionText: (groupLabel?.textContent || labelEl || '').trim(),
                  });
                  continue;
                }
                if (type === 'search') {
                  if (!visible(el)) continue;
                  const container = el.closest('.qwjgb') || el.closest('.KqT9e')?.parentElement || el.parentElement;
                  const hiddenInput = container?.querySelector('input[type="hidden"][id], input[type="hidden"][name]');
                  const label = container?.querySelector('label');
                  const qText = (label?.textContent || el.getAttribute('aria-label') || '').trim();
                  const fName = hiddenInput?.getAttribute('name') || hiddenInput?.getAttribute('id') || el.getAttribute('name') || el.id || '';
                  const req = hiddenInput?.required || hiddenInput?.getAttribute('aria-required') === 'true' || el.required || qText.includes('*');
                  pushField(el, 'select-one', {
                    questionText: qText,
                    fieldName: fName,
                    required: req,
                  });
                  continue;
                }
                if (el.getAttribute('role') === 'combobox') {
                  pushField(el, 'select-one');
                  continue;
                }
                if (type === 'radio') continue;
                if (type === 'checkbox') {
                  if (el.closest('fieldset')) continue;
                  pushField(el, 'checkbox');
                  continue;
                }
                if (!['', 'text', 'email', 'tel', 'number'].includes(type)) continue;
                pushField(el, 'text');
              }

              for (const fieldset of Array.from(document.querySelectorAll('fieldset'))) {
                pushChoiceGroup(fieldset, 'radio');
                pushChoiceGroup(fieldset, 'checkbox');
              }

              for (const btn of Array.from(document.querySelectorAll('button[aria-haspopup="listbox"]'))) {
                if (!visible(btn) || btn.disabled) continue;
                const group = btn.closest('[role="group"]') || btn.closest('.cYvzB') || btn.closest('.qwjgb');
                const container = btn.closest('.qwjgb') || group?.parentElement;
                const groupLabel = group?.id ? document.querySelector(`label[for="${group.id}"]`) : null;
                const label = groupLabel || container?.querySelector('label');
                const qText = (label?.textContent || btn.getAttribute('aria-label') || '').trim();
                const fName = group?.id || btn.getAttribute('name') || btn.getAttribute('aria-controls') || qText;
                const req = group?.getAttribute('aria-required') === 'true' || btn.getAttribute('aria-required') === 'true' || qText.includes('*');
                const currVal = (group?.querySelector('.GfJwj')?.textContent || '').trim();
                const selector = group?.id ? `[id="${group.id}"] button[aria-haspopup="listbox"]` : `[data-jobhunter-field-index="${counter + 1}"]`;
                pushField(btn, 'listbox-button', {
                  selector,
                  questionText: qText,
                  fieldName: fName,
                  required: req,
                  currentValue: currVal === 'Select...' ? '' : currVal,
                });
              }

              return fields;
            }
            """
        )

    def _set_field(self, page, field: dict[str, object], value: str, *, resolver: AnswerResolver | None = None) -> None:
        setter = getattr(page, "set_field", None)
        if callable(setter):
            setter(field, value)
            return
        selector = str(field.get("selector") or "")
        field_type = str(field.get("field_type") or "text")
        if field_type == "file":
            locator = page.locator(selector)
            locator.set_input_files(value)
            try:
                locator.dispatch_event("change")
            except Exception:
                pass
            try:
                locator.dispatch_event("input")
            except Exception:
                pass
            page.wait_for_timeout(300)

        elif field_type == "select-one":
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes", "on"}:
                value = "Yes"
            elif normalized in {"false", "0", "no", "off"}:
                value = "No"
            locator = page.locator(selector)
            try:
                # Open dropdown if closed (click toggle button or container)
                container = locator.locator("xpath=ancestor::*[contains(@class, 'select__container') or contains(@class, 'select-shell') or contains(@class, 'select')][1]")
                flyout = container.locator('button[aria-label="Toggle flyout"], .select__dropdown-indicator, .select__indicators').first
                if flyout.count() > 0 and flyout.is_visible():
                    flyout.click()
                else:
                    locator.click()
                    page.keyboard.press("ArrowDown")
            except Exception:
                locator.click()
                try:
                    page.keyboard.press("ArrowDown")
                except Exception:
                    pass
            page.wait_for_timeout(300)
            input_locator = locator
            question_text = str(field.get("question_text") or "").lower()
            field_name_lower = str(field.get("field_name") or "").lower()
            is_phone_country = field_name_lower == "country" or "dial" in question_text or "phone" in question_text
            is_country_question = is_phone_country or "country" in question_text or "country" in field_name_lower
            is_source_question = "how did you hear" in question_text or "where did you hear" in question_text
            is_consent_question = any(
                phrase in question_text
                for phrase in (
                    "terms",
                    "privacy policy",
                    "consent",
                    "certify",
                    "acknowledge",
                    "agreement",
                    "accurate",
                    "attestation",
                    "true and correct",
                    "misrepresentation",
                )
            )
            option = None
            for search_value in self._select_search_values(value):
                try:
                    input_locator.fill("")
                    if search_value:
                        input_locator.press_sequentially(search_value, delay=30)
                    else:
                        page.keyboard.press("ArrowDown")
                except Exception:
                    pass
                for tick in range(15):
                    page.wait_for_timeout(300)
                    option = self._matching_select_option(
                        page=page,
                        value=value,
                        allow_country_dial_code=is_country_question,
                        allow_contained_value=is_source_question,
                        allow_acknowledgement_equivalence=is_consent_question,
                    )
                    if option is not None:
                        break
                    if tick == 5:
                        try:
                            page.keyboard.press("ArrowDown")
                        except Exception:
                            pass
                if option is not None:
                    break
            if option is None and resolver is not None:
                try:
                    input_locator.fill("")
                    page.wait_for_timeout(200)
                    available_options: list[str] = []
                    for opt_loc in page.locator('[role="option"]:visible, .select__option:visible').all():
                        txt = (opt_loc.text_content() or "").strip()
                        if txt and txt not in available_options:
                            available_options.append(txt)
                    if available_options:
                        re_resolved = resolver.resolve(
                            question_text=str(field.get("question_text") or ""),
                            field_name=str(field.get("field_name") or ""),
                            field_type="select-one",
                            options=available_options,
                        )
                        if re_resolved.answer and re_resolved.answer != value:
                            value = re_resolved.answer
                            option = self._matching_select_option(
                                page=page,
                                value=value,
                                allow_country_dial_code=is_country_question,
                                allow_contained_value=is_source_question,
                                allow_acknowledgement_equivalence=is_consent_question,
                            )
                except Exception:
                    pass
            if option is None:
                try:
                    input_locator.press("ArrowDown")
                    page.wait_for_timeout(200)
                    input_locator.press("Enter")
                    page.wait_for_timeout(300)
                    selected_value = self._selected_select_value(locator)
                    if selected_value and self._select_values_match(expected=value, actual=selected_value):
                        return
                except Exception:
                    pass
                raise RuntimeError(f"No matching select option for '{value}'")

            option.click()
            page.wait_for_timeout(300)
            selected_value = self._selected_select_value(locator)
            if not is_country_question and (
                not selected_value
                or (
                    not is_source_question
                    and not self._select_values_match(
                        expected=value,
                        actual=selected_value,
                        allow_acknowledgement_equivalence=is_consent_question,
                    )
                )
            ):
                raise RuntimeError(
                    f"Select value was not committed for '{value}' (current value: '{selected_value or '<empty>'}')"
                )

        elif field_type == "listbox-button":
            normalized = value.strip().lower()
            if normalized in {"true", "1", "yes", "on"}:
                value = "Yes"
            elif normalized in {"false", "0", "no", "off"}:
                value = "No"
            locator = page.locator(selector)
            locator.click()
            page.wait_for_timeout(400)
            option = self._matching_select_option(
                page=page,
                value=value,
                allow_country_dial_code=False,
                allow_contained_value=True,
                allow_acknowledgement_equivalence=True,
            )
            if option is None:
                raise RuntimeError(f"No matching listbox option for '{value}'")
            option.click()
            page.wait_for_timeout(300)
            selected_value = self._selected_select_value(locator)
            if not selected_value or not self._select_values_match(
                expected=value,
                actual=selected_value,
                allow_acknowledgement_equivalence=True,
            ):
                raise RuntimeError(
                    f"Listbox value was not committed for '{value}' (current value: '{selected_value or '<empty>'}')"
                )

        elif field_type == "checkbox":
            desired = value.strip().lower() in {"1", "true", "yes", "on"}
            if bool(field.get("checked")) != desired:
                try:
                    if desired:
                        page.locator(selector).check(force=True, timeout=5000)
                    else:
                        page.locator(selector).uncheck(force=True, timeout=5000)
                except Exception:
                    try:
                        page.click(selector, force=True, timeout=5000)
                    except Exception:
                        pass
        elif field_type in {"radio-group", "checkbox-group"}:
            raw_candidates = [v.strip().lower() for v in value.split("||") if v.strip()] if "||" in value else [value.strip().lower()]
            options = list(field.get("options") or [])
            matched_any = False
            for raw_target in raw_candidates:
                sub_targets = [p.strip() for p in re.split(r"[/,]", raw_target) if p.strip()] if any(sep in raw_target for sep in ["/", ","]) else [raw_target]
                if ">" in raw_target:
                    leaf = raw_target.split(">")[-1].strip()
                    if leaf and leaf not in sub_targets:
                        sub_targets.append(leaf)
                for target in sub_targets:
                    matched = False
                    for option in options:
                        option_label = str(option.get("label") or option.get("value") or "").strip()
                        if option_label.lower() == target:
                            page.locator(str(option.get("selector") or "")).check(force=True, timeout=5000)
                            page.wait_for_timeout(300)
                            matched = True
                            matched_any = True
                            break
                    if not matched:
                        for option in options:
                            option_label = str(option.get("label") or option.get("value") or "").strip().lower()
                            words = [w for w in re.split(r"\W+", target) if len(w) >= 3]
                            if (
                                (len(target) >= 4 and (target in option_label or option_label in target))
                                or (words and all(w in option_label for w in words))
                            ):
                                page.locator(str(option.get("selector") or "")).check(force=True, timeout=5000)
                                page.wait_for_timeout(300)
                                matched = True
                                matched_any = True
                                if field_type == "radio-group":
                                    break
                    if not matched and target in {"job board", "online job board", "a job board"}:
                        for option in options:
                            option_label = str(option.get("label") or option.get("value") or "").strip().lower()
                            if any(alias in option_label for alias in ("linkedin", "indeed", "job board", "other")):
                                page.locator(str(option.get("selector") or "")).check(force=True, timeout=5000)
                                page.wait_for_timeout(300)
                                matched = True
                                matched_any = True
                                break
                    if not matched:
                        for option in options:
                            option_label = str(option.get("label") or option.get("value") or "").strip().lower()
                            if (
                                (
                                    target in {"true", "1", "yes", "on", "i agree", "i acknowledge", "acknowledge", "agree"}
                                    or (len(options) == 1 and any(tok in target for tok in ("consent", "agree", "acknowledge")))
                                )
                                and (option_label == "yes" or len(options) == 1)
                            ):
                                page.locator(str(option.get("selector") or "")).check(force=True, timeout=5000)
                                page.wait_for_timeout(300)
                                matched = True
                                matched_any = True
                                break
                            if target in {"false", "0", "no", "off"} and (
                                option_label == "no"
                                or option_label.startswith("no,")
                                or option_label.startswith("no ")
                            ):
                                page.locator(str(option.get("selector") or "")).check(force=True, timeout=5000)
                                page.wait_for_timeout(300)
                                matched = True
                                matched_any = True
                                break
            if not matched_any:
                raise RuntimeError(f"Unsupported choice-group value '{value}' for {field.get('field_name') or field.get('question_text')}")
        else:
            page.fill(selector, value)
            wait = getattr(page, "wait_for_timeout", None)
            if callable(wait):
                wait(100)
            try:
                locator = page.locator(selector)
                if locator.input_value() != value:
                    locator.fill(value)
            except Exception:
                pass

    def _artifact_for_field(self, *, context, question_text: str, field_name: str) -> str:
        field_description = f"{question_text} {field_name}".lower()
        if "transcript" in field_description:
            return context.transcript_path
        if any(token in field_description for token in ("resume", "curriculum vitae", "cv")):
            return context.resume_pdf_path
        if "cover" in field_description and "letter" in field_description:
            return context.cover_letter_pdf_path
        return ""

    def _matching_select_option(
        self,
        *,
        page,
        value: str,
        allow_country_dial_code: bool = False,
        allow_contained_value: bool = False,
        allow_acknowledgement_equivalence: bool = False,
    ):
        try:
            matched = page.evaluate(
                """({ expected, allowCountry, allowContained, allowAck }) => {
                  document.querySelectorAll('[data-jh-matched-option]').forEach(el => el.removeAttribute('data-jh-matched-option'));
                  const normalize = (s) => (s || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
                  const normExp = normalize(expected);
                  if (!normExp) return false;
                  
                  const selector = allowCountry 
                    ? '.select__option, [id*="-option-"], [role="option"]:not([id*="iti-"]), .iti__country-list li, .iti__country' 
                    : '.select__option, [id*="-option-"], [role="option"]:not([id*="iti-"])';

                  
                  const options = Array.from(document.querySelectorAll(selector)).filter(el => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0 && window.getComputedStyle(el).visibility !== 'hidden';
                  });

                  if (!options.length) return false;

                  // 1. Exact match and boolean equivalence
                  for (const el of options) {
                    const normAct = normalize(el.textContent);
                    if (normExp === normAct || ((normExp === 'yes' || normExp === 'no') && normAct.startsWith(normExp + ' '))) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if ((normExp.startsWith('yes ') || normExp.startsWith('yes,')) && (normAct === 'yes' || normAct.startsWith('yes '))) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if ((normExp.startsWith('no ') || normExp.startsWith('no,')) && (normAct === 'no' || normAct.startsWith('no '))) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if (normExp.length >= 4 && (normAct.startsWith(normExp + ' ') || normAct.endsWith(' ' + normExp))) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if (normExp === 'no' || normExp.startsWith('no')) {
                      if (normAct.startsWith('not ') || normAct.includes('have not') || normAct.includes('not previously') || normAct.includes('never') || normAct.includes('neither') || normAct.includes('none') || normAct.includes('do not') || normAct.includes('does not') || normAct.includes('am not') || normAct.includes('not identify')) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 1a. Hierarchical leaf match (e.g. "A Job Board > LinkedIn" -> "LinkedIn")
                  const normLeaf = expected.includes(' > ') ? normalize(expected.split(' > ').pop()) : '';
                  if (normLeaf) {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct === normLeaf || normAct.includes(normLeaf)) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 1b. Gender equivalence match
                  if (normExp === 'male' || normExp === 'man') {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct === 'cisgender man' || normAct === 'man' || normAct === 'male') {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }
                  if (normExp === 'female' || normExp === 'woman') {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct === 'cisgender woman' || normAct === 'woman' || normAct === 'female') {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 1c. Decline to answer equivalence
                  const declinePhrases = ['prefer not to answer', 'prefer not to disclose', 'prefer not to say', 'i don t wish to answer', 'i do not wish to answer', 'decline to answer', 'decline to self identify', 'decline to state', 'do not wish to specify', 'opt out'];
                  if (declinePhrases.includes(normExp)) {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (declinePhrases.includes(normAct)) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 1d. Ethnicity equivalence
                  const isHispExp = normExp.includes('hispanic') || normExp.includes('latino') || normExp.includes('latina') || normExp.includes('latinx');
                  if (isHispExp) {
                    for (const el of options) {
                      const act = normalize(el.textContent);
                      if (act.includes('hispanic') || act.includes('latino') || act.includes('latina') || act.includes('latinx')) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 1e. Veteran equivalence
                  if (normExp.includes('not a protected veteran') || normExp.includes('not a veteran')) {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct.includes('no military') || normAct.includes('not a veteran') || normAct.includes('not protected')) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 2. Acknowledgement / consent match
                  if (allowAck || normExp.includes('consent') || normExp.includes('confirm') || normExp.includes('agree')) {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct === 'yes' || normAct.startsWith('yes') || normAct.includes('agree') || normAct.includes('accept') || normAct.includes('consent') || normAct.includes('confirm') || normAct.includes('acknowledge')) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 3. Degree match
                  const degLevels = [
                    { name: 'master', abbrs: ['ms', 'm s', 'mba'] },
                    { name: 'bachelor', abbrs: ['bs', 'ba', 'b s', 'b a'] },
                    { name: 'doctor', abbrs: ['phd', 'ph d', 'dr', 'doctorate'] },
                    { name: 'associate', abbrs: ['as', 'aa'] }
                  ];
                  for (const item of degLevels) {
                    if (normExp.includes(item.name) || item.abbrs.some(ab => normExp === ab || normExp.startsWith(ab + ' '))) {
                      for (const el of options) {
                        const normAct = normalize(el.textContent);
                        if (normAct.includes(item.name) || item.abbrs.some(ab => normAct === ab || normAct.startsWith(ab + ' ') || normAct.includes(' ' + ab + ' '))) {
                          if (normAct.includes('pursuing') || normAct.includes('progress') || normAct.includes('expected')) {
                            el.setAttribute('data-jh-matched-option', 'true');
                            return true;
                          }
                        }
                      }
                      for (const el of options) {
                        const normAct = normalize(el.textContent);
                        if (normAct.includes(item.name) || item.abbrs.some(ab => normAct === ab || normAct.startsWith(ab + ' ') || normAct.includes(' ' + ab + ' '))) {
                          el.setAttribute('data-jh-matched-option', 'true');
                          return true;
                        }
                      }
                    }
                  }

                  // 4. Country match
                  if (allowCountry) {
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct.includes('united states') || normAct.includes('+1') || normAct.includes('usa')) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 5. Contained / substring match
                  for (const el of options) {
                    const normAct = normalize(el.textContent);
                    if (allowContained && normAct.includes(normExp)) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if (normExp.split(' ').length >= 2 && normAct.includes(normExp)) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                    if (normAct.split(' ').length >= 2 && normExp.includes(normAct)) {
                      el.setAttribute('data-jh-matched-option', 'true');
                      return true;
                    }
                  }

                  // 6. Graduation date / term equivalence (e.g., "December 2027" or "2027-12")
                  const yearMatch = normExp.match(/\\b(202\\d)\\b/);
                  if (yearMatch) {
                    const yr = yearMatch[1];
                    const isLateYear = /\\b(august|september|october|november|december|aug|sep|oct|nov|dec|08|09|10|11|12|fall|winter|autumn)\\b/.test(normExp);
                    const terms = isLateYear ? ['december', 'dec', 'fall', 'winter', 'autumn', '2027', yr] : ['may', 'june', 'spring', 'summer', yr];
                    for (const term of terms) {
                      for (const el of options) {
                        const normAct = normalize(el.textContent);
                        if (normAct.includes(yr) && normAct.includes(term)) {
                          el.setAttribute('data-jh-matched-option', 'true');
                          return true;
                        }
                      }
                    }
                    for (const el of options) {
                      const normAct = normalize(el.textContent);
                      if (normAct.includes(yr)) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 7. Source fallback when allowContained is true
                  if (allowContained) {
                    const fallbacks = ['linkedin', 'job board', 'online', 'social media', 'website', 'internet', 'other'];
                    for (const fb of fallbacks) {
                      for (const el of options) {
                        const normAct = normalize(el.textContent);
                        if (normAct.includes(fb)) {
                          el.setAttribute('data-jh-matched-option', 'true');
                          return true;
                        }
                      }
                    }
                  }

                  // 8. Numeric range / years of experience match (e.g. expected='3' matches '2-3 years')
                  if (/^\\d+$/.test(normExp)) {
                    const num = parseInt(normExp, 10);
                    for (const el of options) {
                      const raw = (el.textContent || '').toLowerCase();
                      const rangeMatch = raw.match(/(\\d+)\\s*[-–to]+\\s*(\\d+)/);
                      if (rangeMatch) {
                        const lo = parseInt(rangeMatch[1], 10);
                        const hi = parseInt(rangeMatch[2], 10);
                        if (num >= lo && num <= hi) {
                          el.setAttribute('data-jh-matched-option', 'true');
                          return true;
                        }
                      }
                      const plusMatch = raw.match(/(\\d+)\\s*\\+/);
                      if (plusMatch && num >= parseInt(plusMatch[1], 10)) {
                        el.setAttribute('data-jh-matched-option', 'true');
                        return true;
                      }
                    }
                  }

                  // 8b. Float / decimal range matching (e.g. expected='3.7' or '3.7 - 4.0' matches '3.6 - 4.0')
                  const expFloatMatch = (expected || '').match(/(\\d+\\.\\d+)/);
                  if (expFloatMatch) {
                    const expVal = parseFloat(expFloatMatch[1]);
                    for (const el of options) {
                      const raw = (el.textContent || '').toLowerCase();
                      const rangeMatch = raw.match(/(\\d+\\.?\\d*)\\s*[-–to]+\\s*(\\d+\\.?\\d*)/);
                      if (rangeMatch) {
                        const lo = parseFloat(rangeMatch[1]);
                        const hi = parseFloat(rangeMatch[2]);
                        if (expVal >= lo && expVal <= hi) {
                          el.setAttribute('data-jh-matched-option', 'true');
                          return true;
                        }
                      }
                    }
                  }

                  return false;
                }""",
                {
                    "expected": value,
                    "allowCountry": allow_country_dial_code,
                    "allowContained": allow_contained_value,
                    "allowAck": allow_acknowledgement_equivalence,
                },
            )
            if matched:
                return page.locator("[data-jh-matched-option='true']").first
        except Exception:
            pass
        return None



    def _selected_select_value(self, locator) -> str:
        try:
            return str(
                locator.evaluate(
                    """
                    (el) => {
                      const ctrl = el.closest('.select__control, .select__container, .field, fieldset, [role="group"], .cYvzB, .qwjgb') || el.parentElement?.parentElement;
                      const valEl = ctrl?.querySelector('.select__single-value, [class*="singleValue"], .select__value-container--has-value, .GfJwj');
                      const displayInput = ctrl?.querySelector('input[type="search"]:not([aria-haspopup="listbox"])');
                      const isCombobox = el.getAttribute('role') === 'combobox' || (el.className || '').includes('select__input');
                      const text = (valEl?.textContent || displayInput?.value || (isCombobox ? '' : el.value) || '').trim();
                      if (text.toLowerCase() === 'select...' || text.toLowerCase() === 'select') return '';
                      return text;
                    }
                    """
                )
            ).strip()
        except Exception:
            return ""



    @classmethod
    def _select_values_match(
        cls,
        *,
        expected: str,
        actual: str,
        allow_acknowledgement_equivalence: bool = False,
    ) -> bool:
        normalized_expected = cls._normalize_select_value(expected)
        normalized_actual = cls._normalize_select_value(actual)
        if not normalized_expected or not normalized_actual:
            return False
        if normalized_expected == normalized_actual:
            return True
        if "/" in expected:
            for part in expected.split("/"):
                norm_part = cls._normalize_select_value(part)
                if norm_part and (norm_part == normalized_actual or norm_part in normalized_actual.split() or normalized_actual in norm_part.split()):
                    return True
        if "/" in actual:
            for part in actual.split("/"):
                norm_part = cls._normalize_select_value(part)
                if norm_part and (norm_part == normalized_expected or norm_part in normalized_expected.split() or normalized_expected in norm_part.split()):
                    return True
        if normalized_expected in {"usa", "us", "united states of america", "united states"} and normalized_actual in {"usa", "us", "united states of america", "united states"}:
            return True
        if normalized_expected in {"yes", "no"} and normalized_actual.startswith(f"{normalized_expected} "):
            return True
        if normalized_expected.startswith("yes") and normalized_actual == "yes":
            return True
        if normalized_expected.startswith("no") and normalized_actual == "no":
            return True
        if any(w in normalized_expected for w in ("consent", "confirm", "agree")) and normalized_actual in {"yes", "i agree", "agree", "i consent"}:
            return True
        exp_m = re.search(r"(\d+\.?\d*)", expected)
        if exp_m and not re.search(r"^\d{4}-\d{2}$", expected.strip()):
            exp_val = float(exp_m.group(1))
            if not (1900 <= exp_val <= 2100):
                act_m = re.findall(r"(\d+\.?\d*)", actual)
                if len(act_m) >= 2:
                    lo, hi = float(act_m[0]), float(act_m[1])
                    if lo <= exp_val <= hi:
                        return True
                elif len(act_m) == 1 and float(act_m[0]) == exp_val:
                    return True
        if normalized_expected == "no" and (
            normalized_actual.startswith("not ")
            or "have not" in normalized_actual
            or "not previously" in normalized_actual
            or "never" in normalized_actual
            or "neither" in normalized_actual
            or "none" in normalized_actual
            or "do not" in normalized_actual
            or "does not" in normalized_actual
            or "am not" in normalized_actual
            or "not identify" in normalized_actual
        ):
            return True
        if allow_acknowledgement_equivalence and normalized_expected in {"i agree", "agree", "yes", "true"}:
            actual_words = set(normalized_actual.split())
            if (
                {"agree", "accept", "acknowledge", "acknowledged", "agreement", "consent", "consented"} & actual_words
                or normalized_actual.startswith("yes")
                or "acknowledge" in normalized_actual
                or "consent" in normalized_actual
            ):
                return True
        for pronoun_prefix in ("he him", "she her", "they them"):
            if normalized_expected.startswith(pronoun_prefix) and normalized_actual.startswith(pronoun_prefix):
                return True
        for degree_level, abbrs in (
            ("master", ("master", "masters", "ms", "mba")),
            ("bachelor", ("bachelor", "bachelors", "bs", "ba")),
            ("doctor", ("doctor", "doctorate", "phd")),
            ("associate", ("associate", "associates", "aa", "as")),
        ):
            exp_words = set(normalized_expected.split())
            act_words = set(normalized_actual.split())
            if (degree_level in exp_words or any(a in exp_words for a in abbrs)) and (degree_level in act_words or any(a in act_words for a in abbrs)):
                return True
        if normalized_expected in {"male", "man"} and normalized_actual in {"cisgender man", "man", "male"}:
            return True
        if normalized_expected in {"female", "woman"} and normalized_actual in {"cisgender woman", "woman", "female"}:
            return True
        decline_phrases = {
            "prefer not to answer",
            "prefer not to disclose",
            "prefer not to say",
            "i don t wish to answer",
            "i do not wish to answer",
            "decline to answer",
            "decline to self identify",
            "decline to state",
            "do not wish to specify",
            "opt out",
        }
        if normalized_expected in decline_phrases and normalized_actual in decline_phrases:
            return True
        is_hisp_exp = any(tok in normalized_expected for tok in ("hispanic", "latino", "latina", "latinx"))
        is_hisp_act = any(tok in normalized_actual for tok in ("hispanic", "latino", "latina", "latinx"))
        if is_hisp_exp and is_hisp_act:
            return True
        if ("not a protected veteran" in normalized_expected or "not a veteran" in normalized_expected) and (
            "no military" in normalized_actual or "not a veteran" in normalized_actual or "not protected" in normalized_actual
        ):
            return True
        if (
            len(normalized_expected.split()) >= 2
            or len(normalized_expected) >= 4
        ) and (
            normalized_actual.startswith(f"{normalized_expected} ")
            or normalized_actual.endswith(f" {normalized_expected}")
        ):
            return True
        date_match = re.fullmatch(r"(\d{4})-(\d{1,2})", expected.strip())
        if date_match:
            year, month = date_match.groups()
            terms = ("spring",) if int(month) <= 6 else ("fall",)
            return year in normalized_actual.split() and (
                _MONTH_NAMES[int(month) - 1] in normalized_actual.split() or any(term in normalized_actual.split() for term in terms)
            )
        month_year_match = re.search(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(202\d)\b", normalized_expected)
        if month_year_match:
            m_name, year = month_year_match.groups()
            is_late = m_name in {"august", "september", "october", "november", "december"}
            terms = ("fall", "winter", "autumn") if is_late else ("spring", "summer")
            return year in normalized_actual.split() and (
                m_name in normalized_actual.split()
                or m_name[:3] in normalized_actual.split()
                or any(term in normalized_actual.split() for term in terms)
                or normalized_actual == year
            )
        if re.fullmatch(r"\d+", normalized_expected):
            num = int(normalized_expected)
            range_match = re.search(r"\b(\d+)\s+(?:to\s+)?(\d+)\b", normalized_actual)
            if range_match and int(range_match.group(1)) <= num <= int(range_match.group(2)):
                return True
            if str(num) in normalized_actual.split():
                return True
        return False

    @staticmethod
    def _normalize_select_value(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()

    @staticmethod
    def _select_search_value(value: str) -> str:
        date_match = re.fullmatch(r"(\d{4})-(\d{1,2})", value.strip())
        if not date_match:
            return value
        year, month = date_match.groups()
        term = "Spring" if int(month) <= 6 else "Fall"
        return f"{term} {year}"

    @classmethod
    def _select_search_values(cls, value: str) -> tuple[str, ...]:
        primary = cls._select_search_value(value).rstrip(".,;:!?")
        normalized = cls._normalize_select_value(value)

        if " > " in value:
            leaf = value.split(" > ")[-1].strip()
            return (leaf, primary, "")
        if "100,001" in value or "≥100" in value or "100001" in normalized:
            return ("100,001", "100", "≥", primary, "")
        if normalized in {"usa", "us", "united states of america", "united states"}:
            return ("United States", primary, "United States of America", "")
        if normalized == "no" or normalized.startswith("no"):
            return (primary, "No", "not", "do not", "have not", "")
        if normalized in {"yes", "true"} or normalized.startswith("yes"):
            return (primary, "Yes", "Agree", "I agree", "")
        if normalized in {"i agree", "agree"}:
            return (primary, "Agree", "Accept", "Yes")
        if any(tok in normalized for tok in ("consent", "agree", "confirm")):
            return (primary, "Yes", "Agree", "Consent", "")
        if re.search(r"\d+\.\d+", value):
            return ("", primary)
        if normalized in {"male", "man"}:
            return (primary, "Man", "Cisgender", "")
        if normalized in {"female", "woman"}:
            return (primary, "Woman", "Cisgender", "")
        if normalized in {"prefer not to answer", "i don t wish to answer", "decline to answer", "decline to state", "prefer not to disclose", "prefer not to say"}:
            return (primary, "wish", "prefer", "decline", "not to", "")
        if any(tok in normalized for tok in ("hispanic", "latino", "latina", "latinx")):
            return (primary, "Hispanic", "Latinx", "Latino", "")
        if "california" in normalized:
            return (primary, "California", "")
        if "not a protected veteran" in normalized or "not a veteran" in normalized:
            return (primary, "No military", "Not", "")

        for pronoun_prefix, search_value in (
            ("he him", "He/Him"),
            ("she her", "She/Her"),
            ("they them", "They/Them"),
        ):
            if normalized.startswith(pronoun_prefix):
                return (primary, search_value)
        if "/" in value:
            parts = [p.strip() for p in value.split("/") if p.strip()]
            return (primary, *parts, "")
        for degree_level, search_value in (
            ("associate", "Associate"),
            ("bachelor", "Bachelor"),
            ("master", "Master"),
            ("doctor", "Doctor"),
        ):
            if degree_level in normalized.split():
                return (primary, search_value)
        if normalized in {"i agree", "agree"}:
            return (primary, "Agree", "Accept", "Yes")
        if normalized == "linkedin":
            return (primary, "")
        if re.fullmatch(r"\d+", normalized):
            return (primary, "")
        month_year_match = re.search(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(202\d)\b", normalized)
        if month_year_match:
            m_name, year = month_year_match.groups()
            is_late = m_name in {"august", "september", "october", "november", "december"}
            term = "Fall" if is_late else "Spring"
            return (primary, f"{term} {year}", year, "")
        date_match = re.fullmatch(r"(\d{4})-(\d{1,2})", value.strip())
        if not date_match:
            return (primary,)
        year = date_match.group(1)
        return (primary, year)

    @classmethod
    def _country_option_matches(cls, *, expected: str, actual: str) -> bool:
        normalized_expected = cls._normalize_select_value(expected)
        normalized_actual = cls._normalize_select_value(actual)
        return bool(normalized_expected) and normalized_actual.startswith(f"{normalized_expected} ")

    def _extract_embedded_greenhouse_url(self, page) -> str:
        if not hasattr(page, "locator"):
            return ""
        try:
            iframe = page.locator("iframe#grnhse_iframe, iframe[src*='greenhouse.io'], iframe[src*='grnh.se']").first
            if hasattr(iframe, "wait_for"):
                try:
                    iframe.wait_for(state="attached", timeout=3000)
                except Exception:
                    pass
            if iframe.count() > 0:
                src = str(iframe.get_attribute("src") or "").strip()
                if src and src.startswith("http"):
                    return src
        except Exception:
            pass

        # If no iframe is found immediately, check if there is an apply button on the landing page that mounts it
        try:
            apply_trigger = page.locator("button:has-text('Apply'), a:has-text('Apply')").first
            if hasattr(apply_trigger, "count") and apply_trigger.count() > 0:
                if hasattr(apply_trigger, "is_visible") and apply_trigger.is_visible():
                    apply_trigger.click()
                    wait_fn = getattr(page, "wait_for_timeout", None)
                    if callable(wait_fn):
                        wait_fn(2500)
                    iframe = page.locator("iframe#grnhse_iframe, iframe[src*='greenhouse.io'], iframe[src*='grnh.se']").first
                    if iframe.count() > 0:
                        src = str(iframe.get_attribute("src") or "").strip()
                        if src and src.startswith("http"):
                            return src
        except Exception:
            pass

        if hasattr(page, "evaluate"):
            try:
                candidate = page.evaluate(
                    """
                    () => {
                        const iframe = document.querySelector('iframe#grnhse_iframe, iframe[src*="greenhouse.io"], iframe[src*="grnh.se"]');
                        if (iframe && iframe.src && iframe.src.startsWith('http')) return iframe.src;
                        return '';
                    }
                    """
                )
                if candidate:
                    return str(candidate).strip()
            except Exception:
                pass
        return ""

    def _submit(self, page) -> None:
        submitter = getattr(page, "submit_application", None)
        if callable(submitter):
            submitter()
            return
        for selector in (
            "#submit_app",
            "button#submit_app",
            "input#submit_app",
            "button[id*='submit']",
            "button[data-testid='btn-submit']",
            "button:has-text('Submit your application')",
            "button:has-text('Submit application')",
            "button:has-text('Submit Application')",
            "input[type='submit'][value*='Submit' i]",
            "form#application_form button[type='submit']",
            "form#application_form input[type='submit']",
            "#application-form button[type='submit']",
            "form[action*='greenhouse'] button[type='submit']",
            "form[action*='greenhouse'] input[type='submit']",
            "button[type='submit']",
            "input[type='submit']",
        ):
            locator = page.locator(selector)
            if locator.count() > 0:
                locator.first.click()
                page.wait_for_timeout(5000)
                return
        for name in ("Submit application", "Submit Application", "Submit your application", "Submit"):
            locator = page.get_by_role("button", name=name)
            if locator.count() > 0:
                try:
                    locator.last.click(timeout=5000)
                    page.wait_for_timeout(5000)
                    return
                except Exception:
                    pass

    def _extract_confirmation(self, page) -> dict[str, object]:
        extractor = getattr(page, "extract_confirmation", None)
        if callable(extractor):
            payload = dict(extractor() or {})
            if payload:
                return payload
        content = page.content().lower()
        if any(marker in content for marker in _CONFIRMATION_MARKERS):
            return {
                "message": "Application submitted",
                "url": getattr(page, "url", ""),
            }
        for frame in getattr(page, "frames", []):
            try:
                frame_content = frame.content().lower()
                if any(marker in frame_content for marker in _CONFIRMATION_MARKERS):
                    return {
                        "message": "Application submitted",
                        "url": getattr(frame, "url", "") or getattr(page, "url", ""),
                    }
            except Exception:
                pass
        try:
            finished = page.locator(".submit-finished, .submit-state.submit-finished, [data-call-to-action--form-target='submitButton'] .submit-finished")
            if finished.count() > 0 and finished.first.is_visible():
                return {
                    "message": "Application submitted",
                    "url": getattr(page, "url", ""),
                }
        except Exception:
            pass
        return {}

    def _has_login_wall(self, page) -> bool:
        checker = getattr(page, "detect_login_wall", None)
        return bool(checker()) if callable(checker) else False

    def _has_captcha(self, page) -> bool:
        checker = getattr(page, "detect_captcha", None)
        return bool(checker()) if callable(checker) else False

    def _has_unsupported_widget(self, page) -> bool:
        checker = getattr(page, "detect_unsupported_widget", None)
        return bool(checker()) if callable(checker) else False

    def complete_email_verification(self, *, page, code: str, steps: list[StepSnapshot], context=None, resolver=None) -> SubmitResult:
        if hasattr(page, "fill_email_verification_code"):
            page.fill_email_verification_code(code)
        elif page.locator("input#code, input[name='code'], input[autocomplete='one-time-code'], form[action*='/verify'] input[type='text']").count() > 0:
            code_input = page.locator("input#code, input[name='code'], input[autocomplete='one-time-code'], form[action*='/verify'] input[type='text']").first
            code_input.fill(code.strip())
            page.wait_for_timeout(300)
            verify_btn = page.locator("button:has-text('Verify'), button[name='next_step'], button[type='submit']:has-text('Verify')").first
            if verify_btn.count() > 0:
                verify_btn.click()
                page.wait_for_timeout(5000)
        else:
            for index, char in enumerate(code[:8]):
                page.fill(f"#security-input-{index}", char)
                page.wait_for_timeout(50)
            self._submit(page)
        steps.append(
            StepSnapshot(
                step_key="greenhouse:email_verification",
                step_label="Fill email verification code",
                status="completed",
                field_name="email_verification",
                field_type="verification_code",
                question_text="Email verification code",
                answer_source="gmail",
                answer_value="redacted",
            )
        )
        wait = getattr(page, "wait_for_timeout", None)
        if callable(wait):
            wait(3000)
        verification_blocker = self._detect_email_verification_blocker(page)
        if verification_blocker is not None:
            return self._blocked(
                verification_blocker.reason,
                page,
                steps,
                field_name=verification_blocker.field_name,
                field_type=verification_blocker.field_type,
                question_text=verification_blocker.question_text,
                details=verification_blocker.details,
            )
        confirmation = self._extract_confirmation(page)
        if not confirmation:
            content = page.content().lower()
            if any(marker in content for marker in _CONFIRMATION_MARKERS):
                confirmation = {"message": "Application submitted", "url": getattr(page, "url", "")}
        if not confirmation:
            return self._blocked("ambiguous_confirmation", page, steps)
        return SubmitResult(
            status="submitted",
            current_url=getattr(page, "url", ""),
            confirmation_payload=confirmation,
            steps=steps,
            adapter_name=self.adapter_name,
        )

    def _detect_email_verification_blocker(self, page) -> Blocker | None:
        if not hasattr(page, "evaluate"):
            return None
        payload = page.evaluate(
            """
            () => {
              const fieldset = document.querySelector('#email-verification');
              if (fieldset) {
                const legend = (fieldset.querySelector('legend')?.textContent || '').trim();
                const inputs = Array.from(fieldset.querySelectorAll('input')).length;
                return {
                  reason: 'email_verification_required',
                  field_name: 'email_verification',
                  field_type: 'verification_code',
                  question_text: legend || 'Email verification required',
                  details: { digits: inputs },
                };
              }
              const verifyInput = document.querySelector('input#code, input[name="code"], input[autocomplete="one-time-code"], form[action*="/verify"] input[type="text"]');
              if (verifyInput) {
                return {
                  reason: 'email_verification_required',
                  field_name: 'email_verification',
                  field_type: 'verification_code',
                  question_text: 'Email verification code',
                  details: { digits: 5, portal_type: 'custom_greenhouse' },
                };
              }
              const bodyText = (document.body?.innerText || '').toLowerCase();
              if (bodyText.includes('emailed you a code to verify') || bodyText.includes('enter your validation code')) {
                return {
                  reason: 'email_verification_required',
                  field_name: 'email_verification',
                  field_type: 'verification_code',
                  question_text: 'Email verification code',
                  details: { digits: 5, portal_type: 'custom_greenhouse' },
                };
              }
              return null;
            }
            """
        )
        if not payload:
            return None
        return Blocker(
            reason=str(payload.get("reason") or "email_verification_required"),
            field_name=str(payload.get("field_name") or ""),
            field_type=str(payload.get("field_type") or ""),
            question_text=str(payload.get("question_text") or ""),
            details=dict(payload.get("details") or {}),
        )

    def _resolve_field_value(self, *, resolver: AnswerResolver, question_text: str, field_name: str, field_type: str):
        lowered_question = question_text.lower()
        lowered_field = field_name.lower()
        # Select controls sometimes expose value ranges rather than the exact
        # structured value (for example GPA bands). An explicit user rule is
        # the authoritative representation for that portal choice.
        if field_type in {"select-one", "listbox-button"}:
            override = resolver.explicit_override(question_text=question_text)
            if override is not None:
                return override
        if "bound by any agreements" in lowered_question:
            return resolver.resolve_for_portal(
                portal=self.adapter_name,
                question_text=question_text,
                field_name="agreements_restriction",
                field_type=field_type,
            )
        if lowered_field == "first_name" or "first name" in lowered_question:
            full_name = resolver.profile.identity.full_name.strip().split()
            first_name = full_name[0] if full_name else ""
            return AnswerResolution(answer=first_name, source="structured:identity.full_name")
        if lowered_field == "last_name" or "last name" in lowered_question:
            full_name = resolver.profile.identity.full_name.strip().split()
            last_name = " ".join(full_name[1:]) if len(full_name) > 1 else (full_name[0] if full_name else "")
            return AnswerResolution(answer=last_name, source="structured:identity.full_name")
        return resolver.resolve_for_portal(
            portal=self.adapter_name,
            question_text=question_text,
            field_name=field_name,
            field_type=field_type,
        )

    def _normalized_current_value(self, *, field_type: str, current_value: str) -> str:
        normalized = current_value.strip()
        if field_type in {"select-one", "listbox-button"} and (
            normalized.lower() in _EMPTY_SELECT_VALUES or normalized.lower() == "select..."
        ):
            return ""
        return normalized

    def _blocked(
        self,
        reason: str,
        page,
        steps: list[StepSnapshot],
        *,
        field_name: str = "",
        field_type: str = "",
        question_text: str = "",
        details: dict[str, object] | None = None,
    ) -> SubmitResult:
        return SubmitResult(
            status="blocked",
            current_url=getattr(page, "url", ""),
            blocker=Blocker(
                reason=reason,
                field_name=field_name,
                field_type=field_type,
                question_text=question_text,
                details=details or {},
            ),
            steps=steps,
            adapter_name=self.adapter_name,
        )
