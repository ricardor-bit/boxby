"""New-mail bubbles from Gmail (gmail.metadata: headers only, never bodies).

Uses the history API: one cheap call a minute asks "what was added to the
inbox since historyId X". Only new, unread inbox mail outside the skipped
categories is shown, with sender and subject and an Open button. Boxby
never sends, deletes, labels or marks anything as read; the scope cannot.

Mail subjects are shown on screen only. Events carry sensitivity="private"
so no later LLM/TTS plugin may forward them unless allowed per plugin.
"""
import logging
from email.utils import parseaddr

from . import BasePlugin, Event

log = logging.getLogger("boxby.gmail")
BASE = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_SHOWN = 3        # more than this at once becomes one summary bubble
MAX_FETCH = 5        # headers fetched per poll, newest first
MAX_PAGES = 3
DEFAULT_SKIP = ["CATEGORY_PROMOTIONS", "CATEGORY_SOCIAL"]


def new_inbox_ids(history: list[dict], skip: list[str]) -> list[dict]:
    """Messages added to the inbox, unread, not in a skipped category.
    Newest last, de-duplicated."""
    seen, out = set(), []
    for h in history:
        for added in h.get("messagesAdded", []):
            m = added.get("message", {})
            labels = set(m.get("labelIds", []))
            if m.get("id") in seen or not {"INBOX", "UNREAD"} <= labels:
                continue
            if labels & ({"SENT", "DRAFT", "SPAM", "TRASH"} | set(skip)):
                continue
            seen.add(m["id"])
            out.append(m)
    return out


def sender(from_header: str) -> str:
    name, addr = parseaddr(from_header or "")
    return (name or addr or "someone").strip('"')


def headers(msg: dict) -> dict:
    return {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}


def thread_url(email: str, thread_id: str) -> str:
    return f"https://mail.google.com/mail/?authuser={email}#inbox/{thread_id}"


class Plugin(BasePlugin):
    name = "gmail"
    tick_seconds = 60

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        self.st = api.state(self.name)
        self.warned = set()
        self.busy = False

    def on_event(self, evt):
        if evt.type == "started":
            self.on_tick(None)

    def on_tick(self, now):
        if self.busy:
            return
        if not self.api.google.signed_in():
            if "signin" not in self.warned:
                self.warned.add("signin")
                self.api.say("Gmail needs Google sign-in: run boxby --google-login",
                             mood="thinking")
            return
        self.busy = True
        g, hist_id = self.api.google, self.st.get("history_id")
        skip = self.cfg.get("skip_categories", DEFAULT_SKIP)
        self.api.run_bg(lambda: self._poll(g, hist_id, skip), self._polled)

    @staticmethod
    def _poll(g, hist_id, skip):
        """Runs off the UI thread. Returns (state_update, messages, total)."""
        from ..google.client import HttpError
        if not hist_id:
            prof = g.get(f"{BASE}/profile", fields="emailAddress,historyId")
            # start from now: mail that was already there is not "new"
            return {"history_id": prof["historyId"], "email": prof["emailAddress"]}, [], 0
        history, page, latest = [], None, hist_id
        try:
            for _ in range(MAX_PAGES):
                params = {"startHistoryId": hist_id, "historyTypes": "messageAdded",
                          "labelId": "INBOX",
                          "fields": "history(messagesAdded/message(id,threadId,labelIds)),"
                                    "historyId,nextPageToken"}
                if page:
                    params["pageToken"] = page
                r = g.get(f"{BASE}/history", **params)
                history += r.get("history", [])
                latest = r.get("historyId", latest)
                page = r.get("nextPageToken")
                if not page:
                    break
        except HttpError as e:
            if e.status == 404:  # history id too old (Boxby was off for days)
                prof = g.get(f"{BASE}/profile", fields="emailAddress,historyId")
                return {"history_id": prof["historyId"], "email": prof["emailAddress"]}, [], 0
            raise
        new = new_inbox_ids(history, skip)
        shown = []
        for m in reversed(new[-MAX_FETCH:]):  # newest first
            full = g.get(f"{BASE}/messages/{m['id']}", format="metadata",
                         metadataHeaders=["From", "Subject"],
                         fields="id,threadId,payload/headers")
            h = headers(full)
            shown.append({"thread": full.get("threadId", m.get("threadId")),
                          "from": sender(h.get("from")),
                          "subject": (h.get("subject") or "(no subject)")[:90]})
        return {"history_id": latest}, shown, len(new)

    def _polled(self, result, error):
        self.busy = False
        if error:
            log.warning("gmail poll failed: %s", error)
            if type(error).__name__ not in self.warned:
                self.warned.add(type(error).__name__)
                self.api.say("I can't reach Gmail right now. I'll keep trying.",
                             mood="thinking")
            return
        update, msgs, total = result
        self.st.update(update)
        self.api.save_state()
        if not msgs:
            return
        email = self.st.get("email", "")
        if total > MAX_SHOWN:
            latest = msgs[0]
            self.api.say(f"{total} new emails. Latest from {latest['from']}",
                         mood="alert", unprompted=True,
                         actions=[("Open", lambda: self.api.open_url(
                             f"https://mail.google.com/mail/?authuser={email}#inbox"))])
        else:
            for m in reversed(msgs):  # oldest first, so the newest ends on top
                self.api.say(f"{m['from']}: {m['subject']}", mood="alert",
                             unprompted=True,
                             actions=[("Open", lambda t=m["thread"]: self.api.open_url(
                                 thread_url(email, t)))])
        self.api.emit(Event("mail.new", "gmail", {"count": total, "messages": msgs},
                            sensitivity="private"))
