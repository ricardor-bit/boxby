"""Push-to-talk: hold the talk key, speak, let go. Boxby answers aloud.

Hold   records from the default microphone (Boxby looks alert) and starts
       warming the TTS daemon in the background (if Boxby starts it), so a
       cold start overlaps your speaking and the model's thinking.
Let go the speech-to-text daemon transcribes; the ask plugin answers
       locally; the answer is spoken by the TTS daemon and shown in the panel.
Press the key while Boxby is talking to cut him off.

Only answers to spoken questions are spoken. The TTS daemon is stopped after
`tts_idle_min` without speech, and only if Boxby was the one to start it.
"""
import logging
import os

from PySide6.QtCore import QProcess

from .. import desktop, voice
from . import BasePlugin, Event, cancel

log = logging.getLogger("boxby.voice")
MIN_HOLD = 0.35  # seconds; shorter is an accidental tap


class Plugin(BasePlugin):
    name = "voice"

    def __init__(self, api, cfg):
        super().__init__(api, cfg)
        self.spec = cfg.get("talk_key") or desktop.default_talk_key()
        self.key = desktop.HotKey(self.spec)
        self.key.pressed.connect(self._pressed)
        self.key.released.connect(self._released)
        self.rec = desktop.Recorder(voice.clip_dir())
        self.stt_sock = cfg.get("stt_socket") or voice.STT_SOCK
        self.kokoro = voice.Kokoro(cmd=cfg.get("tts_start_cmd") or None,
                                   sock=cfg.get("tts_socket") or voice.TTS_SOCK)
        self.player = None
        self.idle = None
        self.busy = False
        self.warned = set()

    # ----- lifecycle ----------------------------------------------------------
    def on_event(self, evt):
        if evt.type == "started":
            if not self.key.ok:
                self._warn("key", f"I couldn't take the talk key {self.spec}: "
                                  f"{self.key.error}. Set [plugins.voice] talk_key.")
            else:
                self.api.run_bg(lambda: desktop.shortcut_conflict(self.spec),
                                self._conflict)
        elif evt.type == "ask.answer" and evt.data.get("via") == "voice":
            if self.cfg.get("speak", True):
                self.speak(evt.data.get("text", ""))
        elif evt.type == "quitting":
            self.key.close()
            self._stop_playback()
            if self.rec.active:
                path, _ = self.rec.stop()
                _unlink(path)
            self.kokoro.stop_if_ours()

    def _conflict(self, name, error):
        if name:
            self._warn("conflict", f"Your desktop also uses {self.spec} ({name}), so it may "
                                   "never reach me. Pick another talk_key.")

    # ----- talking --------------------------------------------------------------
    def _pressed(self):
        if self._stop_playback() or self.busy or self.rec.active:
            return  # a press while Boxby talks just cuts him off
        try:
            self.rec.start()
        except OSError as e:
            self._warn("rec", f"I can't record: {e}")
            return
        self.api.activity("alert")
        if self.cfg.get("speak", True) and self.kokoro.cmd and not self.kokoro.up():
            self.api.run_bg(self.kokoro.ensure, lambda r, e: None)  # warm in parallel

    def _released(self):
        if not self.rec.active:
            return
        path, held = self.rec.stop()
        if held < MIN_HOLD:
            _unlink(path)
            self.api.activity(None)
            return
        self.busy = True
        self.api.activity("thinking")
        model = self.cfg.get("stt_model", "")
        sock = self.stt_sock
        self.api.run_bg(lambda: voice.transcribe(path, model, sock), self._heard)

    def _heard(self, text, error):
        self.busy = False
        self.api.activity(None)
        if error:
            log.warning("transcription failed: %s", error)
            self.api.say("I couldn't hear that: the speech-to-text daemon isn't "
                         "answering.", mood="thinking")
            return
        if not text:
            self.api.say("I didn't catch that.", mood="thinking")
            return
        self.api.emit(Event("voice.heard", "voice", {"text": text}, sensitivity="private"))

    # ----- speaking -------------------------------------------------------------
    def speak(self, text):
        line = voice.spoken(text)
        if not line:
            return
        k, c = self.kokoro, self.cfg
        self.api.run_bg(lambda: k.synth(line, c.get("tts_voice", "af_heart"),
                                        c.get("tts_lang", "a"),
                                        float(c.get("tts_speed", 1.0))), self._play)

    def _play(self, wav, error):
        if error:
            log.warning("speech failed: %s", error)
            self._warn("tts", "I can't speak right now (no speech daemon answered). "
                              "Answers stay in the panel.")
            return
        self._stop_playback()
        if desktop.IS_WINDOWS:
            p = _WinPlay(self.api, wav, lambda: self._played(p, wav))
            if not p.running:
                self._played(p, wav)
                return
        else:
            p = QProcess()
            p.finished.connect(lambda *_: self._played(p, wav))
            p.errorOccurred.connect(lambda *_: self._played(p, wav))
            p.start("pw-play", [wav])
        self.player = p
        self.api.activity("happy")

    def _played(self, proc, wav):
        _unlink(wav)
        if self.player is proc:
            self.player = None
            self.api.activity(None)
        if hasattr(proc, "deleteLater"):
            proc.deleteLater()
        cancel(self.idle)
        mins = float(self.cfg.get("tts_idle_min", 5))
        self.idle = self.api.later(mins * 60, self.kokoro.stop_if_ours)

    def _stop_playback(self) -> bool:
        p = self.player
        if isinstance(p, _WinPlay) and p.running:
            p.stop()  # calls _played to clean up
            return True
        if p and not isinstance(p, _WinPlay) and p.state() != QProcess.NotRunning:
            p.kill()  # finished -> _played cleans up
            return True
        return False

    def _warn(self, kind, text):
        if kind not in self.warned:
            self.warned.add(kind)
            self.api.say(text, mood="thinking")


class _WinPlay:
    """Windows playback: winsound plays the WAV asynchronously and a one-shot
    timer for the clip's length stands in for 'finished'."""

    def __init__(self, api, wav, done):
        from ..win32 import play_wav
        self.done, self.running, self.timer = done, False, None
        try:
            secs = play_wav(wav)
        except Exception as e:  # no audio device, bad file
            log.warning("playback failed: %s", e)
            return
        self.running = True
        self.timer = api.later(secs + 0.2, self._finish)

    def _finish(self):
        if self.running:
            self.running = False
            self.done()

    def stop(self):
        from ..win32 import stop_sound
        stop_sound()
        cancel(self.timer)
        self._finish()


def _unlink(path):
    try:
        if path:
            os.unlink(path)
    except OSError:
        pass
