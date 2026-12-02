"""Minimal authorised GET client for the Google REST APIs.

Blocking by design: plugins call it through api.run_bg(), never on the UI
thread. Refreshes the access token when it is near expiry or on a 401.
Nothing here logs URLs with tokens, headers or response bodies.
"""
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import oauth


class NotSignedIn(Exception):
    pass


class HttpError(Exception):
    def __init__(self, status: int, reason: str = ""):
        super().__init__(f"HTTP {status} {reason}".strip())
        self.status = status


def _urlopen_json(url: str, headers: dict) -> dict:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            reason = json.load(e).get("error", {}).get("status", "")
        except (ValueError, AttributeError):
            reason = ""
        raise HttpError(e.code, reason) from None


class Google:
    def __init__(self, config_dir: Path, transport=_urlopen_json,
                 refresher=oauth.refresh):
        self.dir = config_dir
        self._transport = transport
        self._refresher = refresher
        self._lock = threading.Lock()  # calendar and gmail may refresh at once
        self._token = None

    def signed_in(self) -> bool:
        return (self.dir / "token.json").exists()

    def _access(self, force=False) -> str:
        with self._lock:
            if self._token is None:
                try:
                    self._token = json.loads((self.dir / "token.json").read_text())
                except FileNotFoundError:
                    raise NotSignedIn("run: boxby --google-login") from None
            if force or self._token.get("expiry", 0) - 60 < time.time():
                try:
                    self._token = self._refresher(self.dir, self._token)
                except oauth.AuthError as e:
                    raise NotSignedIn(str(e)) from None
            return self._token["access_token"]

    def get(self, url: str, **params) -> dict:
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        for attempt in (0, 1):
            headers = {"Authorization": "Bearer " + self._access(force=attempt == 1)}
            try:
                return self._transport(url, headers)
            except HttpError as e:
                if e.status != 401 or attempt:
                    raise
        raise AssertionError("unreachable")
