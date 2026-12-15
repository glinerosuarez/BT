from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
from urllib.parse import urljoin, urlparse


from job_hunter.apply.resolver import AnswerResolver, ResolutionError
from job_hunter.apply.types import AnswerResolution, Blocker, StepSnapshot, SubmitResult


_CONFIRMATION_MARKERS = (
    "application submitted",
    "application success",
    "thank you for applying",
    "thank you for your interest",
    "your application has been submitted",
    "we have received your application",
    "we've received your application",
    "we’ve received your application",
    "application received",
    "thank you for submitting your application",
    "thank you for submitting",
    "your application was successfully submitted",
)


class AshbyAdapter:
    """Submit public Ashby application forms without guessing required answers."""

    adapter_name = "ashby"

    def is_ashby_target(self, url: str, page=None) -> bool:
        host = urlparse(url).netloc.lower()
        if "ashbyhq.com" in host or "ashby_jid=" in url.lower():
            return True
        checker = getattr(page, "detect_ashby", None) if page is not None else None
        if callable(checker) and bool(checker()):
            return True
        if page is not None:
            try:
                if page.locator("iframe[src*='jobs.ashbyhq.com'], iframe[src*='ashbyhq.com'], [data-ashby-embed]").count() > 0:
                    return True
                current_url = getattr(page, "url", "")
                if "ashby_jid=" in current_url.lower() or "ashbyhq.com" in current_url.lower():
                    return True
            except Exception:
                pass
        return False

    def extract_underlying_apply_url(self, page) -> str:
        if page is None:
            return ""
        try:
            iframe = page.locator("iframe[src*='jobs.ashbyhq.com'], iframe[src*='ashbyhq.com']").first
            if iframe.count() > 0:
                src = iframe.get_attribute("src") or ""
                if src:
                    return re.sub(r"[?&]embed=[^&]+", "", src)
        except Exception:
            pass
        try:
            current_url = getattr(page, "url", "") or ""
            parsed = urlparse(current_url)
            host = parsed.netloc.lower()
            path_parts = [p for p in parsed.path.strip("/").split("/") if p]
            if "ashbyhq.com" in host and len(path_parts) >= 2:
                return ""
            match = re.search(r"ashby_jid=([a-f0-9-]+)", current_url, re.IGNORECASE)
            if match:
                jid = match.group(1)
                anchor = page.locator(f"a[href*='{jid}']").first
                try:
                    waiter = getattr(anchor, "wait_for", None)
                    if callable(waiter):
                        waiter(state="attached", timeout=4000)
                except Exception:
                    pass
                if anchor.count() > 0:
                    href = str(anchor.get_attribute("href") or "").strip()
                    if href:
                        return urljoin(current_url, href)

                # If no anchor matches the specific jid, check for an ashbyhq.com link on the page
                # e.g., https://jobs.ashbyhq.com/<org>
                ashby_links = page.locator("a[href*='jobs.ashbyhq.com']").all() if hasattr(page, "locator") else []
                for a in ashby_links:
                    href = str(a.get_attribute("href") or "").strip()
                    ashby_match = re.search(r"jobs\.ashbyhq\.com/([^/?#]+)", href, re.IGNORECASE)
                    if ashby_match:
                        org_slug = ashby_match.group(1)
                        return f"https://jobs.ashbyhq.com/{org_slug}/{jid}"

                # Fallback: if page domain looks like <company>.<tld>, try company name
                domain_parts = host.split(".")
                company_candidate = domain_parts[-2] if len(domain_parts) >= 2 and domain_parts[-2] not in ("com", "org", "net", "co", "io", "ai") else ""
                if company_candidate:
                    return f"https://jobs.ashbyhq.com/{company_candidate}/{jid}"
        except Exception:
            pass
        return ""


    def submit(self, *, page, resolver: AnswerResolver, context) -> SubmitResult:
        steps: list[StepSnapshot] = []
        underlying = self.extract_underlying_apply_url(page)
        if underlying and underlying != getattr(page, "url", ""):
            try:
                page.goto(underlying, wait_until="domcontentloaded")
            except Exception:
                pass
        self._open_application_form(page)
        # A manual CAPTCHA handoff may have completed the submit while the
        # session stayed open. Recognize that terminal page before attempting
        # to refill or click anything else.
        existing_confirmation = self._extract_rendered_confirmation(page)
        if existing_confirmation:
            return SubmitResult(
                status="submitted",
                current_url=getattr(page, "url", ""),
                confirmation_payload=existing_confirmation,
                steps=steps,
                adapter_name=self.adapter_name,
            )
        if self._has_login_wall(page):
            return self._blocked("login_wall", page, steps)
        if self._has_captcha_challenge(page):
            return self._blocked("captcha", page, steps)

        if not callable(getattr(page, "extract_fields", None)):
            for _ in range(12):
                if page.locator("#_systemfield_resume, input[name='_systemfield_email'], form input").count() > 0:
                    break
                self._wait(page, 500)

        for _ in range(3):
            blocker, filled_count = self._fill_required_fields(
                page=page,
                resolver=resolver,
                context=context,
                steps=steps,
            )
            if blocker is not None:
                return blocker
            if filled_count == 0:
                break

        if not self._submit(page):
            return self._blocked("unsupported_widget", page, steps)
        self._wait_for_submission_state(page)
        if self._has_captcha_challenge(page):
            return self._blocked("captcha", page, steps)
        submission_failure = self._submission_failure(page)
        if submission_failure is not None:
            return self._blocked(submission_failure, page, steps)
        confirmation = self._extract_confirmation(page)
        if not confirmation and self._has_unsatisfied_invisible_recaptcha(page):
            return self._blocked("captcha", page, steps)
        if not confirmation:
            return self._blocked("ambiguous_confirmation", page, steps)
        return SubmitResult(
            status="submitted",
            current_url=getattr(page, "url", ""),
            confirmation_payload=confirmation,
            steps=steps,
            adapter_name=self.adapter_name,
        )

    def _open_application_form(self, page) -> None:
        # Test doubles expose fields directly; live Ashby postings begin on a landing page.
        if callable(getattr(page, "extract_fields", None)):
            return
        try:
            for _ in range(12):
                if page.locator("#_systemfield_resume, input[name='_systemfield_email']").count() > 0:
                    return
                if page.locator("a[href*='/application']").count() > 0:
                    break
                if any(page.get_by_role("button", name=name, exact=False).count() > 0 for name in ("Apply for this Job", "Apply", "Apply Now")):
                    break
                self._wait(page, 500)

            if page.locator("#_systemfield_resume, input[name='_systemfield_email']").count() > 0:
                return
            app_link = page.locator("a[href*='/application']").first
            if app_link.count() > 0:
                app_link.click()
                self._wait(page, 1500)
                return
            for btn_name in ("Apply for this Job", "Apply", "Apply Now"):
                btn = page.get_by_role("button", name=btn_name, exact=False).first
                if btn.count() > 0:
                    btn.click()
                    self._wait(page, 1500)
                    return
            current_url = getattr(page, "url", "")
            parsed = urlparse(current_url)
            path = parsed.path.rstrip("/")
            if path.count("/") == 2 and not path.endswith("/application"):
                page.goto(urljoin(current_url, path + "/application"), wait_until="domcontentloaded")
                self._wait(page, 1500)
        except Exception:
            return

    def _fill_required_fields(self, *, page, resolver: AnswerResolver, context, steps: list[StepSnapshot]) -> tuple[SubmitResult | None, int]:
        filled_count = 0
        all_fields = self._extract_fields(page)
        file_fields = [f for f in all_fields if str(f.get("field_type") or "") == "file"]
        other_fields = [f for f in all_fields if str(f.get("field_type") or "") != "file"]
        ordered_fields = file_fields + other_fields

        for field in ordered_fields:
            field_name = str(field.get("field_name") or "")
            question_text = str(field.get("question_text") or field.get("label") or field_name).strip()
            field_type = str(field.get("field_type") or "text")
            required = bool(field.get("required", True))
            is_resume_field = field_name == "_systemfield_resume" or (field_type == "file" and "resume" in question_text.lower())
            if not is_resume_field and (not required or str(field.get("current_value") or "").strip()):
                continue
            if is_resume_field and any(s.field_name == field_name or "resume" in s.step_key.lower() for s in steps if s.field_type == "file"):
                continue


            if field_type == "unsupported":
                return (
                    self._blocked(
                        "unsupported_widget",
                        page,
                        steps,
                        field_name=field_name,
                        field_type=field_type,
                        question_text=question_text,
                    ),
                    filled_count,
                )

            if field_type == "file":
                if "transcript" in question_text.lower():
                    upload_path = context.transcript_path
                elif "cover" in question_text.lower():
                    upload_path = context.cover_letter_pdf_path
                else:
                    upload_path = context.resume_pdf_path

                if not upload_path or not Path(upload_path).exists():
                    if required:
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
                    continue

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


            options = None
            if isinstance(field.get("options"), list):
                options = [
                    str(opt.get("label") or "").strip()
                    for opt in field["options"]
                    if isinstance(opt, dict) and str(opt.get("label") or "").strip()
                ]

            try:
                resolution = self._resolve_field_value(
                    resolver=resolver,
                    question_text=question_text,
                    field_name=field_name,
                    field_type=field_type,
                    options=options,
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
                self._set_field(page, field, resolution.answer)
            except Exception as exc:
                return (
                    self._blocked(
                        "unsupported_widget",
                        page,
                        steps,
                        field_name=field_name,
                        field_type=field_type,
                        question_text=question_text,
                        details={"error": str(exc)},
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
            """
            () => {
              const visible = (el) => {
                const style = window.getComputedStyle(el);
                const rect = el.getBoundingClientRect();
                return style.display !== 'none' && style.visibility !== 'hidden' && rect.width > 0 && rect.height > 0;
              };
              // Ashby uses its public class on basic controls but only a
              // data-field-entry-id on some radio and checkbox groups.
              const fieldEntries = Array.from(document.querySelectorAll(
                '.ashby-application-form-field-entry, [data-field-entry-id]'
              ));
              const labelFor = (el, entry) => {
                const id = el.getAttribute('id') || '';
                if (id) {
                  const lbl = entry?.querySelector(`label[for="${CSS.escape(id)}"]`)?.textContent || document.querySelector(`label[for="${CSS.escape(id)}"]`)?.textContent;
                  if (lbl) return lbl.trim();
                  if (id.includes('degree')) return 'Degree';
                  if (id.includes('major') || id.includes('discipline')) return 'Field of Study';
                  if (id.includes('isCurrent')) return 'Still Student?';
                }
                const placeholder = el.getAttribute('placeholder') || '';
                if (/school/i.test(placeholder)) return 'School';
                
                if (el.tagName === 'SELECT' && (entry?.getAttribute('data-field-path') === '_systemfield_education_history' || entry?.textContent?.includes('Education History'))) {
                  const selects = Array.from(entry.querySelectorAll('select'));
                  const sIdx = selects.indexOf(el);
                  if (sIdx === 0) return 'Start date month';
                  if (sIdx === 1) return 'Start date year';
                  if (sIdx === 2) return 'End date month';
                  if (sIdx === 3) return 'End date year';
                }
                
                return (
                  entry?.querySelector('.ashby-application-form-question-title, label')?.textContent ||
                  el.getAttribute('aria-label') ||
                  ''
                ).trim();
              };

              const fields = [];
              let counter = 0;
              const selectorFor = (el) => {
                const id = el.getAttribute('id') || '';
                if (id) return `#${CSS.escape(id)}`;
                counter += 1;
                el.setAttribute('data-jobhunter-ashby-field', String(counter));
                return `[data-jobhunter-ashby-field="${counter}"]`;
              };
              for (const entry of fieldEntries) {
                if (!visible(entry)) continue;
                const yesNo = entry.querySelector('div[class*="yesno"]');
                if (yesNo) {
                  const input = yesNo.querySelector('input');
                  const buttons = Array.from(yesNo.querySelectorAll('button')).filter(visible);
                  if (!input || !buttons.length) continue;
                  counter += 1;
                  yesNo.setAttribute('data-jobhunter-ashby-choice', String(counter));
                  const selected = buttons.find((button) => button.getAttribute('aria-pressed') === 'true' || /selected|active/i.test(button.className));
                  fields.push({
                    selector: `[data-jobhunter-ashby-choice="${counter}"]`,
                    field_name: input.getAttribute('name') || '',
                    field_type: 'yes-no',
                    question_text: (entry.querySelector('label')?.textContent || '').trim(),
                    required: input.required || entry.querySelector('label[class*="required"]') !== null,
                    current_value: (selected?.textContent || '').trim(),
                    options: buttons.map((button) => ({ label: (button.textContent || '').trim() })),
                  });
                  continue;
                }
                const radioInputs = Array.from(entry.querySelectorAll('input[type="radio"]'));
                if (radioInputs.length) {
                  const options = radioInputs.map((input) => {
                    const id = input.getAttribute('id') || '';
                    return {
                      label: (entry.querySelector(`label[for="${CSS.escape(id)}"]`)?.textContent || '').trim(),
                      checked: input.checked,
                    };
                  }).filter((option) => option.label);
                  if (options.length) {
                    fields.push({
                      selector: selectorFor(entry),
                      field_name: radioInputs[0].getAttribute('name') || entry.getAttribute('data-field-path') || '',
                      field_type: 'radio-group',
                      question_text: (entry.querySelector('.ashby-application-form-question-title, label')?.textContent || '').trim(),
                      required: radioInputs.some((input) => input.required) || entry.querySelector('label[class*="required"]') !== null,
                      current_value: (options.find((option) => option.checked)?.label || '').trim(),
                      options,
                    });
                    continue;
                  }
                }
                const isEducation = entry.getAttribute('data-field-path') === '_systemfield_education_history' || entry.querySelector('.ashby-application-form-input-education-add') !== null;
                const checkboxInputs = Array.from(entry.querySelectorAll('input[type="checkbox"]'));
                if (checkboxInputs.length && !isEducation) {
                  const options = checkboxInputs.map((input) => {

                    const id = input.getAttribute('id') || '';
                    return {
                      label: (entry.querySelector(`label[for="${CSS.escape(id)}"]`)?.textContent || '').trim(),
                      checked: input.checked,
                    };
                  }).filter((option) => option.label);
                  if (options.length) {
                    fields.push({
                      selector: selectorFor(entry),
                      field_name: checkboxInputs[0].getAttribute('name') || entry.getAttribute('data-field-path') || '',
                      field_type: options.length === 1 ? 'checkbox' : 'checkbox-group',
                      question_text: (entry.querySelector('.ashby-application-form-question-title, label')?.textContent || '').trim(),
                      required: checkboxInputs.some((input) => input.required) || entry.querySelector('label[class*="required"]') !== null,
                      current_value: options.filter((option) => option.checked).map((option) => option.label).join(' || '),
                      options,
                    });
                    continue;
                  }
                }
                let hasHandledField = false;
                let hasUnsupportedControl = false;
                for (const el of Array.from(entry.querySelectorAll('input, textarea, select'))) {
                  const inputType = (el.getAttribute('type') || '').toLowerCase();
                  if (inputType === 'hidden') continue;
                  if (inputType === 'checkbox' || inputType === 'radio') {
                    hasUnsupportedControl = true;
                    continue;
                  }
                  if (inputType === 'file' && !el.getAttribute('id')) continue;
                  const fieldType = inputType === 'file'
                    ? 'file'
                    : (el.tagName === 'TEXTAREA'
                      ? 'textarea'
                      : (el.tagName === 'SELECT'
                        ? 'select-one'
                        : (el.getAttribute('role') === 'combobox' || el.getAttribute('aria-autocomplete') === 'list'
                          ? 'combobox'
                          : 'text')));
                  fields.push({
                    selector: selectorFor(el),
                    field_name: el.getAttribute('name') || el.getAttribute('id') || '',
                    field_type: fieldType,
                    question_text: labelFor(el, entry),
                    required: el.required || entry.querySelector('label[class*="required"]') !== null,
                    current_value: (el.value || '').trim(),
                  });
                  hasHandledField = true;
                }
                if (!hasHandledField && (hasUnsupportedControl || entry.querySelector('[role="combobox"], [role="listbox"]'))) {
                  fields.push({
                    selector: '',
                    field_name: entry.getAttribute('data-field-path') || '',
                    field_type: 'unsupported',
                    question_text: (entry.querySelector('label')?.textContent || '').trim(),
                    required: entry.querySelector('label[class*="required"]') !== null,
                    current_value: '',
                  });
                }
              }
              return fields;
            }
            """
        )

    def _set_field(self, page, field: dict[str, object], value: str) -> None:
        setter = getattr(page, "set_field", None)
        if callable(setter):
            setter(field, value)
            return
        selector = str(field.get("selector") or "")
        field_type = str(field.get("field_type") or "text")
        if field_type == "file":
            locator = page.locator(selector)
            locator.set_input_files(value)
            page.wait_for_function("selector => document.querySelector(selector)?.files?.length > 0", arg=selector)
            self._wait(page, 1000)
            return
        if field_type == "yes-no":
            normalized = value.strip().lower()
            if normalized not in {"yes", "no"}:
                raise RuntimeError(f"Ashby yes/no field requires Yes or No, got {value!r}")
            group = page.locator(selector)
            button = group.locator(f'button[data-option="{normalized}"]').first
            if button.count() == 0:
                button = group.get_by_role("button", name=normalized.capitalize(), exact=True)
            if button.count() == 0:
                raise RuntimeError(f"Could not locate Ashby yes/no option {value!r}")
            is_active = (
                button.get_attribute("aria-pressed") == "true"
                or "active" in (button.get_attribute("class") or "").lower()
            )
            if not is_active:
                button.click()
                self._wait(page, 500)
            return
        if field_type == "select-one":
            sel = page.locator(selector)
            try:
                sel.select_option(label=value)
            except Exception:
                try:
                    sel.select_option(value=value)
                except Exception:
                    month_map = {
                        "01": "January", "1": "January", "02": "February", "2": "February",
                        "03": "March", "3": "March", "04": "April", "4": "April",
                        "05": "May", "5": "May", "06": "June", "6": "June",
                        "07": "July", "7": "July", "08": "August", "8": "August",
                        "09": "September", "9": "September", "10": "October",
                        "11": "November", "12": "December"
                    }
                    m_label = month_map.get(value.strip())
                    if m_label:
                        sel.select_option(label=m_label)
                    else:
                        raise
            return
        if field_type == "combobox":
            self._set_combobox_field(page, selector, value)
            return
        if field_type == "checkbox":
            normalized_val = value.strip().lower()
            desired = normalized_val in {"1", "true", "yes", "on", "i agree", "i acknowledge", "acknowledge", "agree"}
            options = field.get("options")
            if isinstance(options, list) and len(options) == 1:
                option_label = str(options[0].get("label") or "").strip().lower()
                if option_label and normalized_val == option_label:
                    desired = True
                current = bool(options[0].get("checked"))
                if desired != current:
                    group = page.locator(selector)
                    cb = group.locator('input[type="checkbox"]').first
                    if cb.count() > 0:
                        try:
                            cb.set_checked(desired, force=True)
                        except Exception:
                            cb.click(force=True)
                    else:
                        lbl = str(options[0].get("label") or "").strip()
                        if lbl:
                            group.get_by_text(lbl, exact=False).first.click()
                return
            elif options:
                self._set_option_group(page, selector, field, value, multiple=False)
            else:
                page.locator(selector).set_checked(desired)
            return
        if field_type in {"radio-group", "checkbox-group"}:
            self._set_option_group(page, selector, field, value, multiple=field_type == "checkbox-group")
            return
        loc = page.locator(selector)
        press_seq = getattr(loc, "press_sequentially", None)
        if callable(press_seq):
            try:
                click_fn = getattr(loc, "click", None)
                if callable(click_fn):
                    click_fn()
                fill_fn = getattr(loc, "fill", None)
                if callable(fill_fn):
                    fill_fn("")
                press_seq(value, delay=15)
                return
            except Exception:
                pass
        page.locator(selector).fill(value)


    def _set_combobox_field(self, page, selector: str, value: str) -> None:
        input_field = page.locator(selector)
        input_field.fill(value)
        # Ashby asynchronously mounts its location results after the keystroke.
        # Poll the semantic option role instead of depending on a CSS class or
        # accepting the first keyboard-highlighted suggestion.
        for _ in range(12):
            options = page.locator("[role='option']:visible")
            labels = [label.strip() for label in options.all_text_contents() if label.strip()]
            matches = self._matching_option_labels(labels, value, multiple=False)
            if matches:
                option = options.filter(has_text=matches[0]).first
                if option.count() > 0:
                    option.click()
                    self._wait(page, 250)
                    return
            self._wait(page, 250)
        raise RuntimeError(f"Could not find an Ashby combobox option matching {value!r}")

    def _set_option_group(
        self,
        page,
        selector: str,
        field: dict[str, object],
        value: str,
        *,
        multiple: bool,
    ) -> None:
        options = field.get("options")
        labels = [str(option.get("label") or "").strip() for option in options if isinstance(option, dict)] if isinstance(options, list) else []
        matches = self._matching_option_labels(labels, value, multiple=multiple)
        if not matches:
            raise RuntimeError(f"Could not find an Ashby option matching {value!r}")
        group = page.locator(selector)
        for label in matches:
            option = group.get_by_text(label, exact=True)
            if option.count() == 0:
                raise RuntimeError(f"Could not locate Ashby option {label!r}")
            option.click()
            self._wait(page, 150)

    @staticmethod
    def _matching_option_labels(labels: list[str], value: str, *, multiple: bool) -> list[str]:
        requested = [item.strip() for item in value.split("||") if item.strip()]
        if not multiple:
            requested = requested[:1]
        matches: list[str] = []
        for item in requested:
            normalized_item = _normalize_option(item)
            if normalized_item in {"yes", "true", "1", "on"} and len(labels) == 1:
                matches.append(labels[0])
                continue
            exact = next((label for label in labels if _normalize_option(label) == normalized_item), None)
            if exact is not None:
                matches.append(exact)
                continue
            demo_match = _match_demographic_skip(labels, item)
            if demo_match is not None:
                matches.append(demo_match)
                continue
            date_match = _match_date_option(labels, item)
            if date_match is not None:
                matches.append(date_match)
                continue
            bracket_match = _match_experience_bracket(labels, item)
            if bracket_match is not None:
                matches.append(bracket_match)
                continue
            if normalized_item in {"no", "false", "0"}:
                negative = next(
                    (
                        label
                        for label in labels
                        if _normalize_option(label) in {"none", "notapplicable", "na", "neither"}
                        or _normalize_option(label).startswith("no")
                        or "donotrequire" in _normalize_option(label)
                        or "willnotrequire" in _normalize_option(label)
                    ),
                    None,
                )
                if negative is not None:
                    matches.append(negative)
                    continue
            if normalized_item in {"yes", "true", "1"}:
                work_auth_any = next(
                    (
                        label
                        for label in labels
                        if "anyemployer" in _normalize_option(label)
                        and "require" not in _normalize_option(label)
                    ),
                    None,
                )
                if work_auth_any is not None:
                    matches.append(work_auth_any)
                    continue

                nationality_auth = next(
                    (
                        label
                        for label in labels
                        if "duetomynationality" in _normalize_option(label)
                        or "citizen" in _normalize_option(label)
                    ),
                    None,
                )
                if nationality_auth is not None:
                    matches.append(nationality_auth)
                    continue

                affirmative = next(
                    (
                        label
                        for label in labels
                        if _normalize_option(label) in {
                            "yes",
                            "true",
                            "iagree",
                            "agree",
                            "confirm",
                            "iconfirm",
                            "iacknowledge",
                            "acknowledge",
                            "optin",
                        }
                        or _normalize_option(label).startswith("yes")
                        or "authorizedtowork" in _normalize_option(label)
                        or "legallyauthorized" in _normalize_option(label)
                    ),
                    None,
                )
                if affirmative is not None:
                    matches.append(affirmative)
                    continue
            loc_match = _match_location_option(labels, item)
            if loc_match is not None:
                matches.append(loc_match)
                continue
            item_tokens = set(_option_tokens(item))
            token_match = next(
                (
                    label
                    for label in labels
                    if (label_tokens := set(_option_tokens(label)))
                    and (label_tokens <= item_tokens or item_tokens <= label_tokens)
                ),
                None,
            )
            if token_match is not None:
                matches.append(token_match)
                continue
            return []
        return matches

    def _resolve_field_value(
        self,
        *,
        resolver: AnswerResolver,
        question_text: str,
        field_name: str,
        field_type: str,
        options: list[str] | None = None,
    ) -> AnswerResolution:
        lowered_name = field_name.lower()
        if lowered_name == "_systemfield_name":
            return AnswerResolution(answer=resolver.profile.identity.full_name, source="structured:identity.full_name")
        if lowered_name == "_systemfield_email":
            return AnswerResolution(answer=resolver.profile.identity.email, source="structured:identity.email")
        if "linkedin" in question_text.lower():
            return AnswerResolution(answer=resolver.profile.identity.linkedin_url, source="structured:identity.linkedin_url")
        return resolver.resolve_for_portal(
            portal=self.adapter_name,
            question_text=question_text,
            field_name=field_name,
            field_type=field_type,
            options=options,
        )

    def _submit(self, page) -> bool:
        submitter = getattr(page, "submit_application", None)
        if callable(submitter):
            submitter()
            return True
        try:
            button = page.get_by_role("button", name="Submit Application", exact=True)
            if button.count() == 0:
                return False

            try:
                page.wait_for_load_state("networkidle", timeout=3000)
            except Exception:
                pass

            mouse = getattr(page, "mouse", None)
            if mouse is not None:
                try:
                    # Emulate human scrolling and mouse trajectory for reCAPTCHA v3 scoring
                    page.evaluate("window.scrollBy({ top: 300, behavior: 'smooth' });")
                    self._wait(page, 500)
                    page.evaluate("window.scrollBy({ top: 400, behavior: 'smooth' });")
                    self._wait(page, 600)
                    button.scroll_into_view_if_needed()
                    self._wait(page, 600)
                    box = button.bounding_box()
                    if box:
                        target_x = box["x"] + box["width"] / 2
                        target_y = box["y"] + box["height"] / 2
                        mouse.move(max(0, target_x - 120), max(0, target_y - 100))
                        self._wait(page, 200)
                        mouse.move(max(0, target_x - 40), max(0, target_y - 30))
                        self._wait(page, 200)
                        mouse.move(target_x, target_y)
                        self._wait(page, 1000)
                except Exception:
                    pass

            button.click()
            return True
        except Exception:
            return False

    def _extract_confirmation(self, page) -> dict[str, object]:
        extractor = getattr(page, "extract_confirmation", None)
        if callable(extractor):
            payload = dict(extractor() or {})
            if payload:
                return payload
        return self._extract_rendered_confirmation(page)

    def _extract_rendered_confirmation(self, page) -> dict[str, object]:
        try:
            if hasattr(page, "locator"):
                # If form or interactive inputs are still present and visible, we are NOT confirmed
                active_inputs = page.locator("input[name*='_systemfield']:visible, [data-testid='application-form']:visible, form:visible button[type='submit']:visible")
                if active_inputs.count() > 0:
                    return {}
                try:
                    body_text = page.locator("body").inner_text().lower()
                    if any(marker in body_text for marker in _CONFIRMATION_MARKERS):
                        return {"message": "Application submitted", "url": getattr(page, "url", "")}
                except Exception:
                    pass
            content = getattr(page, "_content", "")
            if not content and hasattr(page, "content"):
                content = page.content().lower()
            if any(marker in content for marker in _CONFIRMATION_MARKERS):
                return {"message": "Application submitted", "url": getattr(page, "url", "")}
        except Exception:
            return {}
        return {}

    def _submission_failure(self, page) -> str | None:
        try:
            content = page.content().lower()
        except Exception:
            return None
        if "flagged as possible spam" in content or "couldn't submit your application" in content:
            return "submission_flagged"
        if "form needs corrections" in content or "missing entry for required field" in content:
            return "form_validation_failed"
        return None

    def _has_login_wall(self, page) -> bool:
        checker = getattr(page, "detect_login_wall", None)
        if callable(checker):
            return bool(checker())
        current_url = str(getattr(page, "url", "")).lower()
        return "login.ashbyhq.com" in current_url or "/login" in urlparse(current_url).path

    def _has_captcha_challenge(self, page) -> bool:
        checker = getattr(page, "detect_captcha", None)
        if callable(checker):
            return bool(checker())
        try:
            return bool(
                page.locator(
                    "iframe[title*='recaptcha challenge' i]:visible, iframe[title*='hcaptcha challenge' i]:visible, [data-hcaptcha-response]:not([style*='display: none'])"
                ).count()
            )
        except Exception:
            return False

    def _has_unsatisfied_invisible_recaptcha(self, page) -> bool:
        """Detect a failed invisible reCAPTCHA only after a submit attempt.

        Ashby commonly renders the invisible widget while the form is idle, so
        treating its presence as a blocker would prevent legitimate submits.
        An empty response after the submit wait, however, means the browser did
        not receive the required token and cannot prove submission occurred.
        """
        try:
            return bool(
                page.locator("textarea.g-recaptcha-response").evaluate_all(
                    "items => items.some(item => !String(item.value || '').trim())"
                )
            )
        except Exception:
            return False

    def _wait(self, page, milliseconds: int) -> None:
        waiter = getattr(page, "wait_for_timeout", None)
        if callable(waiter):
            waiter(milliseconds)

    def _wait_for_submission_state(self, page) -> None:
        try:
            page.wait_for_function(
                """
                () => {
                  const text = (document.body?.innerText || '').toLowerCase();
                  const markers = [
                    'application submitted',
                    'thank you for applying',
                    'your application has been submitted',
                    'we have received your application',
                    'application received',
                    'thank you for submitting',
                    'your application was successfully submitted',
                  ];
                  return markers.some((marker) => text.includes(marker)) ||
                    document.querySelector('[role="alert"], [data-testid*="error" i], .error-message') !== null;
                }
                """,
                timeout=10_000,
            )
        except Exception:
            pass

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


def _normalize_option(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _option_tokens(value: str) -> list[str]:
    normalized = value.lower()
    state_aliases = {
        "ca": "california",
        "ny": "new york",
        "nj": "new jersey",
        "dc": "district of columbia",
        "ma": "massachusetts",
        "tx": "texas",
        "wa": "washington",
    }
    tokens = re.findall(r"[a-z0-9]+", normalized)
    expanded: list[str] = []
    for token in tokens:
        expanded.extend(state_aliases.get(token, token).split())
    return expanded


def _parse_candidate_date(value: str) -> datetime | None:
    val = value.strip()
    date_formats = (
        "%m/%d/%Y",
        "%Y-%m-%d",
        "%m/%d/%y",
        "%d/%m/%Y",
        "%B %Y",
        "%b %Y",
        "%m-%d-%Y",
        "%Y/%m/%d",
    )
    for fmt in date_formats:
        try:
            return datetime.strptime(val, fmt)
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", val)
    if m:
        month, day, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
        try:
            return datetime(year, month, day)
        except ValueError:
            pass
    return None


def _match_date_option(labels: list[str], value: str) -> str | None:
    parsed = _parse_candidate_date(value)
    if parsed is not None:
        month_name = parsed.strftime("%B").lower()
        short_month = parsed.strftime("%b").lower()
        for label in labels:
            norm = label.lower().strip()
            if month_name in norm or short_month in norm:
                return label

        today = datetime.now()
        diff_days = (parsed.date() - today.date()).days
        # Far future / more than 1 month (> 28 days)
        if diff_days > 28:
            for label in labels:
                norm = label.lower().strip()
                if any(
                    phrase in norm
                    for phrase in (
                        "one month +",
                        "one month+",
                        "1 month +",
                        "1 month+",
                        "> 1 month",
                        ">1 month",
                        "1+ month",
                        "1+ months",
                        "more than a month",
                        "more than 1 month",
                        "more than one month",
                        "4+ weeks",
                        "> 4 weeks",
                        "more than 4 weeks",
                        "2+ months",
                        "> 2 months",
                        "2 months +",
                        "more than 2 months",
                        "3+ months",
                        "in the future",
                        "next year",
                    )
                ):
                    return label
            for label in labels:
                norm = label.lower().strip()
                if any(phrase in norm for phrase in ("flexible", "open", "negotiable", "other")):
                    return label
            for label in labels:
                norm = label.lower().strip()
                if any(phrase in norm for phrase in ("one month", "1 month", "4 weeks", "within a month")):
                    return label
        elif 14 < diff_days <= 28:
            for label in labels:
                norm = label.lower().strip()
                if any(phrase in norm for phrase in ("one month", "1 month", "3-4 weeks", "3 weeks", "2-4 weeks", "within a month")):
                    return label
            for label in labels:
                norm = label.lower().strip()
                if "flexible" in norm:
                    return label
        elif 0 < diff_days <= 14:
            for label in labels:
                norm = label.lower().strip()
                if any(phrase in norm for phrase in ("two weeks", "2 weeks", "1-2 weeks", "one week", "1 week", "within 2 weeks")):
                    return label
            for label in labels:
                norm = label.lower().strip()
                if "immediately" in norm or "immediate" in norm:
                    return label
        else:
            for label in labels:
                norm = label.lower().strip()
                if any(phrase in norm for phrase in ("immediately", "immediate", "right away", "asap", "now", "ready to start")):
                    return label

    lowered_val = value.strip().lower()
    if lowered_val in {"immediately", "immediate", "right away", "asap"}:
        for label in labels:
            norm = label.lower().strip()
            if any(phrase in norm for phrase in ("immediately", "immediate", "right away", "asap", "now")):
                return label
    if lowered_val in {"flexible", "open", "negotiable"}:
        for label in labels:
            norm = label.lower().strip()
            if any(phrase in norm for phrase in ("flexible", "open", "negotiable")):
                return label
    return None


def _match_experience_bracket(labels: list[str], value: str) -> str | None:
    match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?\s*$", value, re.IGNORECASE)
    if not match:
        return None
    years = float(match.group(1))

    for label in labels:
        norm = label.lower().strip()
        range_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?", norm)
        if range_match:
            low = float(range_match.group(1))
            high = float(range_match.group(2))
            if low <= years <= high:
                return label
        plus_match = re.search(r"(?:(?:more than|>|over|at least)\s*)?(\d+(?:\.\d+)?)\s*(?:\+|or more)\s*(?:years?|yrs?)?", norm)
        if plus_match:
            low = float(plus_match.group(1))
            if years >= low:
                return label
        gt_match = re.search(r"(?:more than|>|over|at least)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?", norm)
        if gt_match:
            low = float(gt_match.group(1))
            if years >= low:
                return label
        lt_match = re.search(r"(?:less than|<|under)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)?", norm)
        if lt_match:
            high = float(lt_match.group(1))
            if years < high:
                return label
    return None


def _match_demographic_skip(labels: list[str], value: str) -> str | None:
    norm_val = _normalize_option(value)
    skip_values = {
        "declinetostate",
        "declinetoanswer",
        "ideclinetostate",
        "prefernottoanswer",
        "prefernottosay",
        "donotwishtoanswer",
        "choosenottodisclose",
        "ichoosenottoidentify",
        "skip",
        "skipnoanswer",
        "declinetoselfidentify",
        "prefernottorespond",
        "donotwishtodisclose",
        "idonotwishtoanswer",
    }
    if norm_val in skip_values:
        for label in labels:
            norm_label = label.lower().strip()
            if any(
                term in norm_label
                for term in (
                    "decline",
                    "prefer not",
                    "do not wish",
                    "choose not",
                    "opt out",
                    "skip",
                    "no answer",
                    "not disclose",
                    "choose to not",
                )
            ):
                return label
    return None


def _match_location_option(labels: list[str], value: str) -> str | None:
    val_tokens = _option_tokens(value)
    if not val_tokens:
        return None
    val_token_set = set(val_tokens)

    city_tokens = val_tokens[:2] if len(val_tokens) >= 2 else val_tokens[:1]
    best_match = None
    best_overlap = 0
    for label in labels:
        label_tokens = set(_option_tokens(label))
        if not label_tokens:
            continue
        overlap = len(val_token_set & label_tokens)
        if all(ct in label_tokens for ct in city_tokens):
            if overlap > best_overlap:
                best_overlap = overlap
                best_match = label
    if best_match is not None:
        return best_match

    us_indicators = {
        "us", "usa", "united states", "california", "ca", "los angeles", "new york", "texas",
        "remote", "washington", "massachusetts", "illinois", "florida", "colorado", "georgia",
    }
    if any(term in val_token_set for term in us_indicators):
        for label in labels:
            label_lower = label.lower()
            if "other us" in label_lower or ("other" in label_lower and "us" in label_lower and "outside" not in label_lower):
                return label

    if any(us_term in val_token_set for us_term in ("united states", "us", "usa", "remote")):
        for label in labels:
            label_tokens = set(_option_tokens(label))
            if any(us_term in label_tokens for us_term in ("us", "united states", "usa", "remote")):
                return label
    return None
