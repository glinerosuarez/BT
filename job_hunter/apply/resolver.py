from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re

from .types import AnswerResolution, AnswerRule, ApplicationAnswers, ApplicationProfile, Blocker, FieldCapability


class ResolutionError(RuntimeError):
    def __init__(self, blocker: Blocker) -> None:
        super().__init__(blocker.reason)
        self.blocker = blocker


_QUESTION_FIELD_MAP: list[tuple[tuple[str, ...], str]] = [
    (("first name",), "identity.first_name"),
    (("last name", "surname", "family name", "father's family name", "fathers family name"), "identity.last_name"),
    (("company name", "employer name", "current company", "current employer"), "employment.current_company"),
    (("school name", "university name", "college name", "institution name"), "education.school"),
    (("full name", "legal name", "name"), "identity.full_name"),
    (("email", "email address"), "identity.email"),
    (("sponsorship", "require visa"), "work_authorization.requires_future_sponsorship"),
    (("authorized to work", "work authorization", "authorization to work", "legally authorized", "right to work"), "work_authorization.us_work_authorized"),
    (("cpt",), "work_authorization.cpt"),
    (("opt",), "work_authorization.opt"),
    (("city",), "identity.city"),
    (("country",), "identity.country"),
    (("linkedin",), "identity.linkedin_url"),
    (("github",), "identity.github_url"),
    (("portfolio", "website"), "identity.portfolio_url"),
    (("degree",), "education.degree"),
    (("major", "field of study"), "education.major"),
    (("graduation", "graduate date"), "education.graduation_date"),
    (("gpa", "g.p.a.", "g.p.a"), "education.gpa"),
    (("current company", "current employer"), "employment.current_company"),
    (("current title", "job title", "title"), "employment.current_title"),
    (("years of experience", "years of relevant experience", "years of relevant work experience", "years of work experience"), "employment.years_experience"),
    (("salary", "compensation expectation", "compensation expectations"), "preferences.salary_min_usd"),
    (("remote",), "preferences.remote_ok"),
    (("relocation", "relocate"), "preferences.relocation_ok"),
]

_INTENT_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    (
        "consent_required",
        (
            "provide your consent",
            "has my consent",
            "consent to the terms and conditions",
            "accepttermsandagreements",
        ),
    ),
    ("current_location", ("current location", "where are you based", "where are you located", "where are you currently located", "city/state of residence")),
    (
        "work_auth_us",
        (
            "legally authorized to work in the united states",
            "authorized to work in the united states",
            "eligible to legally work in the united states",
            "legally eligible to work in the u.s.",
            "legally permitted to work in the country where this job is located",
        ),
    ),
    (
        "future_sponsorship_us",
        (
            "require employer sponsorship to work in the united states",
            "require sponsorship to work in the united states",
            "require visa sponsorship for employment",
            "require datarobot sponsorship for a visa or work permit",
            "require medpace inc. to commence",
        ),
    ),
    (
        "employment_eligibility_us",
        (
            "appropriate option describing your employment eligibility",
            "employment eligibility",
        ),
    ),
    (
        "on_site_acknowledgement",
        (
            "requires me to work on-site",
            "requires me to work on site",
            "able and willing to work",
            "relocate if needed",
            "able to work onsite in one of our offices",
            "able to work on-site in one of our offices",
            "able to work onsite",
            "able to work on-site",
            "work onsite",
            "work on-site",
            "comfortable being onsite",
            "comfortable being on-site",
            "anchor days",
            "willing to relocate",
            "willingness to relocate",
        ),
    ),
    ("education_end_month", ("end date month",)),
    ("education_end_year", ("end date year", "what year will you graduate")),
    ("identity_linkedin_url", ("linkedin profile",)),
    ("identity_additional_link", ("additional link",)),
]

_FIELD_CAPABILITIES: tuple[FieldCapability, ...] = (
    FieldCapability(
        portal="workday",
        widget_types=("checkbox", "checkbox-group"),
        intents=("consent_required",),
        resolver_mode="computed_yes",
        submit_policy="safe_autofill_if_single_option",
    ),
    FieldCapability(
        portal="workday",
        widget_types=("radio-group", "select-one", "listbox-button"),
        intents=("work_auth_us", "future_sponsorship_us", "employment_eligibility_us"),
        resolver_mode="structured_boolean_yes_no",
        submit_policy="safe_autofill",
    ),
    FieldCapability(
        portal="linkedin",
        widget_types=("checkbox-group",),
        intents=("consent_required",),
        resolver_mode="computed_yes",
        submit_policy="safe_autofill_if_single_option",
    ),
    FieldCapability(
        portal="linkedin",
        widget_types=("text",),
        intents=("current_location", "identity_linkedin_url"),
        resolver_mode="structured_or_computed",
        submit_policy="safe_autofill",
    ),
    FieldCapability(
        portal="greenhouse",
        widget_types=("radio-group", "select-one"),
        intents=("work_auth_us", "future_sponsorship_us", "on_site_acknowledgement"),
        resolver_mode="structured_boolean_yes_no",
        submit_policy="safe_autofill",
    ),
    FieldCapability(
        portal="ashby",
        widget_types=("yes-no",),
        intents=("on_site_acknowledgement", "work_auth_us", "future_sponsorship_us"),
        resolver_mode="computed_yes",
        submit_policy="safe_autofill",
    ),
    FieldCapability(
        portal="greenhouse",
        widget_types=("text",),
        intents=("identity_linkedin_url", "identity_additional_link", "current_location"),
        resolver_mode="structured_or_computed",
        submit_policy="safe_autofill",
    ),
    FieldCapability(
        portal="greenhouse",
        widget_types=("select-one", "text"),
        intents=("education_end_month", "education_end_year"),
        resolver_mode="structured_or_computed",
        submit_policy="safe_autofill",
    ),
)


def _normalize_question_text(question_text: str) -> str:
    cleaned = (question_text or "").lower()
    for hyphen in ("\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015"):
        cleaned = cleaned.replace(hyphen, "-")
    return " ".join(cleaned.split())


class AnswerResolver:
    def __init__(
        self,
        *,
        profile: ApplicationProfile,
        answers: ApplicationAnswers,
        default_account_password: str | None = None,
        profile_name: str | None = None,
        profile_root: str | None = None,
        apply_anthropic_model: str | None = None,
        enable_llm_fallback: bool = False,
        job_metadata: dict[str, str] | None = None,
    ) -> None:
        self.profile = profile
        self.answers = answers
        self.default_account_password = default_account_password
        self.profile_name = profile_name
        self.profile_root = profile_root
        self.apply_anthropic_model = apply_anthropic_model
        self.enable_llm_fallback = enable_llm_fallback
        self.job_metadata = job_metadata or {}
        self._structured = profile.structured_answers()

    def resolve(
        self,
        *,
        question_text: str,
        field_name: str = "",
        field_type: str = "",
        options: list[str] | None = None,
    ) -> AnswerResolution:
        normalized_question = _normalize_question_text(question_text)
        normalized_field_name = field_name.strip().lower()

        # Question rules are deliberate, portal-specific corrections
        # and must be able to supersede a generic computed fallback.
        for rule in self.answers.question_overrides:
            if rule.match_type in {"exact", "contains"} and _rule_matches(rule.match_type, rule.pattern, normalized_question):
                return AnswerResolution(answer=rule.answer, source=f"override:{rule.match_type}", matched_rule=rule.pattern)

        computed = self._computed_answer(
            question=normalized_question,
            field_name=normalized_field_name,
            field_type=field_type.strip().lower(),
        )
        if computed is not None:
            return computed

        structured_key = self._structured_key_for(question=normalized_question, field_name=normalized_field_name)
        if structured_key:
            structured_value = self._structured.get(structured_key, "")
            if structured_value:
                if structured_value.lower() in {"true", "false"}:
                    return AnswerResolution(
                        answer="Yes" if structured_value.lower() == "true" else "No",
                        source=f"structured:{structured_key}",
                    )
                if structured_key == "identity.region":
                    canonical = _canonical_region(structured_value)
                    if canonical:
                        structured_value = canonical
                return AnswerResolution(answer=structured_value, source=f"structured:{structured_key}")

        default_key = normalized_field_name or normalized_question
        if default_key in self.answers.field_defaults:
            return AnswerResolution(answer=self.answers.field_defaults[default_key], source=f"default:{default_key}")

        for rule in self.answers.question_overrides:
            if rule.match_type == "exact":
                continue
            if _rule_matches(rule.match_type, rule.pattern, normalized_question):
                return AnswerResolution(answer=rule.answer, source=f"override:{rule.match_type}", matched_rule=rule.pattern)

        if self.enable_llm_fallback:
            llm_res = self._resolve_with_llm(
                question_text=question_text,
                field_name=field_name,
                field_type=field_type,
                options=options,
            )
            if llm_res is not None:
                return llm_res

        raise ResolutionError(
            Blocker(
                reason="missing_required_answer",
                question_text=question_text,
                field_name=field_name,
                field_type=field_type,
                details={"normalized_question": normalized_question},
            )
        )

    def explicit_override(self, *, question_text: str) -> AnswerResolution | None:
        normalized_question = _normalize_question_text(question_text)
        for rule in self.answers.question_overrides:
            if _rule_matches(rule.match_type, rule.pattern, normalized_question):
                return AnswerResolution(answer=rule.answer, source=f"override:{rule.match_type}", matched_rule=rule.pattern)
        return None

    def classify_intent(self, *, question_text: str, field_name: str = "") -> str | None:
        normalized_question = _normalize_question_text(question_text)
        normalized_field_name = field_name.strip().lower()
        for intent, patterns in _INTENT_PATTERNS:
            if any(pattern in normalized_question or pattern == normalized_field_name for pattern in patterns):
                return intent
        return None

    def resolve_for_portal(
        self,
        *,
        portal: str,
        question_text: str,
        field_name: str = "",
        field_type: str = "",
        options: list[str] | None = None,
    ) -> AnswerResolution:
        intent = self.classify_intent(question_text=question_text, field_name=field_name)
        capability = self._capability_for(portal=portal, field_type=field_type, intent=intent)
        if capability is not None and intent is not None:
            resolution = self._resolve_intent_value(intent=intent, question_text=question_text, field_name=field_name, field_type=field_type)
            if resolution is not None:
                return AnswerResolution(
                    answer=resolution.answer,
                    source=f"capability:{portal}:{intent}:{capability.submit_policy}",
                    matched_rule=capability.resolver_mode,
                )
        return self.resolve(question_text=question_text, field_name=field_name, field_type=field_type, options=options)

    def capability_for_field(self, *, portal: str, question_text: str, field_name: str = "", field_type: str = "") -> FieldCapability | None:
        intent = self.classify_intent(question_text=question_text, field_name=field_name)
        return self._capability_for(portal=portal, field_type=field_type, intent=intent)

    def _resolve_with_llm(
        self,
        *,
        question_text: str,
        field_name: str,
        field_type: str,
        options: list[str] | None = None,
    ) -> AnswerResolution | None:
        api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        if not api_key:
            return None

        try:
            from anthropic import Anthropic
        except ImportError:
            return None

        model = self.apply_anthropic_model or "claude-sonnet-4-6"
        tool_name = "submit_application_answer"
        tool_schema = {
            "name": tool_name,
            "description": "Submit a grounded, truthful, and policy-compliant answer to the job application question.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "answer": {
                        "type": "string",
                        "description": "The exact string answer to fill into the form field, or exact option to select.",
                    },
                    "rationale": {
                        "type": "string",
                        "description": "Brief explanation of grounding in candidate facts or policies.",
                    },
                },
                "required": ["answer"],
            },
        }

        try:
            client = Anthropic(api_key=api_key, timeout=30.0)
            prompt = self._build_llm_question_prompt(
                question_text=question_text,
                field_name=field_name,
                field_type=field_type,
                options=options,
            )
            message = client.messages.create(
                model=model,
                max_tokens=1000,
                system=self._build_llm_system_prompt(),
                messages=[{"role": "user", "content": prompt}],
                tools=[tool_schema],
                tool_choice={"type": "tool", "name": tool_name},
            )
            for block in message.content:
                if getattr(block, "type", "") == "tool_use" and getattr(block, "name", "") == tool_name:
                    tool_input = getattr(block, "input", {})
                    if isinstance(tool_input, dict):
                        raw_answer = str(tool_input.get("answer") or "").strip()
                        if raw_answer:
                            chosen_answer = raw_answer
                            if options:
                                exact_opt = next((opt for opt in options if opt.strip().lower() == raw_answer.lower()), None)
                                if exact_opt is not None:
                                    chosen_answer = exact_opt
                            self._persist_learned_answer(question_text=question_text, answer=chosen_answer)
                            return AnswerResolution(
                                answer=chosen_answer,
                                source=f"llm:anthropic:{model}",
                            )
        except Exception:
            return None
        return None

    def _build_llm_system_prompt(self) -> str:
        full_name = self.profile.identity.full_name or "Gabriel Linero"
        city = self.profile.identity.city or "Los Angeles"
        region = self.profile.identity.region or "CA"
        country = self.profile.identity.country or "United States"
        degree = self.profile.education.degree or "Master of Science in Computer Science"
        school = self.profile.education.school or "University of Southern California"
        gpa = self.profile.education.gpa or "3.67"
        major = self.profile.education.major or "Computer Science"

        return f"""You are answering job application questions truthfully, accurately, and compellingly on behalf of the candidate, {full_name}.

Candidate Verified Profile:
- Name: {full_name}
- Location: {city}, {region}, {country}
- Education: {degree} in {major}, {school} (GPA: {gpa})
- Work Authorization: Legally authorized to work in the United States.
- Visa Sponsorship: Does NOT require visa sponsorship now or in the future.
- Work Arrangement: Willing and able to work in-office, hybrid, or remote. Willing to relocate and open to travel.

Candidate Verified Experience & Projects:
1. Impatico (Founding Engineer / Full-Stack AI Engineer):
   - Engineered an end-to-end agentic document extraction pipeline processing 1,000+ complex corporate sustainability reports.
   - Built hybrid retrieval (vector + BM25) and instrumented tracing with Arize Phoenix and OpenTelemetry to eliminate latency bottlenecks and hallucinations.
   - Built regression eval datasets that improved structured data extraction precision from 50% to 80%.
2. EPAM Systems / Baker Hughes (Software / Data Engineer):
   - Developed real-time industrial IoT data quality and sensor anomaly detection on Apache Kafka and Apache Spark, catching 95% of invalid records at ingress.
   - Implemented Model Context Protocol (MCP) and tool-calling microservices for natural language data querying.
3. Perficient / American Chemical Society (Data Engineer):
   - Designed high-throughput Spark data processing pipelines on AWS EMR, reducing runtime from 24 hours to under 1 hour and saving $10,000/month.

Strict Rules & Policies:
1. Grounding: All answers must be strictly grounded in the verified profile facts and projects above. NEVER fabricate companies, degrees, tools, or metrics.
2. Compliance & Eligibility:
   - Work authorization questions -> Affirm authorization (Yes).
   - Visa sponsorship questions -> Decline sponsorship requirement (No).
   - Onsite / hybrid / relocation / travel questions -> Affirm willingness (Yes).
   - Background check consent -> Affirm consent (Yes).
   - Age of majority / 18+ -> Affirm (Yes).
3. Option Selection: If available options are provided, you MUST pick the option that best represents the candidate.
4. Essay / Free-Text Questions:
   - Keep answers concise: 1 cohesive paragraph (80-150 words).
   - Write in confident first-person active voice ("I built...", "I optimized...").
   - NEVER regurgitate the company's mission statement or start with generic filler ("I am thrilled to apply..."). Jump directly into the candidate's technical bridge and relevant engineering impact.
   - Include specific metrics from the verified experience above.
5. Always submit the final answer using the submit_application_answer tool.
"""

    def _build_llm_question_prompt(
        self,
        *,
        question_text: str,
        field_name: str,
        field_type: str,
        options: list[str] | None = None,
    ) -> str:
        parts: list[str] = []
        if self.job_metadata:
            company = self.job_metadata.get("company", "").strip()
            title = self.job_metadata.get("title", "").strip()
            desc = self.job_metadata.get("description", "").strip()
            if company or title:
                parts.append(f"Target Role: {title} at {company}".strip())
            if desc:
                parts.append(f"Job Description Excerpt:\n{desc[:1200]}")

        parts.append(f"Question: {question_text}")
        if field_name:
            parts.append(f"Form Field Name: {field_name}")
        if field_type:
            parts.append(f"Field Type: {field_type}")
        if options:
            formatted_opts = "\n".join(f"- {opt}" for opt in options)
            parts.append(f"Available Options (Select one exactly):\n{formatted_opts}")

        return "\n\n".join(parts)

    def _persist_learned_answer(self, *, question_text: str, answer: str) -> None:
        clean_q = question_text.strip()
        clean_a = answer.strip()
        rule = AnswerRule(match_type="exact", pattern=clean_q, answer=clean_a)
        self.answers.question_overrides.append(rule)

        if not self.profile_root or not self.profile_name:
            return

        answers_path = Path(self.profile_root).expanduser() / self.profile_name / "application_answers.json"
        if not answers_path.exists():
            return

        try:
            data = json.loads(answers_path.read_text(encoding="utf-8"))
            overrides = data.get("question_overrides")
            if not isinstance(overrides, list):
                overrides = []
                data["question_overrides"] = overrides
            existing = next(
                (
                    r
                    for r in overrides
                    if isinstance(r, dict)
                    and r.get("match_type") == "exact"
                    and r.get("pattern") == clean_q
                ),
                None,
            )
            if existing is not None:
                existing["answer"] = clean_a
            else:
                overrides.append({
                    "match_type": "exact",
                    "pattern": clean_q,
                    "answer": clean_a,
                })
            temp_path = answers_path.with_suffix(".tmp")
            temp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            temp_path.replace(answers_path)
        except Exception:
            pass

    def _structured_key_for(self, *, question: str, field_name: str) -> str:
        if field_name and field_name in self._structured:
            return field_name
        if field_name.startswith("school") or field_name.startswith("university"):
            return "education.school"
        if question.rstrip("*").strip() in {
            "school",
            "school or university",
            "university",
            "college",
            "institution",
            "school name",
            "university or college",
            "college/university",
            "university/college",
        }:
            return "education.school"
        if (
            field_name in {"phone", "phone_number", "mobile"}
            or question.rstrip("*").strip() in {"phone", "phone number", "mobile"}
        ):
            return "identity.phone"
        if (
            field_name in {"state", "state/province", "region", "province", "countryregion"}
            or question.rstrip("*").strip() in {"state", "state/province", "region", "province", "department"}
            or any(term in question for term in ("state or canadian province", "state or province", "state do you reside", "province do you reside"))
        ):
            return "identity.region"

        if question.rstrip("*").strip() in {"location", "current location"}:
            return "identity.city"

        for patterns, key in _QUESTION_FIELD_MAP:
            if any(_question_contains_pattern(question, pattern) or pattern == field_name for pattern in patterns):
                if key == "identity.full_name" and (
                    len(question) > 60
                    or any(
                        term in question
                        for term in (
                            "related to", "referral", "who currently works", "referrer", "emergency contact",
                            "relatives", "family", "company", "employer", "organization", "school", "university", "college",
                            "confirm", "happy to continue", "identification", "documents", "privacy notice", "personal details",
                        )
                    )
                ):
                    continue
                if key == "identity.city" and any(term in question for term in ("council", "government", "agency", "elected", "utility", "commission")):
                    continue
                if key == "work_authorization.opt" and any(term in question for term in (
                    "opt-in", "opt in", "opt-out", "opt out", "option", "optional",
                    "text", "sms", "message", "receive", "notification", "mobile"
                )):
                    continue
                if key in {"identity.github_url", "identity.linkedin_url", "identity.portfolio_url"} and any(
                    term in question for term in ("years", "experience", "how many", "level of", "proficiency", "skill")
                ):
                    continue
                if key == "identity.linkedin_url" and any(
                    term in question for term in ("did you learn", "did you hear", "where on linkedin")
                ):
                    continue
                if key == "identity.portfolio_url" and any(term in question for term in ("former employee", "previously employed", "previous worker", "worked for", "affiliates", "subsidiaries")):
                    continue
                if key == "identity.email" and (
                    "previousworker" in field_name.lower()
                    or "previous_worker" in field_name.lower()
                    or any(term in question for term in (
                        "contact you by email", "consent", "retain", "retaining", "news",
                        "opportunities", "updates", "sms", "whatsapp", "text message", "communications via",
                        "former employee", "previously employed", "previous worker", "employee id",
                    ))
                ):
                    continue
                if key == "preferences.salary_min_usd" and any(term in question for term in ("hourly or salary", "salary or hourly", "comfortable with the advertised", "are you comfortable")):
                    continue
                if key == "education.gpa" and any(term in question for term in ("do you have", "have you", "is your", "above", "higher", "minimum", "at least", "greater")):
                    continue
                if key == "education.degree" and any(term in question for term in ("are you currently enrolled", "currently enrolled in", "pursuing a degree", "enrolled in a", "certification program", "actively enrolled", "are you actively enrolled")):
                    continue
                if key == "identity.country" and any(term in question for term in ("work", "authorized", "eligible", "right to", "permit", "sponsor", "legal", "citizen", "are you", "do you", "is")):
                    continue
                if key == "employment.current_company" and any(term in question for term in (
                    "does your", "did your", "has your", "is your", "if you are", "utilize", "use",
                    "product", "employed by", "worked for", "affiliates", "subsidiaries", "conflict",
                    "relationship", "relative", "family", "client", "vendor", "competitor"
                )):
                    continue
                return key



        return ""


    def _capability_for(self, *, portal: str, field_type: str, intent: str | None) -> FieldCapability | None:
        if intent is None:
            return None
        normalized_widget = field_type.strip().lower()
        for capability in _FIELD_CAPABILITIES:
            if capability.portal != portal:
                continue
            if normalized_widget not in capability.widget_types:
                continue
            if intent not in capability.intents:
                continue
            return capability
        return None
    def _resolve_intent_value(
        self,
        *,
        intent: str,
        question_text: str,
        field_name: str,
        field_type: str,
    ) -> AnswerResolution | None:
        question = _normalize_question_text(question_text)
        return self._computed_answer(question=question, field_name=field_name.strip().lower(), field_type=field_type.strip().lower(), forced_intent=intent)

    def _computed_answer(self, *, question: str, field_name: str, field_type: str, forced_intent: str | None = None) -> AnswerResolution | None:
        normalized_field_name = field_name.lower()

        # User-declared global policy: U.S. work authorization is affirmed and
        # current or future sponsorship is declined, regardless of portal wording.
        if _is_us_sponsorship_question(question):
            return AnswerResolution(answer="No", source="policy:work_authorization.no_sponsorship")

        if _is_us_work_authorization_question(question):
            return AnswerResolution(answer="Yes", source="policy:work_authorization.us_authorized")

        if (
            field_type == "password"
            or "password" in normalized_field_name
            or "password" in question
        ):
            default_pwd = (
                self.answers.field_defaults.get("account_password")
                or self.answers.field_defaults.get("password")
                or self.default_account_password
                or os.getenv("JOB_HUNTER_APPLY_DEFAULT_ACCOUNT_PASSWORD", "").strip()
            )
            if default_pwd:
                return AnswerResolution(answer=default_pwd, source="default:account_password")

        if (
            "match your legal name" in question
            or "legal name as shown on" in question
        ):
            return AnswerResolution(answer="Yes", source="computed:identity.legal_name_match")

        if "first name" in question or field_name.endswith("first_name") or field_name == "first_name":
            first_name = _first_name(self._structured.get("identity.full_name", ""))
            if first_name:
                return AnswerResolution(answer=first_name, source="computed:identity.first_name")

        if (
            "last name" in question
            or "family name" in question
            or field_name.endswith("last_name")
            or field_name == "last_name"
        ):
            last_name = _last_name(self._structured.get("identity.full_name", ""))
            if last_name:
                return AnswerResolution(answer=last_name, source="computed:identity.last_name")

        if (
            "what degree" in question
            or "what degree are you" in question
            or "what degree are you currently enrolled" in question
            or "degree are you currently enrolled" in question
            or "degree are you working towards" in question
            or "what degree are you working towards" in question
            or "highest degree obtained" in question
        ):
            degree = _canonical_degree(self._structured.get("education.degree", "").strip()) or "Master's Degree"
            return AnswerResolution(answer=degree, source="computed:education.degree")

        if (
            "currently enrolled in a certification program" in question
            or ("currently enrolled" in question and ("degree program" in question or "associate" in question))
            or "are you currently enrolled" in question
            or "are you actively enrolled" in question
            or "actively enrolled" in question
            or "will you be enrolled" in question
            or "enrolled in a degree program" in question
            or "current student aiming to complete" in question
            or "aiming to complete my degree" in question
            or "aiming to complete your degree" in question
            or "current student aiming" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:education.currently_enrolled")

        if (
            "have you completed the following level of education" in question
            or ("have you completed" in question and "level of education" in question)
        ):
            if "bachelor" in question or "high school" in question or "secondary" in question:
                return AnswerResolution(answer="Yes", source="computed:education.completed_level")
            if "master" in question or "phd" in question or "doctorate" in question:
                return AnswerResolution(answer="No", source="computed:education.completed_level")

        if (
            not any(kw in question for kw in ("year", "when", "what year", "date", "employed", "employee", "subsidiar", "worked"))
            and ("do you have" in question or "have you" in question or "did you" in question or "will you" in question)
            and ("degree" in question or "bachelor" in question or "master" in question or "practical experience" in question or "obtain" in question or "complete your" in question or "complete a" in question or "completed your" in question or "completed a" in question)
        ):
            return AnswerResolution(answer="Yes", source="computed:education.has_degree")

        if "graduation month" in question or "month of graduation" in question or ("month" in question and "graduat" in question):
            month = _graduation_month_name(self._structured.get("education.graduation_date", ""))
            if month:
                return AnswerResolution(answer=month, source="computed:education.end_month")

        if (
            "redact or remove age-identifying" in question
            or "age-identifying information" in question
            or "you will not be penalized for redacting" in question
        ):
            return AnswerResolution(answer="true" if field_type == "checkbox" else "Yes", source="policy:agreement.consent")

        if (
            ("currently pursuing" in question or "pursuing a" in question)
            and ("graduat" in question or "degree" in question)
            and any(term in question for term in ("or earlier", "by ", "before ", "2027", "2028", "2029"))
        ):
            return AnswerResolution(answer="Yes", source="policy:education.currently_enrolled")

        if "are you happy to continue with your application" in question or (
            "must confirm" in question and "personal details" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:agreement.consent")

        if (
            field_type not in {"checkbox", "checkbox-group"}
            and not any(term in question for term in ("redact", "age-identifying", "penalized", "or earlier", "or later", "currently pursuing"))
            and (
                "what year did you graduate" in question
                or "what year will you graduate" in question
                or "year did you graduate" in question
                or "year you graduated" in question
                or "graduation year" in question
                or (("year" in question or "date" in question) and "graduat" in question and "month" not in question)
            )
        ):
            year = _graduation_year(self._structured.get("education.graduation_date", ""))
            if year:
                return AnswerResolution(answer=year, source="computed:education.end_year")

        if "pronounce" in question or "phonetic" in question:
            return AnswerResolution(answer="GAH-bree-el lee-NEH-roh", source="policy:identity.phonetic_name")

        if "gpa" in question and any(term in question for term in ("above", "higher", "minimum", "at least", "greater")):
            return AnswerResolution(answer="Yes", source="heuristic:gpa_threshold_met")

        if "gpa" in question:
            gpa = self._structured.get("education.gpa", "").strip() or "3.67"
            return AnswerResolution(answer=gpa, source="computed:education.gpa")

        if (
            ("currently pursuing a major" in question and "following disciplines" in question)
            or "currently pursuing a degree in" in question
            or "pursuing a degree in" in question
        ):
            major = self._structured.get("education.major", "").lower()
            recognized_disciplines = ("computer science", "computer engineering", "data science", "artificial intelligence")
            if major:
                is_listed = any(
                    discipline in question and discipline in major for discipline in recognized_disciplines
                )
                return AnswerResolution(
                    answer="Yes" if is_listed else "No",
                    source="computed:education.major_eligibility",
                )

        if (
            ("degree" in question or "highest level of education" in question or field_name.startswith("degree"))
            and "gpa" not in question
            and not any(phrase in question for phrase in ("degree of", "relative of", "what university", "what school", "what college", "university are you", "school are you"))
        ):
            degree = _canonical_degree(self._structured.get("education.degree", ""))
            if degree:
                return AnswerResolution(answer=degree, source="computed:education.degree")

        if (
            forced_intent == "consent_required"
            or "provide your consent" in question
            or "has my consent" in question
            or "consent to the terms and conditions" in question
            or ("consent" in question and ("demographic" in question or "survey" in question))
            or "gdpr" in normalized_field_name
            or "gdpr" in question
            or normalized_field_name == "accepttermsandagreements"
        ):
            return AnswerResolution(answer="true" if field_type == "checkbox" else "Yes", source="computed:consent_acknowledgement")

        if (
            forced_intent == "current_location"
            or "current location" in question
            or "where are you located" in question
            or "where are you currently located" in question
        ):
            city = self._structured.get("identity.city", "").strip()
            region = self._structured.get("identity.region", "").strip()
            if city and region:
                return AnswerResolution(answer=f"{city}, {region}", source="computed:identity.location")
            if city:
                return AnswerResolution(answer=city, source="computed:identity.location")

        if "under 18" in question:
            return AnswerResolution(answer="I am over the age of 18 - N/A", source="computed:eligibility.over_18")

        if (
            "18 or older" in question
            or "at least 18 years old" in question
            or "18 years of age" in question
            or "age 18" in question
            or "18 or over" in question
            or "over 18" in question
        ):
            return AnswerResolution(answer="Yes", source="computed:eligibility.age_of_majority")

        if (
            "minimum qualification" in question
            or "basic qualification" in question
            or "preferred qualification" in question
            or "meet the requirements" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:eligibility.meets_minimum_qualifications")

        if "essential functions" in question:
            return AnswerResolution(answer="Yes", source="policy:eligibility.essential_functions")

        if "background check" in question or "background investigation" in question:
            return AnswerResolution(answer="Yes", source="policy:eligibility.background_check")

        if "ernst & young" in question or "ernst and young" in question:
            return AnswerResolution(answer="No", source="policy:prior_employer.no")

        if (
            "non-competition" in question
            or "non-compete" in question
            or "non-disclosure" in question
            or "non-solicitation" in question
            or "limit your ability to compete" in question
            or "limit your ability to perform" in question
            or "subject to any agreement" in question
            or "prohibit or restrict you from recruiting" in question
        ):
            return AnswerResolution(answer="No", source="policy:employment.no_conflicting_agreement")

        if (
            ("i acknowledge" in question or "i will comply" in question or "i agree" in question or "by applying" in question or "i understand" in question)
            and any(term in question for term in ("policy", "policies", "expectation", "expectations", "code of conduct"))
        ):
            return AnswerResolution(answer="Yes", source="policy:terms_acknowledgement")

        if (
            "conflict of interest" in question
            or "relative of a current public official" in question
            or ("immediate family" in question and "relationships" in question)
        ):
            return AnswerResolution(answer="No", source="policy:employment.no_conflict_of_interest")


        if "intellectual property rights" in question or "patents, trademarks" in question:
            return AnswerResolution(answer="No", source="policy:employment.no_ip_rights")

        if (
            "secondary non-intel" in question
            or ("board of directors" in question and "non-intel" in question)
            or "if hired, do you intend to" in question
            or "do you intend to (select all that apply)" in question
        ):
            return AnswerResolution(answer="Neither", source="policy:employment.outside_activities_neither")


        if "department of defense" in question or "dod" in question.split():
            return AnswerResolution(answer="No", source="policy:employment.no_dod")

        if "federal, state or local government" in question:
            return AnswerResolution(answer="No", source="policy:employment.no_government")

        if (
            "cuba" in question
            or "north korea" in question
            or "syria" in question
            or "crimea" in question
            or "sanctioned countr" in question
            or "embargoed countr" in question
        ):
            return AnswerResolution(answer="No", source="policy:work_authorization.no_sanctioned_country")

        if "export control" in question:
            if not any(phrase in question for phrase in ("which option", "please select", "select which", "select one", "applicable option")):
                return AnswerResolution(answer="Yes", source="policy:work_authorization.export_control_authorized")

        if "currently a" in question and "employee" in question:
            return AnswerResolution(answer="No", source="policy:employment.not_current_employee")

        if "current employee" in question:
            return AnswerResolution(answer="No", source="policy:employment.not_current_employee")

        if "previously applied" in question:
            return AnswerResolution(answer="No", source="policy:employment.not_previously_applied")

        if "eligible to begin employment immediately" in question or "eligible to begin employment" in question:
            return AnswerResolution(answer="Yes", source="policy:employment.eligible_immediately")

        if "h-1b" in question or "h1b" in question:
            return AnswerResolution(answer="No", source="policy:work_authorization.no_h1b")

        if "years have you been active on the platform" in question:
            return AnswerResolution(answer="3-5 years", source="policy:experience.platform_tenure")

        if "creator economy" in question:
            return AnswerResolution(answer="None", source="policy:experience.creator_economy")

        if "country/region do you have citizenship" in question or "country of citizenship" in question:
            return AnswerResolution(answer="United States of America (USA)", source="policy:identity.citizenship")

        if "expected total base pay compensation" in question or "expected base pay" in question:
            return AnswerResolution(answer="$120,000", source="policy:compensation.base_pay")


        if "valid driver's license" in question or "valid drivers license" in question:
            drivers_license = str(self.answers.field_defaults.get("valid_drivers_license", "")).strip().lower()
            if drivers_license in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="policy:identity.valid_drivers_license")

        if "ai-assisted resume-screening" in question or "automated screening" in question:
            screening_opt_in = str(self.answers.field_defaults.get("ai_resume_screening_opt_in", "")).strip().lower()
            if screening_opt_in in {"true", "yes", "1", "opt in"}:
                return AnswerResolution(answer="Opt In", source="policy:application.ai_resume_screening")

        if "pursue a cpa" in question or "pursuing a cpa" in question:
            cpa_intent = str(self.answers.field_defaults.get("pursue_cpa", "")).strip().lower()
            if cpa_intent in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="policy:education.pursue_cpa")

        if (
            "active student" in question
            or "currently enrolled" in question
            or "current student" in question
            or "graduated within the past" in question
            or "enrolled in a degree" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:education.active_student")

        if "conferences/career fairs" in question or "conferences or career fairs" in question or ("conferences" in question and "career fairs" in question):
            return AnswerResolution(answer="None of the above", source="policy:recruiting_events.none")

        if (
            "degree are you working towards" in question
            or "what degree are you working towards" in question
            or "what degree are you currently enrolled in" in question
            or "what degree are you" in question
            or "degree are you currently enrolled in" in question
            or "highest degree obtained" in question
        ):
            degree = _canonical_degree(self._structured.get("education.degree", "").strip()) or "Master's Degree"
            return AnswerResolution(answer=degree, source="computed:education.degree")

        if (
            "are you a citizen of the country" in question
            or "citizen of the country you'll be employed in" in question
            or "citizen of the country you’ll be employed in" in question
        ):
            return AnswerResolution(answer="No", source="heuristic:citizenship")

        if "gpa" in question and any(term in question for term in ("above", "higher", "minimum", "at least", "greater")):
            return AnswerResolution(answer="Yes", source="heuristic:gpa_threshold_met")

        if (
            "percentage" in question or "percent" in question or "%" in question
        ) and "travel" in question:
            return AnswerResolution(answer="0%", source="policy:preferences.travel_percentage")

        if (
            "open to travel" in question
            or "willing to travel" in question
            or "able to travel" in question
            or "travel requirement" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:preferences.travel_willingness")

        if (
            "geographic mobility" in question
            or "willing to relocate" in question
            or "open to relocate" in question
            or "open to relocating" in question
            or "open to relocation" in question
            or "willing to relocation" in question
        ):
            relocation_ok = self._structured.get("preferences.relocation_ok", "").strip().lower()
            if relocation_ok in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="computed:preferences.relocation_ok")
            return AnswerResolution(answer="No", source="computed:preferences.relocation_ok")

        if (
            ("able to work" in question or "willing to work" in question or "ability to work" in question or "able to commute" in question)
            and ("office" in question or "on-site" in question or "onsite" in question or "in-person" in question or "hybrid" in question)
        ):
            return AnswerResolution(answer="Yes", source="policy:preferences.work_from_office")



        if _is_close_relationship_question(question):
            close_relationship = str(
                self.answers.field_defaults.get("close_personal_relationship", "")
            ).strip().lower()
            if close_relationship in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="policy:employment.close_personal_relationship")

        if "currently work at" in question and "client" in question:
            client_relationship = str(
                self.answers.field_defaults.get("company_client_relationship", "")
            ).strip().lower()
            if client_relationship in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="policy:employment.company_client_relationship")

        if (
            "running for public office" in question
            or ("government entity" in question and "past two" in question)
        ):
            return AnswerResolution(answer="No", source="policy:public_office.no")



        if (
            "discharged" in question
            and "resign" in question
            and "termination" in question
        ):
            return AnswerResolution(answer="No", source="policy:employment_termination.no")

        if "application acknowledgement" in question and "i acknowledge" in question:
            return AnswerResolution(answer="I acknowledge", source="policy:application_acknowledgement.accept")

        if (
            "accurate and truthful" in question
            or ("affirm" in question and "information" in question and "correct" in question)
            or ("confirm" in question and "responses" in question and "accurate" in question)
        ):
            return AnswerResolution(answer="Yes", source="policy:application_truthfulness.confirm")

        if (
            "will not disclose or use" in question
            or ("confidential" in question and "proprietary information" in question)
            or ("former employer" in question and "confidential" in question)
        ):
            return AnswerResolution(answer="I agree", source="policy:confidentiality_acknowledgement.agree")

        if (
            "retaining your candidate profile" in question
            or "consent to ge vernova" in question
            or ("consent" in question and "future roles" in question)
            or ("consent" in question and "job opportunities" in question)
            or ("consent" in question and "retaining" in question)
        ):
            return AnswerResolution(answer="I consent", source="policy:candidate_profile_retention.consent")

        if (
            "agree to be contacted in future" in question
            or "contacted in future if you are a good fit" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:future_contact.consent")

        if "communication method" in question or "contacting you throughout the recruiting process" in question:
            return AnswerResolution(answer="Email", source="policy:recruiting_communication.email")

        if "hiredscore" in question:
            return AnswerResolution(
                answer="I agree to HiredScore (AI) being used to help prioritize review of my application. Hiring decisions are made by people.",
                source="policy:hiredscore.agree",
            )

        if "ge vernova segment" in question or "strong interest in a ge vernova segment" in question:
            return AnswerResolution(answer="Electrification", source="policy:ge_vernova_segment.electrification")

        if (
            "able to live in the country" in question
            or "live in the country where this role is located" in question
            or "live in the country where this position" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:residence_requirement.yes")

        if (
            "working onsite" in question
            or "work onsite" in question
            or "work on-site" in question
            or "work on site" in question
            or "able to work onsite" in question
            or "able to work on-site" in question
            or "onsite at our" in question
            or "onsite office" in question
            or "somerville office" in question
            or "5 days a week" in question
            or "comfortable being onsite" in question
            or "hybrid setting" in question
            or "working in a hybrid" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:onsite_work.yes")

        if (
            "3rd party integration" in question
            or "third party integration" in question
            or "third-party integration" in question
            or "making 3rd party" in question
        ):
            return AnswerResolution(answer="Yes", source="policy:experience.third_party_integrations")


        if "related to anyone" in question or "who currently works at" in question:
            return AnswerResolution(answer="No", source="policy:related_to_employee.no")

        if "previous weave employee" in question or "previous employee" in question:
            return AnswerResolution(answer="No", source="policy:previous_employee.no")

        if "which categories describe you" in question:
            return AnswerResolution(answer="Hispanic, Latinx or Spanish origin", source="policy:self_identify.ethnicity")

        if "lesbian, gay or bisexual" in question or "lgb" in question:
            return AnswerResolution(answer="No", source="policy:self_identify.lgb.no")

        if (
            "military status" in question
            or "military veteran or service member" in question
            or "served as part of the military" in question
            or "currently serving" in question
            or "armed forces" in question
            or "spouse or partner of someone serving" in question
            or ("serving" in question and "national guard" in question)
        ):
            return AnswerResolution(answer="No", source="policy:self_identify.veteran.no")









        if (
            "may waive my right to receive a copy" in question
            and "california civil code" in question
            and "public record" in question
        ):
            return AnswerResolution(answer="Waive", source="policy:california_public_record.waive")

        if "additional information for california residents" in question:
            region = self._structured.get("identity.region", "").strip().lower()
            if region in {"ca", "california"}:
                return AnswerResolution(answer="California Resident", source="computed:identity.california_resident")
            return AnswerResolution(answer="Not a California Resident", source="computed:identity.california_resident")

        if "california resident" in question:
            region = self._structured.get("identity.region", "").strip().lower()
            if region in {"ca", "california"}:
                return AnswerResolution(answer="Yes", source="computed:identity.california_resident")

        if (
            "reside within the united states" in question
            or "reside in the united states" in question
            or "resident of the united states" in question
            or "currently reside in the united states" in question
        ):
            return AnswerResolution(answer="Yes", source="computed:identity.us_resident")

        if "reside in this location" in question or "reside in this area" in question:
            city = self._structured.get("identity.city", "").strip().lower()
            if city and city in question:
                return AnswerResolution(answer="Yes", source="computed:identity.local_resident")

        if (
            "state or canadian province" in question
            or "state or province" in question
            or (("state" in question or "province" in question) and "reside" in question and "united states" not in question)
            or ("which state" in question)
        ):
            region = _canonical_region(self._structured.get("identity.region", "").strip())
            if region:
                return AnswerResolution(answer=region, source="computed:identity.region")

        if _is_prior_employment_question(question):
            prior_employers = _split_answer_values(
                self.answers.field_defaults.get("previous_employers", "")
            )
            if prior_employers:
                answer = "Yes" if any(employer in question for employer in prior_employers) else "No"
                return AnswerResolution(answer=answer, source="policy:employment_history")

        if (
            ("currently working at" in question or "ever worked at" in question)
            and any(token in question for token in ("employee", "intern", "contractor"))
        ):
            current_company = self._structured.get("employment.current_company", "").strip().lower()
            if current_company:
                answer = "Yes" if current_company in question else "No"
                return AnswerResolution(answer=answer, source="computed:employment.company_relationship")

        if "country of the position you are applying" in question:
            country = _canonical_country(self._structured.get("identity.country", "").strip())
            if country:
                return AnswerResolution(answer=country, source="computed:position.country")

        if question == "country" or question == "country*" or normalized_field_name == "country":
            country = _canonical_country(self._structured.get("identity.country", "").strip())
            if country:
                return AnswerResolution(answer=country, source="computed:identity.country")

        # Address fields — pulled from field_defaults so they can be overridden
        # per-profile without touching the resolver logic.
        if (
            "address line 1" in question
            or normalized_field_name in {"address_line_1", "addressline1", "address1", "streetaddress"}
        ):
            addr = str(self.answers.field_defaults.get("address_line_1") or
                       self.answers.field_defaults.get("street_address") or "").strip()
            if addr:
                return AnswerResolution(answer=addr, source="policy:identity.address_line_1")

        if (
            "address line 2" in question
            or normalized_field_name in {"address_line_2", "addressline2", "address2", "apartment", "apt", "unit"}
        ):
            addr2 = str(self.answers.field_defaults.get("address_line_2") or
                        self.answers.field_defaults.get("apartment") or
                        self.answers.field_defaults.get("unit") or "").strip()
            if addr2:
                return AnswerResolution(answer=addr2, source="policy:identity.address_line_2")


        if (
            "zip code" in question
            or "postal code" in question
            or normalized_field_name in {"zip_code", "zipcode", "postalcode", "postal_code", "zip"}
        ):
            postal = str(self.answers.field_defaults.get("zip_code") or
                         self.answers.field_defaults.get("postal_code") or "").strip()
            if postal:
                return AnswerResolution(answer=postal, source="policy:identity.zip_code")

        if (
            "consent to receive automated" in question
            or "receive automated calls" in question
            or "receive sms" in question
            or "sms text notifications" in question
            or "text notifications" in question
            or "mobile text message" in question
            or "text message updates" in question
            or "receive text messages" in question
        ):
            if "walmart" in question:
                return AnswerResolution(answer="Opt-In to receive text messages from Walmart", source="policy:sms_consent.opt_in")
            return AnswerResolution(answer="Yes", source="policy:sms_consent.opt_in")

        if (
            question.rstrip("* ").strip() == "county"
            or ("county" in question and "country" not in question)
            or normalized_field_name in {"county", "addresscounty", "address_county"}
        ):
            county = str(self.answers.field_defaults.get("county") or "").strip()
            if county:
                return AnswerResolution(answer=county, source="policy:identity.county")

        if "specific source" in question or normalized_field_name in {"specific_source", "specificsource"}:
            return AnswerResolution(answer="Company Website", source="policy:how_did_you_hear")

        if "how did you hear about exa" in question:
            return AnswerResolution(answer="GitHub", source="policy:how_did_you_hear.github")

        if "where on linkedin did you learn" in question:
            return AnswerResolution(answer="Job Board", source="policy:how_did_you_hear.linkedin_job_board")

        if (
            "how did you first learn" in question
            or "how did you learn about" in question
            or ("source" in question and "influenced your decision" in question)
        ):
            return AnswerResolution(answer="LinkedIn", source="policy:how_did_you_hear.linkedin")

        if "comfortable with the advertised range" in question or ("salary requirements" in question and "comfortable" in question):
            return AnswerResolution(answer="Agree", source="policy:compensation.advertised_range_agree")

        if "located in or near to the city" in question and "willing to relocate" in question:
            return AnswerResolution(answer="Yes, I am willing to relocate at my own expense", source="policy:preferences.relocate_own_expense")

        if "how soon would you be available to start" in question:
            return AnswerResolution(answer="Immediately available", source="policy:availability.immediately")

        if (
            "available to start" in question
            or "desired start date" in question
            or "earliest start date" in question
            or "availability to start" in question
            or "availability start date" in question
            or "when would you be available" in question
            or "when can you start" in question
            or ("earliest" in question and "start" in question)
            or "earliest date" in question
            or (
                "start date" in question
                and not any(k in question for k in ["year", "month", "day", "experience", "education", "school", "employer", "attended", "from"])
                and not any(k in field_name.lower() for k in ["year", "month", "day", "exp", "edu"])
            )
        ):
            start_date = str(self.answers.field_defaults.get("available_start_date", "05/18/2026")).strip()
            return AnswerResolution(answer=start_date, source="policy:availability.start_date")

        if "earliest month" in question or "month you'd be able to join" in question or "month you would be able to join" in question:
            return AnswerResolution(answer="May 2026", source="policy:availability.start_month")

        if "notice period" in question:
            answer = str(self.answers.field_defaults.get("notice_period", "Immediately")).strip()
            return AnswerResolution(answer=answer, source="policy:availability.notice_period")

        if "high school diploma" in question or "high school" in question or bool(re.search(r"\bged\b", question)):
            return AnswerResolution(answer="Yes", source="computed:education.high_school_diploma")

        if "pursuing further education" in question or "currently enrolled" in question or "actively enrolled" in question or "active student" in question or "pursuing a degree" in question:
            return AnswerResolution(answer="Yes", source="policy:education.currently_enrolled")

        if "applying for an internship" in question or "applying for a co-op" in question or "internship/co-op" in question:
            return AnswerResolution(answer="Yes", source="policy:job.is_internship")

        if "applying for a full-time role" in question or "applying for a full time role" in question:
            is_fulltime = self.answers.field_defaults.get("is_fulltime", "").strip().lower()
            if is_fulltime in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="policy:job.is_fulltime")
            if is_fulltime in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="policy:job.is_fulltime")
            grad_date = self._structured.get("education.graduation_date", "")
            return AnswerResolution(answer="No" if grad_date else "Yes", source="policy:job.is_fulltime")

        if (
            "available to go to the office" in question
            or "report to the office" in question
            or "work in the office" in question
            or "times per week" in question
            or ("days per week" in question and "how many" not in question)
        ):
            return AnswerResolution(answer="Yes", source="policy:preferences.office_availability")

        if "post-secondary education opportunity" in question or "education opportunity are you currently pursuing" in question:
            degree = self._structured.get("education.degree", "").strip()
            if "m" in degree.lower() or "master" in degree.lower():
                return AnswerResolution(answer="Master's Degree (MS/MA/etc)", source="computed:education.degree")
            if "b" in degree.lower() or "bachelor" in degree.lower():
                return AnswerResolution(answer="Bachelor's Degree (BA/BS /etc)", source="computed:education.degree")
            return AnswerResolution(answer="Master's Degree (MS/MA/etc)", source="computed:education.degree")

        if (
            "what degree" in question
            or "what degree are you" in question
            or "what degree are you currently enrolled" in question
            or "degree are you currently enrolled" in question
            or "degree are you working towards" in question
            or "what degree are you working towards" in question
            or "highest degree obtained" in question
        ):
            degree = _canonical_degree(self._structured.get("education.degree", "").strip()) or "Master's Degree"
            return AnswerResolution(answer=degree, source="computed:education.degree")

        if (
            "currently enrolled in a certification program" in question
            or ("currently enrolled" in question and ("degree program" in question or "associate" in question))
        ):
            return AnswerResolution(answer="Yes", source="policy:education.currently_enrolled")

        if ("based in san francisco" in question and "relocating" in question) or ("open to relocating" in question and "based in" in question):
            return AnswerResolution(answer="Open to relocating", source="computed:preferences.relocation_choice")

        if "require visa sponsorship to work in your selected location" in question or ("require visa sponsorship" in question and "expire" in question):
            return AnswerResolution(
                answer="No, I am authorized to work in the US for any employer without sponsorship.",
                source="computed:work_authorization.visa_sponsorship_explanation",
            )

        if "why are you interested in this role at prophet security" in question or "prophet security" in question:
            return AnswerResolution(
                answer="Autonomous security operations require high-throughput telemetry ingestion, low-latency alert triage, and deterministic verification to prevent false positives in high-stakes environments. Having built streaming anomaly detection pipelines at EPAM that intercepted 95% of malformed telemetry before reaching downstream stores, and engineered observable agentic extraction workflows at Impatico with OpenTelemetry, I want to contribute directly to Prophet Security's investigation engine and backend data pipelines to help automate alert investigation at scale.",
                source="essay:interest_in_company.prophet_security",
            )

        if "why are you interested in working at exa" in question or ("why are you interested in" in question and "exa" in question):
            return AnswerResolution(
                answer="I'm excited about Exa's mission to build neural search for AI models and developers. Having built embedding retrieval systems and agentic extraction pipelines, I want to contribute to Exa's web-scale indexing, reranking, and search infrastructure.",
                source="essay:interest_in_company.exa",
            )

        if "something you worked on that you were proud of" in question or "proud of" in question:
            return AnswerResolution(
                answer="I built an end-to-end agentic document extraction and evaluation pipeline that parsed multi-format ESG and financial filings with 94% accuracy, optimizing LLM token throughput with hybrid OCR and schema-validated JSON outputs.",
                source="essay:proud_project",
            )

        if "what motivates you" in question:
            return AnswerResolution(
                answer="I am motivated by solving core retrieval, performance, and distributed systems challenges—transforming unstructured web data into fast, clean, and semantically rich APIs that power autonomous AI agents.",
                source="essay:motivation",
            )






        if normalized_field_name in {"region2", "countryregion"}:
            state = self._structured.get("identity.region", "").strip()
            if state:
                return AnswerResolution(answer="California" if state.upper() == "CA" else state, source="structured:identity.region")



        if "compensation expectation" in question or "salary expectation" in question or "expected salary" in question:
            compensation = self._structured.get("preferences.salary_min_usd", "").strip()
            if compensation:
                return AnswerResolution(answer=compensation, source="computed:preferences.salary_min_usd")

        if forced_intent == "work_auth_us" or "legally authorized to work in the united states" in question:
            authorized = self._structured.get("work_authorization.us_work_authorized", "").strip().lower()
            if authorized in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="computed:work_authorization.us_work_authorized")
            if authorized in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="computed:work_authorization.us_work_authorized")

        if "authorized to work in the united states" in question:
            authorized = self._structured.get("work_authorization.us_work_authorized", "").strip().lower()
            if authorized in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="computed:work_authorization.us_work_authorized")
            if authorized in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="computed:work_authorization.us_work_authorized")

        if (
            forced_intent == "future_sponsorship_us"
            or "require employer sponsorship" in question
            or ("require" in question and "sponsorship" in question and "immigration" not in question and "medpace" not in question)
            or ("need" in question and "sponsorship" in question and "immigration" not in question and "medpace" not in question)
        ):
            sponsorship = self._structured.get("work_authorization.requires_future_sponsorship", "").strip().lower()
            if sponsorship in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="computed:work_authorization.requires_future_sponsorship")
            if sponsorship in {"false", "no", "0"}:
                return AnswerResolution(answer="No", source="computed:work_authorization.requires_future_sponsorship")

        if (
            forced_intent == "employment_eligibility_us"
            or "please select the statement that best applies to you" in question
            or "statement that best describes your work authorization" in question
            or "statement that best applies to your authorization" in question
        ):
            authorized = self._structured.get("work_authorization.us_work_authorized", "").strip().lower()
            sponsorship = self._structured.get("work_authorization.requires_future_sponsorship", "").strip().lower()
            if authorized in {"true", "yes", "1"} and sponsorship in {"false", "no", "0"}:
                return AnswerResolution(
                    answer="__work_auth_us_no_sponsorship__",
                    source="computed:work_authorization.employment_eligibility",
                )
            if authorized in {"true", "yes", "1"} and sponsorship in {"true", "yes", "1"}:
                return AnswerResolution(
                    answer="__work_auth_us_sponsorship_required__",
                    source="computed:work_authorization.employment_eligibility",
                )
            if authorized in {"false", "no", "0"}:
                return AnswerResolution(
                    answer="__work_auth_us_not_authorized__",
                    source="computed:work_authorization.employment_eligibility",
                )


        if forced_intent == "on_site_acknowledgement":
            return AnswerResolution(answer="Yes", source="computed:preferences.on_site_acknowledgement")

        if (
            "phone device type" in question
            or "phone type" in question
            or normalized_field_name in {"phonetype", "phone_type"}
        ):
            return AnswerResolution(answer="Mobile", source="computed:identity.phone_device_type")

        if (
            "address type" in question
            or normalized_field_name in {"addresstype", "address_type"}
        ):
            return AnswerResolution(answer="Home", source="computed:identity.address_type")


        if "other opportunities" in question or "considered for other" in question or "future opportunities" in question:
            return AnswerResolution(answer="Yes", source="policy:future_opportunities")

        if "convicted of" in question or "pled guilty" in question or "criminal or drug related" in question:
            return AnswerResolution(answer="No", source="policy:criminal_history")

        if (
            "related to a current or previous employee" in question
            or "relatives currently employed" in question
            or ("immediate family members" in question and "employee" in question)
            or ("family members" in question and "employee" in question)
            or ("personal relationships" in question and "employed" in question)
            or ("personal relationships" in question and "employee" in question)
            or ("personal relationship" in question)
            or "closely related" in question
            or ("relatives employed" in question)
            or ("relatives" in question and ("work" in question or "employed" in question))
            or ("family" in question and ("work" in question or "employed" in question))
        ):
            return AnswerResolution(answer="No", source="policy:relative_employee")

        if "government official" in question or "government employee" in question or "employed by the government" in question:
            return AnswerResolution(answer="No", source="policy:employment.no_government_official")

        if "recused yourself" in question or "notified your ethics official" in question:
            return AnswerResolution(answer="No", source="policy:employment.government_ethics_recusal")

        if "second job" in question or "outside business" in question or "other employment that you will continue" in question:
            return AnswerResolution(answer="No", source="policy:employment.no_outside_business")

        if "accounting firm" in question or "ernst & young" in question or "ernst and young" in question:
            return AnswerResolution(answer="No", source="policy:employment.no_accounting_firm")


        if question.rstrip("*").strip() == "company" or normalized_field_name == "companyname":
            company = self._structured.get("employment.current_company", "").strip()
            if company:
                return AnswerResolution(answer=company, source="structured:employment.current_company")

        if "startdate-datesection" in normalized_field_name:
            experience_start = _employment_start_date(
                current_start_date=self._structured.get("employment.current_start_date", ""),
                years_experience=self._structured.get("employment.years_experience", ""),
            )
            if "month-input" in normalized_field_name:
                return AnswerResolution(
                    answer=str(datetime.strptime(experience_start["month"], "%B").month),
                    source="computed:employment.start_month",
                )
            if "year-input" in normalized_field_name:
                return AnswerResolution(answer=experience_start["year"], source="computed:employment.start_year")

        if "enddate-datesection" in normalized_field_name:
            experience_end = _employment_end_date()
            if "month-input" in normalized_field_name:
                return AnswerResolution(
                    answer=str(datetime.strptime(experience_end["month"], "%B").month),
                    source="computed:employment.end_month",
                )
            if "year-input" in normalized_field_name:
                return AnswerResolution(answer=experience_end["year"], source="computed:employment.end_year")

        if "country phone code" in question or "countryphonecode" in normalized_field_name:
            country_code = _phone_country_code(self._structured.get("identity.phone", ""))
            if country_code:
                return AnswerResolution(answer=country_code, source="computed:identity.phone_country_code")

        if (
            (question in {"phone number*", "phone number", "phone", "primary phone", "cell phone", "mobile phone"}
             or ("phone" in question and not any(k in question for k in ("consent", "sms", "text", "opt in", "agree", "code", "type", "device", "phonetic", "pronounce"))))
            or normalized_field_name in {"phonenumber", "cellphone", "primaryphone", "phone"}
        ):
            local_phone = _phone_local_number(self._structured.get("identity.phone", ""))
            if local_phone:
                return AnswerResolution(answer=local_phone, source="computed:identity.phone_local_number")

        if "are you over 18" in question:
            return AnswerResolution(answer="Yes", source="computed:identity.over_18")

        if "eligible to work in the country" in question or "authorized to work in the country" in question:
            return AnswerResolution(answer="Yes", source="policy:work_authorization.authorized")

        if ("gender" in question and "transgender" not in question) or normalized_field_name in {"gender", "sex"}:
            gender = str(self.answers.field_defaults.get("gender", "Male")).strip()
            if gender:
                return AnswerResolution(answer=gender, source="policy:self_identify.gender")

        if (
            "hispanic or latino" in question
            or "hispanic/latino" in question
            or "hispanic or latinx" in question
            or normalized_field_name in {"hispanic_ethnicity", "hispanicethnicity"}
        ):
            race_ethnicity = str(self.answers.field_defaults.get("race_ethnicity", "")).strip().lower()
            if "hispanic" in race_ethnicity or "latino" in race_ethnicity:
                return AnswerResolution(answer="Yes", source="computed:self_identify.hispanic_or_latino")
            if race_ethnicity:
                return AnswerResolution(answer="No", source="computed:self_identify.hispanic_or_latino")


        if "ethnicity" in question or "ethnicities" in question or "race" in question.split() or "race (" in question or normalized_field_name in {"ethnicity", "race", "raceethnicity"}:
            race_ethnicity = str(self.answers.field_defaults.get("race_ethnicity", "")).strip()
            if race_ethnicity:
                return AnswerResolution(answer=race_ethnicity, source="computed:self_identify.ethnicity")

        if "transgender" in question:
            return AnswerResolution(answer="No", source="policy:self_identify.transgender")

        if "veteran status" in question or "veteran's status" in question or "categories of protected veterans" in question or "veteran" in normalized_field_name or "veteran" in question:
            veteran_status = str(self.answers.field_defaults.get("veteran_status", "")).strip().lower()
            if veteran_status in {"false", "no", "0"}:
                return AnswerResolution(
                    answer="I am not a protected veteran.",
                    source="computed:self_identify.veteran_status",
                )




        if "disability" in question or "disabilitystatus" in normalized_field_name:
            disability_status = str(self.answers.field_defaults.get("disability_status", "")).strip().lower()
            if disability_status in {"false", "no", "0"}:
                return AnswerResolution(
                    answer="No",
                    source="computed:self_identify.disability_status",
                )
            if disability_status in {"true", "yes", "1"}:
                return AnswerResolution(
                    answer="Yes",
                    source="computed:self_identify.disability_status",
                )


        if (
            "certify that i have read" in question
            or "employment understanding" in question
            or "agreebutton" in normalized_field_name
            or "i confirm i have read" in question
            or "i confirm i have read" in normalized_field_name
            or "i hereby certify" in question
            or "i certify that" in question
            or "personally completed this application" in question
            or "true and correct to the best of my knowledge" in question
            or "true, complete, and accurate" in question
            or "arbitration" in question
        ):
            return AnswerResolution(answer="true", source="policy:agreement.consent")

        if "middle name" in question or normalized_field_name == "middlename":
            if "*" in question:
                return AnswerResolution(answer="N/A", source="policy:identity.middle_name_required_na")
            return AnswerResolution(answer="", source="policy:identity.middle_name_empty")

        if any(token in question for token in ("overall", "speaking proficiency", "reading proficiency", "writing proficiency", "language proficiency", "speak*", "read*", "write*")):
            return AnswerResolution(answer="Fluent", source="policy:language.proficiency_fluent")

        if "hourly or salary" in question or "salary or hourly" in question:
            return AnswerResolution(answer="Hourly", source="policy:job.hourly_or_salary")

        if "preferred name" in question or normalized_field_name == "preferredname":
            first_name = _first_name(self._structured.get("identity.full_name", "")) or self._structured.get("identity.first_name", "")
            return AnswerResolution(answer=first_name, source="computed:identity.first_name")

        if "shift preference" in question or normalized_field_name == "shiftpreference":
            return AnswerResolution(answer="No Preference", source="policy:job.no_shift_preference")

        if "preferred contact method" in question:
            return AnswerResolution(answer="Email", source="policy:contact.preferred_email")


        if (
            ("previously" in question and ("employ" in question or "worked" in question) and "government" not in question)
            or (("ever worked" in question or "ever been employed" in question) and "government" not in question)
            or (("worked for" in question or "employed by" in question) and ("in the past" in question or "subsidiary" in question) and "government" not in question)
            or normalized_field_name == "candidateispreviousworker"
            or "previous worker" in question
            or ("issued a" in question and ("employee id" in question or "email" in question))
        ):
            return AnswerResolution(answer="No", source="computed:employment.previously_employed_by_company")

        if "ever interviewed with medpace" in question:
            return AnswerResolution(answer="No", source="computed:employment.previously_interviewed_with_company")

        if "relatives employed by medpace" in question:
            return AnswerResolution(answer="No", source="computed:employment.relatives_employed_by_company")

        if "require medpace inc. to commence" in question or ("sponsor" in question and "immigration" in question):
            sponsorship = self._structured.get("work_authorization.requires_future_sponsorship", "").strip().lower()
            if sponsorship in {"true", "yes", "1"}:
                return AnswerResolution(answer="Yes", source="computed:work_authorization.requires_future_sponsorship")
            if self._structured.get("work_authorization.opt", "").strip().lower() in {"true", "yes", "1"}:
                return AnswerResolution(answer="No, I hold a current US Work Visa", source="computed:work_authorization.current_visa")
            if self._structured.get("work_authorization.cpt", "").strip().lower() in {"true", "yes", "1"}:
                return AnswerResolution(answer="No, I hold a current US Work Visa", source="computed:work_authorization.current_visa")
            return AnswerResolution(answer="No", source="computed:work_authorization.requires_future_sponsorship")

        if "current type of us work visa" in question:
            if self._structured.get("work_authorization.opt", "").strip().lower() in {"true", "yes", "1"}:
                return AnswerResolution(answer="F-1 OPT", source="computed:work_authorization.opt")
            if self._structured.get("work_authorization.cpt", "").strip().lower() in {"true", "yes", "1"}:
                return AnswerResolution(answer="F-1 CPT", source="computed:work_authorization.cpt")
            return AnswerResolution(answer="N/A", source="computed:work_authorization.none")

        if "expiration date of your current us work visa" in question:
            visa_expiration = _visa_expiration_date(self._structured.get("education.graduation_date", ""))
            if visa_expiration:
                return AnswerResolution(answer=visa_expiration, source="computed:work_authorization.visa_expiration")
            return AnswerResolution(answer="N/A", source="computed:work_authorization.visa_expiration")

        if "undergraduate gpa" in question or ("gpa" in question and "4.0 scale" in question):
            gpa = self._structured.get("education.gpa", "").strip()
            if gpa:
                return AnswerResolution(answer=gpa, source="computed:education.gpa")

        if (
            not any(tok in question for tok in ("how many", "how much", "number of"))
            and ("do you have" in question or "have you" in question)
            and ("years of experience" in question or "years of relevant" in question)
        ):
            exp_years = 0.0
            raw_exp = str(self._structured.get("employment.years_experience", "0") or "0")
            try:
                exp_years = float(raw_exp)
            except Exception:
                exp_years = 0.0
            return AnswerResolution(
                answer="Yes" if exp_years > 0 else "No",
                source="computed:employment.has_years_experience",
            )

        if "professional experience employer" in question or question == "employer":
            company = self._structured.get("employment.current_company", "").strip()
            if company:
                return AnswerResolution(answer=company, source="computed:employment.current_company")

        if "professional experience title" in question or question == "title":
            title = self._structured.get("employment.current_title", "").strip()
            if title:
                return AnswerResolution(answer=title, source="computed:employment.current_title")

        if "professional experience country" in question:
            country = _canonical_country(self._structured.get("identity.country", "").strip())
            if country:
                return AnswerResolution(answer=country, source="computed:identity.country")

        if "professional experience state/province" in question:
            region = _canonical_region(self._structured.get("identity.region", "").strip())
            if region:
                return AnswerResolution(answer=region, source="computed:identity.region")

        if "reason for leaving" in question:
            return AnswerResolution(answer="Current role", source="computed:employment.reason_for_leaving")

        if "may we contact" in question:
            return AnswerResolution(answer="No", source="computed:employment.may_contact")

        if "professional experience start date" in question:
            experience_start = _employment_start_date(
                current_start_date=self._structured.get("employment.current_start_date", ""),
                years_experience=self._structured.get("employment.years_experience", ""),
            )
            if (field_type == "select-year" or normalized_field_name.endswith("_year")) and experience_start["year"]:
                return AnswerResolution(answer=experience_start["year"], source="computed:employment.start_year")
            if (field_type == "select-month" or normalized_field_name.endswith("_month")) and experience_start["month"]:
                return AnswerResolution(answer=experience_start["month"], source="computed:employment.start_month")
            if (field_type == "select-day" or normalized_field_name.endswith(("_day", "_date"))) and experience_start["day"]:
                return AnswerResolution(answer=experience_start["day"], source="computed:employment.start_day")

        if "professional experience end date" in question:
            experience_end = _employment_end_date()
            if field_type == "select-year" or normalized_field_name.endswith("_year"):
                return AnswerResolution(answer=experience_end["year"], source="computed:employment.end_year")
            if field_type == "select-month" or normalized_field_name.endswith("_month"):
                return AnswerResolution(answer=experience_end["month"], source="computed:employment.end_month")
            if field_type == "select-day" or normalized_field_name.endswith(("_day", "_date")):
                return AnswerResolution(answer=experience_end["day"], source="computed:employment.end_day")

        if any(term in question for term in ("sanction", "disciplined", "disciplinary", "excluded", "revoked", "license or certification revoked")):
            return AnswerResolution(answer="No", source="computed:disciplinary_history")

        if ("discipline" in question or "discipline" in field_name) and not any(term in question for term in ("sanction", "disciplined", "disciplinary", "excluded", "revoked")):
            major = self._structured.get("education.major", "").strip()
            if major:
                return AnswerResolution(answer=major, source="computed:education.major")

        if "start date month" in question or field_name.startswith("start-month"):
            start_date = self._structured.get("education.start_date", "").strip()
            if start_date:
                match = re.search(r"-(\d{1,2})$", start_date)
                if match:
                    month_num = int(match.group(1))
                    if 1 <= month_num <= 12:
                        return AnswerResolution(
                            answer=datetime(2000, month_num, 1).strftime("%B"),
                            source="structured:education.start_date",
                        )
            return AnswerResolution(answer="August", source="computed:education.start_month")

        if forced_intent == "education_end_month" or "end date month" in question or field_name.startswith("end-month"):

            month = _graduation_month_name(self._structured.get("education.graduation_date", ""))
            if month:
                return AnswerResolution(answer=month, source="computed:education.end_month")

        if (
            "start date year" in question
            or field_name.startswith("start-year")
            or "firstyearattended" in normalized_field_name
            or "from (actual or expected)" in question
        ):
            start_date = self._structured.get("education.start_date", "").strip()
            if start_date:
                match = re.match(r"^(\d{4})", start_date)
                if match:
                    return AnswerResolution(answer=match.group(1), source="structured:education.start_date")
            year = _education_start_year(
                graduation_date=self._structured.get("education.graduation_date", ""),
                degree=self._structured.get("education.degree", ""),
            )
            if year:
                return AnswerResolution(answer=year, source="computed:education.start_year")

        if (
            forced_intent == "education_end_year"
            or "end date year" in question
            or field_name.startswith("end-year")
            or "lastyearattended" in normalized_field_name
            or "to (actual or expected)" in question
            or "what year will you graduate" in question
            or "what year did you graduate" in question
            or "year did you graduate" in question
            or "year you graduated" in question
        ):
            year = _graduation_year(self._structured.get("education.graduation_date", ""))
            if year:
                return AnswerResolution(answer=year, source="computed:education.end_year")


        if "when do you graduate" in question or "graduation timeframe" in question:
            return AnswerResolution(answer="Sept - Dec 2027", source="computed:education.graduation_timeframe")

        if "expected graduation date" in question or "expected graduation" in question:
            grad_date = self._structured.get("education.graduation_date", "").strip()
            match = re.match(r"^(\d{4})-(\d{1,2})$", grad_date)
            if match:
                month_name = datetime(2000, int(match.group(2)), 1).strftime("%B")
                return AnswerResolution(answer=f"{month_name} {match.group(1)}", source="computed:education.graduation_date")
            return AnswerResolution(answer="May 2027", source="computed:education.graduation_date")

        if "what is your gpa" in question or question.rstrip("* ").strip() == "gpa":
            return AnswerResolution(answer="3.7 - 4.0", source="computed:education.gpa_range")

        if "winter or summer internship" in question or "prefer a winter or summer" in question or "internship term" in question:
            return AnswerResolution(answer="Summer 2027", source="policy:preferences.internship_term")

        if "provide more detail" in question and ("sponsorship" in question or "answered yes" in question):
            return AnswerResolution(answer="N/A - Authorized to work in the US with no visa sponsorship required.", source="computed:work_authorization.sponsorship_detail")


        if forced_intent == "identity_linkedin_url" or "linkedin profile" in question:

            value = self._structured.get("identity.linkedin_url", "").strip()
            if value:
                return AnswerResolution(answer=value, source="computed:identity.linkedin_url")

        if forced_intent == "identity_additional_link" or "additional link" in question:
            for key in ("identity.github_url", "identity.portfolio_url"):
                value = self._structured.get(key, "").strip()
                if value:
                    return AnswerResolution(answer=value, source=f"computed:{key}")

        return None


def _question_contains_pattern(question: str, pattern: str) -> bool:
    """Match field terms as words so `city` does not match `ethnicity`."""
    return re.search(rf"(?<!\w){re.escape(pattern)}(?!\w)", question) is not None


def _graduation_year(graduation_date: str) -> str:
    match = re.match(r"^\s*(\d{4})", graduation_date or "")
    return match.group(1) if match else ""


def _first_name(full_name: str) -> str:
    parts = [part for part in (full_name or "").strip().split() if part]
    return parts[0] if parts else ""


def _last_name(full_name: str) -> str:
    parts = [part for part in (full_name or "").strip().split() if part]
    return parts[-1] if len(parts) >= 2 else ""


def _phone_country_code(phone: str) -> str:
    raw = (phone or "").strip()
    if not raw:
        return ""
    match = re.match(r"^\+?(\d{1,3})", raw)
    if not match:
        return ""
    return f"+{match.group(1)}"


def _phone_local_number(phone: str) -> str:
    raw = (phone or "").strip()
    if not raw:
        return ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if raw.startswith("+"):
        country_code = _phone_country_code(raw).lstrip("+")
        if country_code and digits.startswith(country_code):
            digits = digits[len(country_code):]
    return digits


def _education_start_year(*, graduation_date: str, degree: str) -> str:
    end_year = _graduation_year(graduation_date)
    if not end_year:
        return ""
    duration_years = 4
    lowered_degree = (degree or "").lower()
    if any(token in lowered_degree for token in ("m.s", "ms", "master", "mba", "m.eng", "meng")):
        duration_years = 2
    elif any(token in lowered_degree for token in ("ph.d", "phd", "doctor")):
        duration_years = 5
    elif any(token in lowered_degree for token in ("associate", "a.s", "a.a")):
        duration_years = 2
    elif any(token in lowered_degree for token in ("certificate", "bootcamp")):
        duration_years = 1
    return str(int(end_year) - duration_years)


def _visa_expiration_date(graduation_date: str) -> str:
    value = (graduation_date or "").strip()
    if not value:
        return ""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        year, month, day = value.split("-")
        return f"{day}/{month}/{year}"
    if re.match(r"^\d{4}/\d{2}/\d{2}$", value):
        year, month, day = value.split("/")
        return f"{day}/{month}/{year}"
    if re.match(r"^\d{4}-\d{2}$", value):
        year, month = value.split("-")
        return f"01/{month}/{year}"
    if re.match(r"^\d{4}/\d{2}$", value):
        year, month = value.split("/")
        return f"01/{month}/{year}"
    return ""


def _graduation_month_name(graduation_date: str) -> str:
    value = (graduation_date or "").strip()
    match = re.match(r"^\d{4}[-/](\d{2})(?:[-/]\d{2})?$", value)
    if not match:
        return ""
    month_number = int(match.group(1))
    if month_number < 1 or month_number > 12:
        return ""
    return datetime(2000, month_number, 1).strftime("%B")


def _employment_start_date(*, current_start_date: str, years_experience: str) -> dict[str, str]:
    match = re.fullmatch(r"(\d{4})-(\d{1,2})", current_start_date.strip())
    if match:
        year, month = match.groups()
        month_number = int(month)
        if 1 <= month_number <= 12:
            return {
                "year": year,
                "month": datetime(2000, month_number, 1).strftime("%B"),
                "day": "1",
            }
    now = datetime.now()
    try:
        years = max(int(float(years_experience)), 0)
    except ValueError:
        years = 0
    start_year = now.year - years if years > 0 else now.year
    return {
        "year": str(start_year),
        "month": "January",
        "day": "1",
    }


def _employment_end_date() -> dict[str, str]:
    now = datetime.now()
    return {
        "year": str(now.year),
        "month": now.strftime("%B"),
        "day": str(now.day),
    }


def _canonical_degree(degree: str) -> str:
    lowered = (degree or "").strip().lower()
    if not lowered:
        return ""
    if any(token in lowered for token in ("m.s", "ms", "master", "mba", "m.eng", "meng")):
        return "Master's Degree"
    if any(token in lowered for token in ("b.s", "bs", "b.a", "ba", "bachelor")):
        return "Bachelor's Degree"
    if any(token in lowered for token in ("ph.d", "phd", "doctor of philosophy")):
        return "Doctor of Philosophy (Ph.D.)"
    if any(token in lowered for token in ("associate", "a.s", "a.a")):
        return "Associate's Degree"
    return degree.strip()


def _canonical_country(country: str) -> str:
    lowered = (country or "").strip().lower()
    if lowered in {"usa", "us", "u.s.", "u.s.a.", "united states of america"}:
        return "United States"
    return country.strip()


def _canonical_region(region: str) -> str:
    lowered = (region or "").strip().lower()
    if lowered == "ca":
        return "California"
    if lowered == "ny":
        return "New York"
    return region.strip()


def _is_us_work_authorization_question(question: str) -> bool:
    if any(token in question for token in ("sponsor", "sponsorship", "visa", "immigration")):
        return False
    mentions_us = any(token in question for token in ("united states", "u.s.", "us "))
    asks_authorization = any(token in question for token in ("authorized to work", "authorised to work", "eligible to work", "lawfully work", "legally work"))
    return mentions_us and asks_authorization


def _is_us_sponsorship_question(question: str) -> bool:
    if "medpace" in question:
        return False
    mentions_sponsorship = any(token in question for token in ("sponsor", "sponsorship", "visa", "immigration"))
    asks_future_need = any(
        token in question
        for token in (
            "require",
            "need",
            "now or in the future",
            "current or future",
        )
    )
    return mentions_sponsorship and asks_future_need



def _is_prior_employment_question(question: str) -> bool:
    return bool(
        re.search(
            r"\b(?:have you|ever|previously)\s+(?:been\s+)?(?:worked|employed)\s+(?:at|for|by)\b",
            question,
        )
    )


def _is_close_relationship_question(question: str) -> bool:
    relationship_terms = (
        "relative",
        "relatives",
        "family member",
        "family members",
        "relationship",
        "familial",
        "romantic",
        "close personal relationship",
    )
    return any(term in question for term in relationship_terms) and any(
        term in question for term in ("employee", "applicant", "employed", "working", "works")
    )


def _split_answer_values(value: object) -> tuple[str, ...]:
    return tuple(
        item.strip().lower()
        for item in str(value or "").split("||")
        if item.strip()
    )


def _rule_matches(match_type: str, pattern: str, question: str) -> bool:
    lowered = pattern.lower()
    if match_type == "exact":
        return question == lowered or question.rstrip("*").strip() == lowered.rstrip("*").strip()
    if match_type == "contains":
        return lowered in question
    return re.search(pattern, question, re.IGNORECASE) is not None
