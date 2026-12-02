"""Google OAuth for an installed (desktop) app, using only the standard library.

Flow: PKCE + loopback redirect on 127.0.0.1, as Google recommends for
desktop clients. Run once with `boxby --google-login`; afterwards Boxby only
uses the refresh token.

Files (both chmod 600, in ~/.config/boxby which is 0700):
  client_secret.json  downloaded from Google Cloud (Desktop app client)
  token.json          written here; never printed, logged or committed

Only the two read-only scopes below are requested, and a token that comes
back with any other scope is refused rather than saved.
"""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCOPES = (
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.metadata",
)
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"


class AuthError(Exception):
    pass


def _write_private(path: Path, data: dict):
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def save_client(config_dir: Path, client_id: str, secret: str) -> Path:
    """Write a Desktop client JSON from pasted values (same shape Google's
    Download JSON gives). Values are checked for shape, never printed."""
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise AuthError("client ID should end with .apps.googleusercontent.com")
    if not secret.startswith("GOCSPX-") or len(secret) < 20:
        raise AuthError("client secret should start with GOCSPX-")
    path = config_dir / "client_secret.json"
    _write_private(path, {"installed": {
        "client_id": client_id, "client_secret": secret,
        "auth_uri": AUTH_URL, "token_uri": TOKEN_URL,
        "redirect_uris": ["http://localhost"]}})
    return path


def load_client(config_dir: Path) -> dict:
    path = config_dir / "client_secret.json"
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        raise AuthError(f"missing {path}: download the Desktop app OAuth client JSON there")
    client = raw.get("installed")
    if not client:
        raise AuthError("client_secret.json is not a Desktop app client "
                        "(expected an 'installed' section)")
    if os.stat(path).st_mode & 0o077:
        os.chmod(path, 0o600)
    return client


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def auth_url(client_id: str, redirect: str, challenge: str, state: str) -> str:
    return AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "access_type": "offline",
        "prompt": "consent",  # always return a refresh token
    })


def check_scopes(granted: str) -> list[str]:
    """Refuse anything wider than asked; return scopes the user left unticked."""
    got = set(granted.split())
    extra = got - set(SCOPES)
    if extra:
        raise AuthError(f"Google granted unexpected scopes {sorted(extra)}; not saving")
    return [s for s in SCOPES if s not in got]


def _post(url: str, form: dict) -> dict:
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        # error bodies carry codes like invalid_grant, never token values
        try:
            err = json.load(e).get("error", e.code)
        except ValueError:
            err = e.code
        raise AuthError(f"token endpoint refused: {err}") from None


def login(config_dir: Path, open_browser=webbrowser.open, timeout=300) -> list[str]:
    """Interactive sign-in. Returns scopes the user did not grant (if any)."""
    client = load_client(config_dir)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    result = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_error(400, "state mismatch")
                return
            result["code"] = q.get("code", [""])[0]
            result["error"] = q.get("error", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            msg = "Boxby is signed in. You can close this tab." if result["code"] \
                else "Sign-in was cancelled."
            self.wfile.write(f"<p style='font:16px sans-serif'>{msg}</p>".encode())

        def log_message(self, *_):  # keep the auth code out of stderr
            pass

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    srv.timeout = timeout
    redirect = f"http://127.0.0.1:{srv.server_address[1]}"
    url = auth_url(client["client_id"], redirect, challenge, state)
    print("Opening Google sign-in in your browser. If it does not open, visit:")
    print(url)
    open_browser(url)
    deadline = time.monotonic() + timeout
    while "code" not in result and time.monotonic() < deadline:
        srv.handle_request()
    srv.server_close()
    if not result.get("code"):
        raise AuthError(f"sign-in did not complete ({result.get('error') or 'timed out'})")

    tok = _post(client.get("token_uri", TOKEN_URL), {
        "code": result["code"],
        "client_id": client["client_id"],
        "client_secret": client.get("client_secret", ""),
        "redirect_uri": redirect,
        "grant_type": "authorization_code",
        "code_verifier": verifier,
    })
    missing = check_scopes(tok.get("scope", ""))
    if "refresh_token" not in tok:
        raise AuthError("Google returned no refresh token; remove Boxby's access at "
                        "myaccount.google.com/permissions and sign in again")
    save_token(config_dir, tok)
    return missing


def save_token(config_dir: Path, tok: dict, keep_refresh: str | None = None):
    _write_private(config_dir / "token.json", {
        "access_token": tok["access_token"],
        "refresh_token": tok.get("refresh_token") or keep_refresh,
        "expiry": time.time() + int(tok.get("expires_in", 3600)),
        "scope": tok.get("scope", ""),
    })


def refresh(config_dir: Path, token: dict) -> dict:
    client = load_client(config_dir)
    tok = _post(client.get("token_uri", TOKEN_URL), {
        "client_id": client["client_id"],
        "client_secret": client.get("client_secret", ""),
        "refresh_token": token["refresh_token"],
        "grant_type": "refresh_token",
    })
    check_scopes(tok.get("scope", token.get("scope", "")))
    save_token(config_dir, tok, keep_refresh=token["refresh_token"])
    return json.loads((config_dir / "token.json").read_text())
