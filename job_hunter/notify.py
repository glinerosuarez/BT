from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

from job_hunter.models import JobRecord

LOG = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        timeout_seconds: int = 20,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.0,
    ) -> None:
        self.bot_token = bot_token
        self.chat_id = chat_id
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(0, max_retries)
        self.retry_backoff_seconds = max(0.0, retry_backoff_seconds)

    def send(self, job: JobRecord) -> bool:
        text = _format_alert(job)
        return self.send_text(text)

    def send_text(self, text: str) -> bool:
        endpoint = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        data = urllib.parse.urlencode(
            {
                "chat_id": self.chat_id,
                "text": text,
                "disable_web_page_preview": "true",
            }
        ).encode("utf-8")

        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(endpoint, data=data, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                ok = bool(payload.get("ok"))
                if not ok:
                    LOG.warning("telegram_send_failed %s", payload)
                    retry_after = payload.get("parameters", {}).get("retry_after")
                    if retry_after and attempt < self.max_retries:
                        time.sleep(float(retry_after))
                        continue
                return ok
            except urllib.error.HTTPError as exc:
                retry_after = None
                try:
                    payload = json.loads(exc.read().decode("utf-8"))
                    retry_after = payload.get("parameters", {}).get("retry_after")
                except Exception:
                    pass
                if attempt < self.max_retries and (exc.code == 429 or exc.code >= 500):
                    sleep_time = float(retry_after) if retry_after else (self.retry_backoff_seconds * (2 ** attempt))
                    LOG.warning(
                        "telegram_send_retry http_error=%d attempt=%d/%d sleep=%.1fs",
                        exc.code,
                        attempt + 1,
                        self.max_retries,
                        sleep_time,
                    )
                    time.sleep(sleep_time)
                    continue
                LOG.exception("telegram_send_error http_error=%d", exc.code)
                return False
            except Exception as exc:
                if attempt < self.max_retries:
                    sleep_time = self.retry_backoff_seconds * (2 ** attempt)
                    LOG.warning(
                        "telegram_send_retry error=%s attempt=%d/%d sleep=%.1fs",
                        exc,
                        attempt + 1,
                        self.max_retries,
                        sleep_time,
                    )
                    time.sleep(sleep_time)
                    continue
                LOG.exception("telegram_send_error")
                return False
        return False


def _format_alert(job: JobRecord) -> str:
    keywords = ", ".join(job.relevance_hits[:5]) if job.relevance_hits else "none"
    sponsor = ", ".join(job.sponsorship_signals[:3]) if job.sponsorship_signals else "none"
    work_auth = ", ".join(job.work_auth_signals[:3]) if job.work_auth_signals else "none"
    posted = job.posted_at or "unknown"
    compensation = job.compensation_type or "unknown"
    tag = "[Full-Time Alert]" if getattr(job, "job_type", "") == "full_time" else "[Internship Alert]"

    return (
        f"{tag} {job.title}\n"
        f"Company: {job.company}\n"
        f"Location: {job.location or 'unknown'}\n"
        f"Posted: {posted}\n"
        f"Compensation: {compensation}\n"
        f"Score: {job.relevance_score:.2f}\n"
        f"Eligibility: {job.eligibility_status} ({job.eligibility_confidence:.2f})\n"
        f"Sponsorship signals: {sponsor}\n"
        f"Work-authorization signals: {work_auth}\n"
        f"Keywords: {keywords}\n"
        f"Apply: {job.url}"
    )
