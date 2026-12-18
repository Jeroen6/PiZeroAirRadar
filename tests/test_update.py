"""Update source: the link on the settings page.

    py -m unittest discover -s tests
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from airradar import i18n, update  # noqa: E402
from airradar.config import DEFAULTS  # noqa: E402
from airradar.web import pages  # noqa: E402
from airradar.web.widgets import Fields  # noqa: E402

REPO = "https://github.com/Jeroen6/PiZeroAirRadar"


class WebUrl(unittest.TestCase):
    def test_remotes(self):
        for remote in (REPO, REPO + ".git", REPO + "/", "git@github.com:Jeroen6/PiZeroAirRadar.git",
                       "ssh://git@github.com:22/Jeroen6/PiZeroAirRadar.git"):
            self.assertEqual(update.web_url(remote), REPO, remote)

    def test_login_is_left_out(self):
        self.assertEqual(update.web_url("https://me:secret@github.com/Jeroen6/PiZeroAirRadar.git"), REPO)

    def test_no_web_page(self):
        for remote in ("", "/home/pi/PiZeroAirRadar", "file:///home/pi/PiZeroAirRadar", "javascript:alert(1)"):
            self.assertIsNone(update.web_url(remote), remote)


class Section(unittest.TestCase):
    def tearDown(self):
        i18n.set_language("en")

    def section(self, lang):
        i18n.set_language(lang)
        return pages.section_software(Fields(dict(DEFAULTS), None, None))

    def test_link_in_both_languages(self):
        for lang, text in (("en", "Updates come from"), ("nl", "Updates komen van")):
            html = self.section(lang)
            self.assertIn(text, html)
            self.assertIn(f'href="{REPO}"', html)

    def test_follows_the_checkout(self):
        done = mock.Mock(returncode=0, stdout="git@github.com:someone/fork.git\n")
        with mock.patch.object(update, "available", return_value=True), \
                mock.patch.object(update.subprocess, "run", return_value=done):
            self.assertIn('href="https://github.com/someone/fork"', self.section("en"))

    def test_no_link_without_web_page(self):
        with mock.patch.object(update, "source_url", return_value=None):
            self.assertNotIn("Updates come from", self.section("en"))


if __name__ == "__main__":
    unittest.main()
