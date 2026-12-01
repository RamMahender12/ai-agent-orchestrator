"""Single admin login. Credentials come from ADMIN_EMAIL and ADMIN_PASSWORD; the session is a signed cookie."""
import hashlib
import hmac
import os
import secrets
import time

COOKIE = "session"
MAX_AGE = 12 * 3600
# Without SESSION_SECRET a new key is made at every start, so restarting the server signs everyone out.
_SECRET = (os.getenv("SESSION_SECRET") or secrets.token_hex(32)).encode()
# ponytail: failed attempts are counted in memory per address; use a shared store if there are ever several servers
_failures: dict = {}
MAX_FAILURES, WINDOW = 5, 300


def _admin() -> tuple:
    return os.getenv("ADMIN_EMAIL", "").strip().lower(), os.getenv("ADMIN_PASSWORD", "")


def configured() -> bool:
    return all(_admin())


def locked(who: str) -> bool:
    recent = [t for t in _failures.get(who, []) if time.time() - t < WINDOW]
    _failures[who] = recent
    return len(recent) >= MAX_FAILURES


def check(who: str, email: str, password: str) -> bool:
    admin_email, admin_password = _admin()
    # both are always compared, so timing does not reveal which one was wrong
    email_ok = hmac.compare_digest(email.strip().lower().encode(), admin_email.encode())
    password_ok = hmac.compare_digest(password.encode(), admin_password.encode())
    if configured() and email_ok and password_ok:
        _failures.pop(who, None)
        return True
    _failures.setdefault(who, []).append(time.time())
    return False


def _sign(expires: str) -> str:
    # the admin credentials are part of the signature: changing them ends existing sessions
    return hmac.new(_SECRET, "\n".join((expires, *_admin())).encode(), hashlib.sha256).hexdigest()


def new_session() -> str:
    expires = str(int(time.time()) + MAX_AGE)
    return f"{expires}.{_sign(expires)}"


def valid(session: str) -> bool:
    expires, _, signature = (session or "").partition(".")
    return (configured() and expires.isdigit() and int(expires) > time.time()
            and hmac.compare_digest(signature.encode(), _sign(expires).encode()))
