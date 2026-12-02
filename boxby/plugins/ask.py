"""Ask Boxby: questions typed in the panel or spoken with the talk key.

Where answers come from is a preference, chosen in Ask settings (right-click
menu, or the gear on the panel) and saved in state.json:

  local  a model in Ollama on this computer; nothing leaves the machine.
         An optional cloud button sits beside Ask for the odd hard question.
  cloud  Claude Code (or Hermes) answers everything, for computers with no
         local models.

config.toml gives the starting values; the first question with no choice
made yet opens the settings instead of guessing. Whatever the backend, the
cloud only ever receives the question in the box, after the work-data guard
passes it. Earlier answers, mail and calendar are never added to what is sent.
"""
import logging
import time

from .. import config, guard, llm
from . import BasePlugin, Event

log = logging.getLogger("boxby.ask")
CLOUD_NAMES = {"claude": "Claude", "hermes": "Hermes"}
HERMES_CMD = llm.HERMES_CMD


class Plugin(BasePlugin):
    name = "ask"

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        self.panel = None
        self.dialog = None
        self.busy = False
        self.pending = None  # (question, via) waiting on the first settings choice
        api.add_menu("Ask Boxby...", lambda: self.open())
        api.add_menu("Ask settings...", lambda: self.open_settings())

    # ----- preference ---------------------------------------------------------
    def prefs(self) -> dict:
        """The saved choice over config.toml. backend "" = not chosen yet."""
        saved = self.api.state("ask")
        cloud = saved.get("cloud", self.cfg.get("cloud") or "").lower()
        backend = saved.get("backend", self.cfg.get("backend") or "").lower()
        return {"backend": backend if backend in ("local", "cloud") else "",
                "model": saved.get("model") or self.cfg.get("model", "llama3.1:8b"),
                "cloud": cloud if cloud in CLOUD_NAMES else ""}

    def save_prefs(self, p: dict):
        if p.get("backend") == "cloud" and p.get("cloud") not in CLOUD_NAMES:
            return  # the dialog never sends this; refuse it anyway
        self.api.state("ask").update(backend=p["backend"], model=p.get("model", ""),
                                     cloud=p.get("cloud", ""))
        self.api.save_state()
        self._refresh_panel()
        if self.pending:
            question, via = self.pending
            self.pending = None
            self.open(question)
            self.ask(question, via)

    def _cloud_cmd(self, name):
        if self.cfg.get("cloud_cmd") and name == (self.cfg.get("cloud") or "").lower():
            return self.cfg["cloud_cmd"]  # a custom command from config.toml
        return llm.CLOUD_CMDS[name]

    # ----- entry points -------------------------------------------------------
    def open(self, question=""):
        if self.panel is None:  # built on first use only
            from ..panel import AskPanel
            self.panel = AskPanel()
            self.panel.ask_main.connect(lambda q: self.ask(q))
            self.panel.ask_cloud.connect(lambda q: self.ask_cloud(q))
            self.panel.settings.connect(self.open_settings)
            self._refresh_panel()
        self.panel.open_at(self.api.anchor(), question)

    def open_settings(self):
        if self.dialog is None:
            from ..settings import AskSettings
            self.dialog = AskSettings(CLOUD_NAMES)
            self.dialog.saved.connect(self.save_prefs)
            self.dialog.refresh.connect(self._check_backends)
            self.dialog.closed.connect(self._settings_closed)
        self.dialog.load(self.prefs())
        self.dialog.open_near(self.api.anchor())
        self._check_backends()

    def _settings_closed(self):
        if self.pending and not self.prefs()["backend"]:
            self.pending = None
            if self.panel:
                self.panel.done("", "Choose where answers come from in Ask settings first.")

    def _check_backends(self):
        """Fill the dialog: local models (off the UI thread) and cloud installs."""
        url = self.cfg.get("ollama_url", "http://127.0.0.1:11434")
        self.dialog.set_installed({n: llm.cloud_installed(n) for n in CLOUD_NAMES})
        self.api.run_bg(lambda: llm.ollama_models(url),
                        lambda models, err: self.dialog.set_models(
                            models or [], str(err) if err else ""))

    def on_event(self, evt):
        if evt.type == "ask.open":  # e.g. the clipboard helper: fill in, don't send
            self.open(evt.data.get("question", ""))
        elif evt.type == "voice.heard":
            text = evt.data.get("text", "")
            self.open(text)
            self.ask(text, via="voice")

    # ----- asking -------------------------------------------------------------
    def ask(self, question, via="typed"):
        """The main button and the talk key: whichever backend is chosen."""
        p = self.prefs()
        if p["backend"] == "cloud":
            self.ask_cloud(question, via)
        elif p["backend"] == "local":
            self.ask_local(question, via)
        else:
            self.pending = (question, via)
            if self.panel:
                self.panel.done("", "First, choose where answers come from.")
            self.open_settings()

    def ask_local(self, question, via="typed"):
        if self.busy:
            return
        model = self.prefs()["model"]
        kw = dict(model=model, url=self.cfg.get("ollama_url", "http://127.0.0.1:11434"),
                  keep_alive=self.cfg.get("keep_alive", "2m"),
                  num_ctx=self.cfg.get("num_ctx", 4096))
        self._start(f"Thinking locally ({model})...")
        self._run(lambda: llm.ollama(question, **kw), f"local, {model}", via)

    def ask_cloud(self, question, via="typed"):
        name = self.prefs()["cloud"]
        if self.busy or not name:
            return
        found = guard.findings(question, self.cfg.get("work_terms", []))
        if found:
            msg = "Not sent. The question contains: " + ", ".join(found) + "."
            self.panel.done("", msg + " Edit it" + (", or ask locally."
                            if self.prefs()["backend"] == "local" else "."))
            if via == "voice":
                self.api.say("I didn't send that to the cloud: " + ", ".join(found) + ".",
                             mood="thinking")
            return
        label = CLOUD_NAMES[name]
        self._start(f"Asking {label} (only this question is sent)...")
        cmd, workdir = self._cloud_cmd(name), config.STATE_DIR / "cloud"
        self._run(lambda: llm.cloud(question, cmd=cmd, workdir=workdir),
                  f"cloud, {label}", via)

    def _refresh_panel(self):
        if not self.panel:
            return
        p = self.prefs()
        name = CLOUD_NAMES.get(p["cloud"])
        if p["backend"] == "cloud" and name:
            source = f"Answers come from {name}, in the cloud."
        elif p["backend"] == "local":
            source = f"Answers come from {p['model']}, on this computer."
        else:
            source = "Choose where answers come from: the gear, top right."
        extra = f"Ask {name}" if p["backend"] == "local" and name else None
        self.panel.configure(source, extra)

    def _start(self, status):
        self.busy = True
        self.api.activity("thinking")
        if self.panel:
            self.panel.busy(status)

    def _run(self, fn, label, via):
        t0 = time.monotonic()

        def done(answer, error):
            self.busy = False
            self.api.activity(None)
            secs = time.monotonic() - t0
            if error:
                log.warning("%s failed: %s", label, error)
                msg = str(error) if isinstance(error, llm.LLMError) else "something went wrong"
                self.panel.done("", f"{label}: {msg}")
                if via == "voice":
                    self.api.say(f"Sorry, I couldn't answer: {msg}", mood="thinking")
                return
            self.panel.done(answer, f"{label}, {secs:.1f}s")
            if not self.panel.isVisible():
                self.api.say(answer[:160] + ("..." if len(answer) > 160 else ""),
                             mood="happy", actions=[("More", lambda: self.open())])
            self.api.emit(Event("ask.answer", "ask", {"text": answer, "via": via}))
        self.api.run_bg(fn, done)
