"""Accounts, roles and sign-in.

Passwords are stored as scrypt hashes, and recovery codes and session tokens as SHA-256 hashes, so reading the
database gives nobody a way in. A local sign-in guards the app, not the computer: anyone who can open this
folder as you can already read its files.
"""

import base64
from dataclasses import dataclass
import hashlib
import hmac
import secrets
import time
import unicodedata

N, R, P = 2**15, 8, 1
LEAST_PASSWORD = 10
FREE_TRIES, LONGEST_WAIT = 4, 900
SESSION_IDLE, SESSION_MOST = 12 * 3600, 14 * 86_400

# What each role may do. Nothing here reaches messages, credentials or a Discord server's own data.
SEE_STATUS = "see status"
SEE_HEALTH = "see bot health"
SEE_BLACKBOX = "open black boxes"
SEE_READINGS = "see every reading"
SETUP = "set up a bot"
DRILL = "run fire drills"
RECOVER = "use recovery tools"
SETTINGS = "change settings"
ACCOUNTS = "manage accounts"

ROLES = {
    "member": {SEE_STATUS},
    "server owner": {SEE_STATUS, SEE_HEALTH},
    "self-hoster": {SEE_STATUS, SEE_HEALTH, SETUP},
    "staff": {SEE_STATUS, SEE_HEALTH, SEE_BLACKBOX},
    "developer": {SEE_STATUS, SEE_HEALTH, SEE_BLACKBOX, SEE_READINGS, SETUP, DRILL},
    "owner": {SEE_STATUS, SEE_HEALTH, SEE_BLACKBOX, SEE_READINGS, SETUP, DRILL, RECOVER, SETTINGS, ACCOUNTS},
}


class Refused(Exception):
    """A sign-in or account change that isn't allowed. The words are safe to show."""


@dataclass(frozen=True)
class Account:
    id: int
    name: str
    role: str
    discord: bool = False

    def can(self, what):
        return what in ROLES[self.role]


def hash_password(password):
    salt = secrets.token_bytes(16)
    made = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=N, r=R, p=P, maxmem=128 * N * R * 2)
    return "$".join(["scrypt", str(N), str(R), str(P), base64.b64encode(salt).decode(), base64.b64encode(made).decode()])


def check_password(password, stored):
    try:
        kind, n, r, p, salt, made = stored.split("$")
        if kind != "scrypt":
            return False
        again = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), maxmem=128 * int(n) * int(r) * 2)
        return hmac.compare_digest(again, base64.b64decode(made))
    except (ValueError, AttributeError):
        return False


NOBODY = None


def digest(secret):
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def tidy(name):
    name = " ".join(unicodedata.normalize("NFKC", name).split())
    if not 2 <= len(name) <= 32 or any(not (c.isalnum() or c in " ._-") for c in name):
        raise Refused("Use 2 to 32 letters, numbers, spaces, dots, dashes or underscores for the name.")
    return name


class Accounts:
    def __init__(self, store, clock=time.time):
        self.store, self.clock = store, clock

    def empty(self):
        return not self.store.rows("SELECT 1 FROM accounts LIMIT 1")

    def make(self, row):
        return Account(row["id"], row["name"], row["role"], bool(row["discord"]))

    def everyone(self):
        return self.store.rows("SELECT id, name, role, created, disabled, discord IS NOT NULL AS discord, password IS NOT NULL AS password "
                               "FROM accounts ORDER BY created")

    # Creating and changing -----------------------------------------------------------------------

    def create(self, name, password, role="member"):
        """Make an account with a password. Returns (account, recovery codes); the codes are never shown again."""
        name = tidy(name)
        self.suitable(password, name)
        if role not in ROLES:
            raise Refused("There's no role with that name.")
        stored, codes = hash_password(password), self.fresh_codes()
        with self.store.writing() as db:
            first = not db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone()
            if db.execute("SELECT 1 FROM accounts WHERE folded = ?", (name.casefold(),)).fetchone():
                raise Refused("That name is taken.")
            # Whoever sets Resilience up owns it. Everyone after that starts with the role they were given.
            role = "owner" if first else role
            known = db.execute("INSERT INTO accounts (name, folded, role, password, created) VALUES (?, ?, ?, ?, ?)",
                               (name, name.casefold(), role, stored, self.clock())).lastrowid
            db.executemany("INSERT INTO recovery_codes (account, code) VALUES (?, ?)", [(known, digest(c)) for c in codes])
        self.store.audit(name, f"account created as {role}")
        return Account(known, name, role), codes

    @staticmethod
    def suitable(password, name=""):
        if len(password) < LEAST_PASSWORD:
            raise Refused(f"Use at least {LEAST_PASSWORD} characters for the password.")
        if len(password) > 256:
            raise Refused("That password is too long.")
        if len(set(password)) < 5 or name and name.casefold() in password.casefold() and len(password) < len(name) + 8:
            raise Refused("That password is too easy to guess.")

    @staticmethod
    def fresh_codes(count=8):
        letters = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
        return ["-".join("".join(secrets.choice(letters) for _ in range(5)) for _ in range(3)) for _ in range(count)]

    def with_discord(self, discord, name, create=True):
        """The account linked to a Discord user. Only a hash of the Discord ID is kept."""
        linked = digest("discord:" + str(discord))
        rows = self.store.rows("SELECT * FROM accounts WHERE discord = ?", linked)
        if rows:
            if rows[0]["disabled"]:
                raise Refused("This account is turned off.")
            return self.make(rows[0])
        if not create or self.empty():
            raise Refused("Create the owner's account on this computer first.")
        name = "".join(c for c in unicodedata.normalize("NFKC", name) if c.isalnum() or c in " ._-").strip()[:24] or "member"
        if len(name) < 2:
            name += "-member"
        wanted, extra = name, 1
        while self.store.rows("SELECT 1 FROM accounts WHERE folded = ?", wanted.casefold()):
            extra += 1
            wanted = f"{name}-{extra}"
        with self.store.writing() as db:
            known = db.execute("INSERT INTO accounts (name, folded, role, discord, created) VALUES (?, ?, 'member', ?, ?)",
                               (wanted, wanted.casefold(), linked, self.clock())).lastrowid
        self.store.audit(wanted, "account created with Discord")
        return Account(known, wanted, "member", True)

    def link_discord(self, account, discord):
        linked = digest("discord:" + str(discord))
        with self.store.writing() as db:
            other = db.execute("SELECT id FROM accounts WHERE discord = ?", (linked,)).fetchone()
            if other and other["id"] != account.id:
                raise Refused("That Discord account is already linked to someone else.")
            db.execute("UPDATE accounts SET discord = ? WHERE id = ?", (linked, account.id))
        self.store.audit(account.name, "linked Discord")

    def change(self, by, known, role=None, disabled=None):
        """Change someone's role or turn their account off. There is always at least one owner who can sign in."""
        if not by.can(ACCOUNTS):
            raise Refused("Only an owner can change accounts.")
        if role is not None and role not in ROLES:
            raise Refused("There's no role with that name.")
        with self.store.writing() as db:
            row = db.execute("SELECT * FROM accounts WHERE id = ?", (known,)).fetchone()
            if not row:
                raise Refused("That account doesn't exist.")
            role = row["role"] if role is None else role
            disabled = row["disabled"] if disabled is None else int(disabled)
            others = db.execute("SELECT COUNT(*) FROM accounts WHERE role = 'owner' AND NOT disabled AND id != ?", (known,)).fetchone()[0]
            if not others and (role != "owner" or disabled):
                raise Refused("Resilience needs at least one owner.")
            db.execute("UPDATE accounts SET role = ?, disabled = ? WHERE id = ?", (role, disabled, known))
            # A change takes effect now, not when an old session runs out.
            db.execute("DELETE FROM sessions WHERE account = ?", (known,))
        self.store.audit(by.name, f"set {row['name']} to {role}{', turned off' if disabled else ''}")

    def set_password(self, account, password):
        self.suitable(password, account.name)
        stored, codes = hash_password(password), self.fresh_codes()
        with self.store.writing() as db:
            db.execute("UPDATE accounts SET password = ? WHERE id = ?", (stored, account.id))
            db.execute("DELETE FROM recovery_codes WHERE account = ?", (account.id,))
            db.executemany("INSERT INTO recovery_codes (account, code) VALUES (?, ?)", [(account.id, digest(c)) for c in codes])
            db.execute("DELETE FROM sessions WHERE account = ?", (account.id,))
        self.store.audit(account.name, "password changed")
        return codes

    # Signing in ----------------------------------------------------------------------------------

    def wait(self, subject):
        rows = self.store.rows("SELECT until FROM throttle WHERE subject = ?", digest(subject))
        return max(0, rows[0]["until"] - self.clock()) if rows else 0

    def failed(self, subject):
        with self.store.writing() as db:
            row = db.execute("SELECT failures FROM throttle WHERE subject = ?", (digest(subject),)).fetchone()
            count = (row["failures"] if row else 0) + 1
            pause = 0 if count < FREE_TRIES else min(LONGEST_WAIT, 2 ** (count - FREE_TRIES + 2))
            db.execute("INSERT OR REPLACE INTO throttle VALUES (?, ?, ?)", (digest(subject), count, self.clock() + pause))

    def guard(self, subject):
        if wait := self.wait(subject):
            raise Refused(f"Too many tries. Wait {int(wait) + 1} seconds.")

    def sign_in(self, name, password):
        """The account, or Refused. A wrong name and a wrong password take as long and say the same thing."""
        global NOBODY
        subject = "name:" + " ".join(name.casefold().split())
        self.guard(subject)
        rows = self.store.rows("SELECT * FROM accounts WHERE folded = ?", " ".join(unicodedata.normalize("NFKC", name).split()).casefold())
        NOBODY = NOBODY or hash_password(secrets.token_hex(16))
        right = check_password(password[:1024], rows[0]["password"] if rows and rows[0]["password"] else NOBODY)
        if not rows or not right or rows[0]["disabled"]:
            self.failed(subject)
            self.store.audit(rows[0]["name"] if rows else "someone", "failed to sign in")
            raise Refused("That name and password don't match.")
        self.forgive(subject)
        self.store.audit(rows[0]["name"], "signed in")
        return self.make(rows[0])

    def use_code(self, name, code):
        """Sign in with a recovery code, which then stops working. The caller should ask for a new password."""
        subject = "name:" + " ".join(name.casefold().split())
        self.guard(subject)
        code = "".join(c for c in code.upper() if c.isalnum())
        code = "-".join(code[i:i + 5] for i in range(0, len(code), 5))
        with self.store.writing() as db:
            row = db.execute("SELECT a.* FROM accounts a JOIN recovery_codes c ON c.account = a.id WHERE a.folded = ? AND c.code = ? "
                             "AND c.used IS NULL AND NOT a.disabled", (" ".join(name.casefold().split()), digest(code))).fetchone()
            if row:
                db.execute("UPDATE recovery_codes SET used = ? WHERE account = ? AND code = ?", (self.clock(), row["id"], digest(code)))
        if not row:
            self.failed(subject)
            raise Refused("That name and recovery code don't match.")
        self.forgive(subject)
        self.store.audit(row["name"], "signed in with a recovery code")
        return self.make(row)

    def forgive(self, subject):
        with self.store.writing() as db:
            db.execute("DELETE FROM throttle WHERE subject = ?", (digest(subject),))

    # Sessions, for the web panel -----------------------------------------------------------------

    def open_session(self, account):
        token = secrets.token_urlsafe(32)
        with self.store.writing() as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (digest(token), account.id, self.clock(), self.clock()))
        return token

    def session(self, token):
        """The account a session belongs to, or None. The role is read each time, so a change applies at once."""
        if not token:
            return None
        now = self.clock()
        rows = self.store.rows("SELECT a.*, s.created AS begun, s.seen FROM sessions s JOIN accounts a ON a.id = s.account WHERE s.token = ?", digest(token))
        if not rows or rows[0]["disabled"] or now - rows[0]["seen"] > SESSION_IDLE or now - rows[0]["begun"] > SESSION_MOST:
            return None
        if now - rows[0]["seen"] > 60:
            with self.store.writing() as db:
                db.execute("UPDATE sessions SET seen = ? WHERE token = ?", (now, digest(token)))
        return self.make(rows[0])

    def close_session(self, token):
        with self.store.writing() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (digest(token or ""),))
