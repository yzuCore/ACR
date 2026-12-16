"""Accounts, sign-in and keeping private things private."""

import json

from resilience import accounts, redact
from resilience.accounts import ROLES, Accounts, Refused, check_password, hash_password
from tests.support import StoreCase, reading

GOOD = "correct horse battery"


class AccountTests(StoreCase):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.accounts = Accounts(self.store, clock=lambda: self.now)
        self.owner, self.codes = self.accounts.create("Yzu", GOOD)

    def test_the_first_account_owns_it_and_later_ones_do_not(self):
        second, _ = self.accounts.create("Friend", GOOD)
        self.assertEqual((self.owner.role, second.role), ("owner", "member"))

    def test_signing_in_ignores_case_in_the_name_only(self):
        self.assertEqual(self.accounts.sign_in(" yZU ", GOOD).name, "Yzu")
        with self.assertRaises(Refused):
            self.accounts.sign_in("Yzu", GOOD.upper())

    def test_a_wrong_name_and_a_wrong_password_look_the_same(self):
        said = []
        for name in ("Yzu", "Nobody"):
            with self.assertRaises(Refused) as refused:
                self.accounts.sign_in(name, "wrong password")
            said.append(str(refused.exception))
        self.assertEqual(said[0], said[1])

    def test_guessing_is_slowed_down_even_after_a_restart(self):
        for _ in range(4):
            with self.assertRaises(Refused):
                self.accounts.sign_in("Yzu", "wrong password")
        again = Accounts(self.store, clock=lambda: self.now)
        with self.assertRaisesRegex(Refused, "Too many"):
            again.sign_in("Yzu", GOOD)
        self.now += 60
        self.assertEqual(again.sign_in("Yzu", GOOD).name, "Yzu")

    def test_a_recovery_code_works_once(self):
        self.assertEqual(self.accounts.use_code("yzu", self.codes[0].lower().replace("-", " ")).name, "Yzu")
        with self.assertRaises(Refused):
            self.accounts.use_code("yzu", self.codes[0])

    def test_a_new_password_ends_sessions_and_old_codes(self):
        token = self.accounts.open_session(self.owner)
        self.accounts.set_password(self.owner, "another good password")
        self.assertIsNone(self.accounts.session(token))
        with self.assertRaises(Refused):
            self.accounts.use_code("yzu", self.codes[1])

    def test_nothing_secret_is_stored_as_it_was_typed(self):
        token = self.accounts.open_session(self.owner)
        self.accounts.with_discord("123456789012345678", "Someone")
        with self.store.lock:
            stored = "\n".join(self.store.db.iterdump())
        for secret in (GOOD, token, self.codes[0], "123456789012345678"):
            self.assertNotIn(secret, stored)

    def test_there_is_always_an_owner(self):
        for change in ({"role": "member"}, {"disabled": True}):
            with self.assertRaises(Refused):
                self.accounts.change(self.owner, self.owner.id, **change)

    def test_only_an_owner_changes_roles_and_it_applies_at_once(self):
        friend, _ = self.accounts.create("Friend", GOOD)
        with self.assertRaises(Refused):
            self.accounts.change(friend, friend.id, role="owner")
        token = self.accounts.open_session(friend)
        self.accounts.change(self.owner, friend.id, disabled=True)
        self.assertIsNone(self.accounts.session(token))
        with self.assertRaises(Refused):
            self.accounts.sign_in("Friend", GOOD)

    def test_sessions_run_out(self):
        token = self.accounts.open_session(self.owner)
        self.now += accounts.SESSION_IDLE + 1
        self.assertIsNone(self.accounts.session(token))

    def test_weak_passwords_and_odd_names_are_refused(self):
        for name, password in (("New", "short"), ("New", "aaaaaaaaaaaa"), ("<b>", GOOD), ("x", GOOD), ("YZU", GOOD)):
            with self.subTest(name=name, password=password), self.assertRaises(Refused):
                self.accounts.create(name, password)

    def test_discord_cannot_make_the_first_account(self):
        self.store.db.execute("DELETE FROM accounts")
        with self.assertRaises(Refused):
            self.accounts.with_discord("1", "Someone")

    def test_only_owners_can_recover_or_manage(self):
        for what in (accounts.RECOVER, accounts.ACCOUNTS, accounts.SETTINGS):
            self.assertEqual([role for role, can in ROLES.items() if what in can], ["owner"])

    def test_a_damaged_hash_is_a_wrong_password(self):
        self.assertTrue(check_password("x" * 12, hash_password("x" * 12)))
        for stored in ("", None, "scrypt$1", "md5$1$1$1$aa$aa"):
            self.assertFalse(check_password("x" * 12, stored))


class RedactionTests(StoreCase):
    # Made up here, in pieces, so no scanner mistakes it for a real one.
    TOKEN = "M" + "a1B2" * 6 + ".Gx1yZ2." + "q9" * 16

    def test_private_things_are_taken_out_of_words(self):
        words = f"token={self.TOKEN} and {self.TOKEN} from 203.0.113.9 by me@example.com and 2001:db8::7 and 2001:db8:1:2:3:4:5:6 id 123456789012345678 in C:\\Users\\Someone\\x and /home/someone/y"
        clean = redact.words(words)
        for private in (self.TOKEN, "203.0.113.9", "2001:db8", "me@example.com", "123456789012345678", "Someone", "someone"):
            self.assertNotIn(private, clean)

    def test_ordinary_readings_come_through_unchanged(self):
        one = reading(1797397602.5)
        self.assertEqual(redact.clean(one), one)
        self.assertEqual(redact.words("2026.12.16.1 connected in 00:12:31"), "2026.12.16.1 connected in 00:12:31")

    def test_a_saved_black_box_is_clean(self):
        one = reading(1000.0)
        one["bots"]["production"]["log"] = [[999.0, "ERROR", f"Authorization: Bot {self.TOKEN}"]]
        one["password"] = "hunter2hunter2"
        self.store.add_reading(one)
        saved = self.store.export(self.store.open_incident("production", 1000.0, "down", "Stopped"))
        self.assertNotIn(self.TOKEN, saved)
        self.assertNotIn("hunter2", saved)
        self.assertTrue(json.loads(saved)["blackbox"])
