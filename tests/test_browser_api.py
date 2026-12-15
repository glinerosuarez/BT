from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from job_hunter.browser_api import load_browser_api, normalize_browser_backend, wait_for_manual_login


class BrowserApiTests(unittest.TestCase):
    def test_normalize_backend_accepts_supported_values(self) -> None:
        self.assertEqual(normalize_browser_backend("playwright"), "playwright")
        self.assertEqual(normalize_browser_backend("Patchright"), "patchright")
        with self.assertRaises(ValueError):
            normalize_browser_backend("chromium")

    def test_both_backends_are_importable(self) -> None:
        self.assertEqual(load_browser_api("playwright").name, "playwright")
        self.assertEqual(load_browser_api("patchright").name, "patchright")

    @patch("builtins.input", return_value="")
    def test_wait_for_manual_login_returns_on_enter(self, mock_input: MagicMock) -> None:
        context = MagicMock()
        wait_for_manual_login(context, "LinkedIn")
        mock_input.assert_called_once()
        context.pages[0].wait_for_timeout.assert_not_called()

    @patch("builtins.input", side_effect=EOFError)
    def test_wait_for_manual_login_falls_back_to_browser_close_on_eof(self, mock_input: MagicMock) -> None:
        page = MagicMock()
        context = MagicMock()
        context.pages = [page]

        def close_page(_ms: int) -> None:
            context.pages = []

        page.wait_for_timeout.side_effect = close_page
        wait_for_manual_login(context, "LinkedIn")
        mock_input.assert_called_once()
        page.wait_for_timeout.assert_called_once_with(1000)


if __name__ == "__main__":
    unittest.main()
