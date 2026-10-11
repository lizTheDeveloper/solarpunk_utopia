"""
Password hashing and policy (design.md T3).

bcrypt with a per-hash salt. A dummy hash is checked for unknown accounts so
login takes the same time whether or not the name exists (T4).
"""

import unicodedata

import bcrypt

BCRYPT_ROUNDS = 12
MIN_LENGTH = 10
MAX_BYTES = 72  # bcrypt ignores everything after 72 bytes; refuse rather than silently truncate

# The most common passwords in public breach corpora (lowercased).
COMMON = frozenset("""
123456 password 12345678 qwerty 123456789 12345 1234 111111 1234567 dragon 123123 baseball abc123
football monkey letmein 696969 shadow master 666666 qwertyuiop 123321 mustang 1234567890 michael
654321 superman 1qaz2wsx 7777777 121212 000000 qazwsx 123qwe killer trustno1 jordan jennifer zxcvbnm
asdfgh hunter buster soccer harley batman andrew tigger sunshine iloveyou 2000 charlie robert thomas
hockey ranger daniel starwars klaster 112233 george computer michelle jessica pepper 1111 zxcvbn
555555 11111111 131313 freedom 777777 pass maggie 159753 aaaaaa ginger princess joshua cheese amanda
summer love ashley nicole chelsea biteme matthew access yankees 987654321 dallas austin thunder taylor
matrix passw0rd password1 password123 welcome welcome1 admin admin123 changeme solarpunk qwerty123
""".split())

_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(BCRYPT_ROUNDS))


def password_problem(password: str) -> str | None:
    """Why this password is not acceptable, or None if it is."""
    if len(password) < MIN_LENGTH:
        return f"Password must be at least {MIN_LENGTH} characters"
    if len(password.encode("utf-8")) > MAX_BYTES:
        return f"Password must be at most {MAX_BYTES} bytes (about {MAX_BYTES} letters)"
    if password.lower() in COMMON or len(set(password)) < 4:
        return "That password is too easy to guess"
    return None


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(BCRYPT_ROUNDS)).decode("ascii")


def normalize_name(name: str) -> str:
    """Display form: Unicode NFC, whitespace collapsed and trimmed."""
    return " ".join(unicodedata.normalize("NFC", name).split())


def name_key(name: str) -> str:
    """The ONE comparison key for account names (uniqueness and login).

    NFKC folds compatibility look-alikes (fullwidth letters, ligatures),
    casefold handles non-ASCII case, and all Unicode whitespace collapses.
    SQL never re-derives this: it only compares stored keys.
    """
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


def verify_password(stored_hash: str | None, password: str) -> bool:
    """Constant-time check. With no stored hash, still spends one bcrypt check.
    Over-long input is truncated to what bcrypt reads (never accepted at set time)."""
    password = password.encode("utf-8")[:MAX_BYTES].decode("utf-8", "ignore")
    if not stored_hash:
        bcrypt.checkpw(password.encode("utf-8"), _DUMMY_HASH)
        return False
    try:
        return bcrypt.checkpw(password.encode("utf-8"), stored_hash.encode("ascii"))
    except ValueError:
        return False
