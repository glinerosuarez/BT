from __future__ import annotations

from job_hunter.apply.adapters.oracle_hcm import OracleHCMAdapter


class _FakeWrapperPage:
    def __init__(self, url: str, target_href: str) -> None:
        self.url = url
        self._target_href = target_href
        self.navigated: list[str] = []

    def evaluate(self, script: str):
        return self._target_href

    def goto(self, url: str, wait_until: str = "domcontentloaded") -> None:
        self.navigated.append(url)
        self.url = url


def test_oracle_hcm_target_matches_regionless_and_regional_hosts() -> None:
    adapter = OracleHCMAdapter()
    assert adapter.is_oracle_hcm_target(
        "https://epej.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/ChurchEmployment/job/379723"
    )
    assert adapter.is_oracle_hcm_target(
        "https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1001/job/210790093"
    )
    assert not adapter.is_oracle_hcm_target("https://jobs.mayoclinic.org/job/rochester/data-engineer/33647/104901901024")


def test_oracle_hcm_follows_embedded_link_from_wrapper_page() -> None:
    adapter = OracleHCMAdapter()
    apply_url = "https://fa-euwp-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/398035/apply/email"
    page = _FakeWrapperPage(
        url="https://jobs.mayoclinic.org/job/rochester/data-engineer-research-business-intelligence/33647/104901901024",
        target_href=apply_url,
    )
    assert adapter._try_follow_oracle_hcm_link(page) is True
    assert page.navigated == [apply_url]
    # Once on the real Oracle HCM host, it should not follow again
    assert adapter._try_follow_oracle_hcm_link(page) is False
