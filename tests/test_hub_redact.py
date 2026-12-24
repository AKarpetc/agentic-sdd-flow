"""The hub's redaction: which credentials leave a text and how long that takes."""
from __future__ import annotations

import time
import unittest

import _paths  # noqa: F401 - puts the plugins on the import path

from asf_hub import redact

VALUE = "Zq7hunterXw"
WORDS = "correcthorse"


class ScrubTest(unittest.TestCase):
    def test_credentials_leave_the_text(self):
        for text in (f'{{"password": "{WORDS}"}}', f'{{"api_key":"{WORDS}"}}', f'"clientSecret" : "{WORDS}"',
                     f'{{\\"password\\": \\"{WORDS}\\"}}', f"Authorization: token {VALUE}", f"PRIVATE-TOKEN: {WORDS}",
                     f"X-Api-Key: {WORDS}", f"mysql --password {WORDS} db", f"tool --api-key={WORDS}",
                     f"sqlcmd -S db.example.com -U sa -P {WORDS} -Q 'select 1'", f"mysql -u root -p{WORDS} db",
                     f"sshpass -p {WORDS} ssh host", f"curl -u bob:{WORDS} https://example.com",
                     f"hvs.CAES{WORDS}{VALUE}{WORDS}", f"GITLAB_TOKEN={WORDS}", f"https://bob:{WORDS}@example.com",
                     f"-----BEGIN RSA PRIVATE KEY-----\n{WORDS}\n{VALUE}==\n-----END RSA PRIVATE KEY-----"):
            with self.subTest(text=text):
                got = redact.scrub(text)
                self.assertIn("***", got)
                self.assertNotIn(WORDS, got)
                self.assertNotIn(VALUE, got)

    def test_other_text_stays_whole(self):
        for text in ("the token: cache is slow", '{"max_tokens": 4096, "path": "src/a.py"}', "mkdir -p build/out",
                     "cp -P a b", "docker run -u 1000:1000 image", "git push -u origin main",
                     "Authorization: required for every call"):
            with self.subTest(text=text):
                self.assertEqual(redact.scrub(text), text)

    def test_a_note_about_an_option_is_not_a_secret(self):
        for text in ("pass the --token option to the CLI", "read --password from the environment"):
            with self.subTest(text=text):
                self.assertFalse(redact.contains_secret(text))

    def test_long_unbroken_text_is_quick(self):
        for unit in ("a", "a_", "token", "token:", "password ", "eyJabcdefgh-", "sqlcmd ", "://a", '"secret" ', "--a",
                     "-----BEGIN PRIVATE KEY-----", " ", "curl -u "):
            with self.subTest(unit=unit):
                text = (unit * 20_000)[:20_000]
                started = time.perf_counter()
                redact.scrub(text)
                redact.mask(text)
                self.assertLess(time.perf_counter() - started, 0.5)


if __name__ == "__main__":
    unittest.main()
