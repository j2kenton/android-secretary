"""Secrets are blanked on the phone before any message is stored for, or sent to, an assistant (redact.py)."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from automations import groups, secretary
from automations.redact import redact


class RedactTests(unittest.TestCase):
    def check(self, cases):
        for text, want in cases:
            with self.subTest(text=text):
                self.assertEqual(redact(text), want)

    def test_one_time_codes_and_pins(self):
        self.check([
            ("Your verification code is 482913. Don't share it.", "Your verification code is [code]. Don't share it."),
            ("482913 is your Bit code", "[code] is your Bit code"),
            ("G-482913 is your Google verification code.", "[code] is your Google verification code."),
            ("קוד האימות שלך הוא: 4829", "קוד האימות שלך הוא: [code]"),
            ("הקוד שלך: 55 21 98", "הקוד שלך: [code]"),
            ("Your PIN is 1590", "Your PIN is [code]"),
            ("the gate code is 1590#", "the gate code is [code]#"),
        ])

    def test_passwords_but_not_words_after_the_word_password(self):
        self.check([
            ("password: Hunter2", "password: [password]"),
            ("wifi password is cats1234.", "wifi password is [password]."),
            ("הסיסמה: Ab12cd34", "הסיסמה: [password]"),
            ("Your password is ready.", "Your password is ready."),
            ("Your password has been changed.", "Your password has been changed."),
            ("מוגן בסיסמה : תעודת הזהות של", "מוגן בסיסמה : תעודת הזהות של"),
            ("ניתן לקבל סיסמה זמנית", "ניתן לקבל סיסמה זמנית"),
        ])

    def test_keys_and_tokens_but_not_links(self):
        self.check([
            ("key sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789", "key [key]"),
            ("token ghp_abcdefghijklmnopqrstuvwxyz0123456789AB", "token [key]"),
            ("AKIAABCDEFGHIJKLMNOP", "[key]"),
            ("secret a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6e7f8", "secret [key]"),
            ("track at https://t.example.com/abc123def456ghi789jkl012mno345pqr678",
             "track at https://t.example.com/abc123def456ghi789jkl012mno345pqr678"),
        ])

    def test_secrets_inside_links(self):
        self.check([
            ("Sign in: https://app.example.com/login?token=abc123def456ghi789 (expires in 15 min)",
             "Sign in: https://app.example.com/login?token=[key] (expires in 15 min)"),
            ("https://example.com/auth/verify?email=a%40b.c&code=482913&next=/home",
             "https://example.com/auth/verify?email=a%40b.c&code=[key]&next=/home"),
            ("Join: https://us02web.zoom.us/j/81234567890?pwd=AbCdEf123456",
             "Join: https://us02web.zoom.us/j/81234567890?pwd=[password]"),   # a password, as before
            ("https://bucket.s3.amazonaws.com/f.pdf?X-Amz-Expires=600&X-Amz-Signature=0a1b2c3d4e5f",
             "https://bucket.s3.amazonaws.com/f.pdf?X-Amz-Expires=600&X-Amz-Signature=[key]"),
            ("https://example.com/cb#access_token=ya29.a0AfH6SMB&state=xyz",
             "https://example.com/cb#access_token=[key]&state=xyz"),
        ])
        for text in ("https://shop.example.com/item?id=123&ref=newsletter&utm_source=mail",
                     "https://wa.me/972501234567?text=hello",
                     "https://example.com/search?q=monkey+keyboard&page=2"):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)

    def test_cards_ibans_accounts_and_ids(self):
        self.check([
            ("Paid with 4111 1111 1111 1111 yesterday", "Paid with [card] yesterday"),
            ("Card 4580 1234 5678 9012 charged", "Card [card] charged"),
            ("CVV 123, exp 09/28", "CVV [code], exp 09/28"),
            ("the CVC: 4321", "the CVC: [code]"),
            ("IBAN IL62 0108 0000 0009 9999 999", "IBAN [iban]"),
            ("transfer to account 12-345-678901 please", "transfer to account [account] please"),
            ("העברת 150 ₪ לחשבון 12-345-678901", "העברת 150 ₪ לחשבון [account]"),
            ('ת"ז 000000018', 'ת"ז [id]'),
            ("ID 123456789", "ID 123456789"),                          # not a valid ID number
        ])

    def test_what_reminders_and_the_calendar_need_is_left_alone(self):
        for text in ("Call me on 050-123-4567 at 17:30", "The meeting is at 14:30 on 12/12/2026, room 404",
                     "Charge of 3,499.00 ILS at Shufersal", "Pick up at 5 from 12 Herzl St", "Bus 11 at 7:20 tomorrow",
                     "Your parcel code is RR123456789IL", "Order #112-3456789-1234567", "Promo code SAVE20 for 20% off",
                     "Call 02-6543210 or 0501234567", "Your order 123456789 has shipped", ""):
            with self.subTest(text=text):
                self.assertEqual(redact(text), text)


class RedactedWhereCollectedTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.dir, True)

    def test_the_secretary_queues_the_redacted_text(self):
        with mock.patch.object(secretary, "DIR", self.dir), mock.patch.object(secretary, "QUEUE", self.dir / "q"), \
             mock.patch.object(secretary, "_extras", return_value={}):
            secretary.collect({"package": "com.example.bank", "title": "Bank", "body": "Your code is 482913", "key": "k"})
        self.assertEqual(json.loads((self.dir / "q").read_text())["text"], "Your code is [code]")

    def test_a_group_message_is_stored_redacted(self):
        with mock.patch.object(groups, "MESSAGES", self.dir / "m.jsonl"), \
             mock.patch.object(groups, "profile_of", return_value="family"):
            groups.collect("Family", "Dana", "the wifi password: Kids2030!")
        self.assertEqual(json.loads((self.dir / "m.jsonl").read_text())["text"], "the wifi password: [password]")


if __name__ == "__main__":
    unittest.main()
