from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from job_hunter.storage import JobStore

_EXCLUDED_FALLBACK_HOSTS = (
    "workatastartup.com",
    "ycombinator.com",
)

_FOREIGN_COUNTRY_OR_CITY_RE = re.compile(
    r"\b("
    r"india|canada|united kingdom|uk|england|scotland|wales|germany|france|spain|italy|"
    r"netherlands|poland|ireland|israel|singapore|australia|japan|brazil|mexico|china|"
    r"korea|taiwan|switzerland|sweden|portugal|romania|philippines|colombia|argentina|"
    r"costa rica|bengaluru|bangalore|hyderabad|pune|mumbai|noida|gurgaon|gurugram|"
    r"chennai|delhi|toronto|vancouver|montreal|ottawa|london|manchester|dublin|berlin|"
    r"munich|tel aviv|emea|apac|latam|europe"
    r")\b",
    re.IGNORECASE,
)

_FOREIGN_ISO_SUFFIX_RE = re.compile(
    r",\s*(UK|GB|DE|FR|NL|PL|IE|IL|SG|AU|JP|BR|MX|CN|KR|TW|CH|SE|PT|ES|IT|RO|PH|AT|BE|DK|FI|NO|NZ|CZ|HU|ZA|AE)\s*$"
)

_INDIAN_STATE_IN_RE = re.compile(
    r",\s*(UP|KA|MH|TS|DL|HR|RJ|GJ|WB|PB|KL),\s*IN\s*$"
)

_STATUS_TO_DB_MAPPING: dict[str, tuple[str, str | None, str]] = {
    "submitted": ("submitted", None, "Application submitted via /browser fallback."),
    "redirected_supported_ats": (
        "blocked",
        "redirected_supported_ats",
        "Redirected to a supported ATS portal for deterministic adapter execution.",
    ),
    "blocked_captcha": ("blocked", "captcha", "Application blocked by CAPTCHA or anti-bot verification."),
    "login_wall": ("blocked", "login_wall", "Application blocked behind portal login wall."),
    "job_closed": ("blocked", "job_closed", "Job posting is closed or no longer accepting applications."),
    "ineligible": ("blocked", "ineligible", "Candidate does not meet mandatory portal eligibility requirements."),
    "blocked_other": ("blocked", "unsupported_portal", "Application remained blocked on unsupported portal."),
}


def _decode_json_object(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _is_excluded_fallback_url(url: str) -> bool:
    host = urlparse(url.strip()).netloc.lower()
    if not host:
        return False
    return any(host == blocked or host.endswith(f".{blocked}") for blocked in _EXCLUDED_FALLBACK_HOSTS)


def _is_foreign_location(location: str) -> bool:
    text = (location or "").strip()
    if not text:
        return False
    if _FOREIGN_COUNTRY_OR_CITY_RE.search(text):
        return True
    if _FOREIGN_ISO_SUFFIX_RE.search(text):
        return True
    if _INDIAN_STATE_IN_RE.search(text):
        return True
    return False


def _role_key(company: object, title: object) -> tuple[str, str]:
    return (str(company or "").strip().lower(), str(title or "").strip().lower())


def _resolve_tailoring_files(store: JobStore, *, job_id: int, profile_name: str, artifact_id: int | None) -> tuple[str, str, str]:
    row = None
    if artifact_id is not None:
        row = store.get_tailoring_artifact(int(artifact_id))
    if row is None and profile_name:
        row = store._conn.execute(
            """
            SELECT *
            FROM tailoring_artifacts
            WHERE job_id = ? AND profile_name = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (job_id, profile_name),
        ).fetchone()
    if row is None:
        row = store._conn.execute(
            """
            SELECT *
            FROM tailoring_artifacts
            WHERE job_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (job_id,),
        ).fetchone()
    if row is None:
        return "", "", ""
    output_dir = str(row["output_dir"] or "").strip()
    if not output_dir:
        return "", "", ""
    base = Path(output_dir)
    resume_path = base / "resume.pdf"
    cover_letter_path = base / "cover_letter.pdf"
    return (
        output_dir,
        str(resume_path) if resume_path.is_file() else "",
        str(cover_letter_path) if cover_letter_path.is_file() else "",
    )


def export_browser_fallback_queue(
    store: JobStore,
    *,
    run_id: int | None = None,
    job_ids: list[int] | None = None,
    limit: int | None = None,
) -> dict[str, object]:
    """Export eligible unsupported_portal blocked jobs for interactive /browser fallback submission."""
    submitted_role_rows = store._conn.execute(
        """
        SELECT DISTINCT j.company, j.title
        FROM application_runs ar
        JOIN jobs j ON j.id = ar.job_id
        WHERE ar.status = 'submitted'
        """
    ).fetchall()
    submitted_roles = {_role_key(r["company"], r["title"]) for r in submitted_role_rows}

    submitted_job_ids = {
        int(r["job_id"])
        for r in store._conn.execute("SELECT DISTINCT job_id FROM application_runs WHERE status = 'submitted'").fetchall()
    }

    clauses: list[str] = []
    params: list[object] = []
    if run_id is not None:
        clauses.append("j.run_id = ?")
        params.append(run_id)
    if job_ids:
        placeholders = ",".join("?" for _ in job_ids)
        clauses.append(f"j.id IN ({placeholders})")
        params.extend(job_ids)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    job_rows = store._conn.execute(
        f"""
        SELECT j.id, j.company, j.title, j.location, j.source, j.url, j.run_id
        FROM jobs j
        {where_sql}
        ORDER BY j.id ASC
        """,
        tuple(params),
    ).fetchall()

    eligible: list[dict[str, object]] = []
    skipped: list[dict[str, object]] = []
    queued_roles: set[tuple[str, str]] = set()

    for job in job_rows:
        job_id = int(job["id"])
        company = str(job["company"] or "").strip()
        title = str(job["title"] or "").strip()
        location = str(job["location"] or "").strip()
        role = _role_key(company, title)

        def record_skip(reason: str) -> None:
            skipped.append({"job_id": job_id, "company": company, "title": title, "reason": reason})

        if job_id in submitted_job_ids:
            record_skip("already_submitted")
            continue

        latest_run = store._conn.execute(
            """
            SELECT *
            FROM application_runs
            WHERE job_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (job_id,),
        ).fetchone()
        if latest_run is None or str(latest_run["status"] or "") != "blocked" or str(latest_run["blocked_reason"] or "") != "unsupported_portal":
            record_skip("not_unsupported_portal")
            continue

        if role in submitted_roles:
            record_skip("duplicate_submitted_role")
            continue
        if role in queued_roles:
            record_skip("duplicate_in_queue")
            continue

        job_url = str(job["url"] or "").strip()
        target_url = str(latest_run["target_url"] or job_url).strip()
        current_url = str(latest_run["current_url"] or target_url).strip()
        effective_url = current_url if current_url.startswith("http") else (target_url if target_url.startswith("http") else job_url)

        if any(_is_excluded_fallback_url(candidate) for candidate in (effective_url, target_url, job_url) if candidate):
            record_skip("excluded_domain")
            continue

        if _is_foreign_location(location):
            record_skip("foreign_location")
            continue

        profile_name = str(latest_run["profile_name"] or "").strip()
        artifact_id = int(latest_run["tailoring_artifact_id"]) if latest_run["tailoring_artifact_id"] is not None else None
        tailoring_dir, resume_pdf_path, cover_letter_pdf_path = _resolve_tailoring_files(
            store,
            job_id=job_id,
            profile_name=profile_name,
            artifact_id=artifact_id,
        )
        if not resume_pdf_path:
            record_skip("missing_resume_pdf")
            continue

        queued_roles.add(role)
        eligible.append(
            {
                "job_id": job_id,
                "run_id": int(job["run_id"]) if job["run_id"] is not None else None,
                "application_run_id": int(latest_run["id"]),
                "company": company,
                "title": title,
                "location": location,
                "source": str(job["source"] or "").strip(),
                "profile_name": profile_name,
                "job_url": job_url,
                "target_url": effective_url,
                "current_url": current_url,
                "resume_pdf_path": resume_pdf_path,
                "cover_letter_pdf_path": cover_letter_pdf_path,
                "tailoring_output_dir": tailoring_dir,
                "output_dir": str(latest_run["output_dir"] or "").strip(),
            }
        )
        if limit is not None and limit > 0 and len(eligible) >= limit:
            break

    return {
        "run_id": run_id,
        "eligible_count": len(eligible),
        "skipped_count": len(skipped),
        "eligible": eligible,
        "skipped": skipped,
    }


def reconcile_browser_fallback_result(
    store: JobStore,
    *,
    job_id: int,
    status: str,
    final_url: str = "",
    adapter_name: str = "browser_fallback",
    confirmation_message: str = "",
    details: str = "",
    subagent_id: str = "",
    gmail_id: str = "",
) -> dict[str, object]:
    """Reconcile a /browser fallback attempt into job_hunter.db and run artifacts."""
    normalized_status = status.strip().lower()
    if normalized_status not in _STATUS_TO_DB_MAPPING:
        supported = ", ".join(sorted(_STATUS_TO_DB_MAPPING))
        raise ValueError(f"Unsupported browser fallback status '{status}'. Expected one of: {supported}")

    job_row = store._conn.execute("SELECT id, url, source_metadata FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if job_row is None:
        raise RuntimeError(f"Job {job_id} does not exist.")

    latest_run = store._conn.execute(
        """
        SELECT *
        FROM application_runs
        WHERE job_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (job_id,),
    ).fetchone()
    if latest_run is None:
        raise RuntimeError(f"No application_runs record exists for job_id={job_id}.")

    run_id = int(latest_run["id"])
    db_status, db_blocked_reason, default_message = _STATUS_TO_DB_MAPPING[normalized_status]
    resolved_url = final_url.strip() or str(latest_run["current_url"] or latest_run["target_url"] or job_row["url"] or "").strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    effective_adapter = adapter_name.strip() or str(latest_run["adapter_name"] or "browser_fallback")
    detail_message = details.strip() or confirmation_message.strip() or default_message

    if db_status == "submitted":
        confirmation_payload: dict[str, object] = {
            "submitted": True,
            "via": "browser_fallback",
            "adapter_name": effective_adapter,
            "confirmation_message": confirmation_message.strip() or detail_message,
            "final_url": resolved_url,
            "details": detail_message,
            "subagent_id": subagent_id.strip(),
            "gmail_id": gmail_id.strip(),
            "reconciled_at": now_iso,
        }
        store.update_application_run(
            run_id,
            current_url=resolved_url,
            status="submitted",
            confirmation_payload=confirmation_payload,
            submitted_at=now_iso,
        )
        store._conn.execute(
            """
            UPDATE application_runs
            SET adapter_name = ?, blocked_reason = NULL, blocked_payload = NULL
            WHERE id = ?
            """,
            (effective_adapter, run_id),
        )
        store._conn.commit()
    else:
        blocker_payload: dict[str, object] = {
            "reason": db_blocked_reason,
            "via": "browser_fallback",
            "fallback_status": normalized_status,
            "message": detail_message,
            "final_url": resolved_url,
            "subagent_id": subagent_id.strip(),
            "reconciled_at": now_iso,
        }
        store.update_application_run(
            run_id,
            target_url=resolved_url if normalized_status == "redirected_supported_ats" else None,
            current_url=resolved_url,
            status="blocked",
            blocked_reason=db_blocked_reason,
            blocked_payload=blocker_payload,
        )
        if normalized_status == "redirected_supported_ats" and final_url.strip():
            metadata = _decode_json_object(job_row["source_metadata"])
            metadata["external_apply_url"] = final_url.strip()
            metadata["discovered_apply_url"] = final_url.strip()
            store._conn.execute(
                "UPDATE jobs SET source_metadata = ? WHERE id = ?",
                (json.dumps(metadata, sort_keys=True), job_id),
            )
            store._conn.commit()

    output_dir_raw = str(latest_run["output_dir"] or "").strip()
    if output_dir_raw:
        output_dir = Path(output_dir_raw)
        if output_dir.is_dir():
            if db_status == "submitted":
                confirmation_file = output_dir / "confirmation.json"
                confirmation_file.write_text(
                    json.dumps(
                        {
                            "job_id": job_id,
                            "application_run_id": run_id,
                            "status": "submitted",
                            "adapter_name": effective_adapter,
                            "final_url": resolved_url,
                            "confirmation_message": confirmation_message.strip() or detail_message,
                            "subagent_id": subagent_id.strip(),
                            "gmail_id": gmail_id.strip(),
                            "reconciled_at": now_iso,
                        },
                        indent=2,
                        sort_keys=True,
                    ),
                    encoding="utf-8",
                )
                blocker_file = output_dir / "blocker.json"
                if blocker_file.exists():
                    blocker_file.unlink()
            else:
                blocker_file = output_dir / "blocker.json"
                blocker_file.write_text(
                    json.dumps(
                        {
                            "job_id": job_id,
                            "application_run_id": run_id,
                            "status": "blocked",
                            "reason": db_blocked_reason,
                            "fallback_status": normalized_status,
                            "final_url": resolved_url,
                            "message": detail_message,
                            "subagent_id": subagent_id.strip(),
                            "reconciled_at": now_iso,
                        },
                        indent=2,
                        sort_keys=True,
                    ),
                    encoding="utf-8",
                )

    return {
        "job_id": job_id,
        "application_run_id": run_id,
        "status": db_status,
        "blocked_reason": db_blocked_reason,
        "adapter_name": effective_adapter if db_status == "submitted" else str(latest_run["adapter_name"] or ""),
        "final_url": resolved_url,
    }
