# Boxby

A little block-shaped desktop companion for Linux and Windows. Boxby stands just above your dock, follows your cursor with his eyes, and does a few things for you:
- reminds you of meetings;
- tells you about new mail;
- answers questions with a **local** model;
- listens when you hold a key;
- lets your AI agents tap you on the shoulder when a job is done.

He is built to be light: under 100 MB of memory and about 0% CPU when idle, never touches the GPU, and animates only when something happens.

> **Status:**
> - **Linux** with GNOME on **X11**: works and is used daily.
> - **Wayland:** untested. The talk key, idle time and screen-following use X11 directly.
> - **Windows 10/11:** new and **not yet tried on a real Windows PC**. Its platform layer is unit-tested; please report what breaks.

## Features

All features are plugins, switched on in `~/.config/boxby/config.toml`. Only the first is on by default.

| Plugin | What it does |
|---|---|
| `encourage` | A friendly line now and then; changes through the day. Tap him to make him jump. |
| `gcal` | Google Calendar reminders a few minutes before each meeting. Read-only access. |
| `gmail` | A bubble for new inbox mail with sender, subject and an Open button. Headers only: Boxby cannot read bodies, send or delete. |
| `voice` | Hold the talk key, speak, let go. Uses *your* speech-to-text and text-to-speech daemons (see [Voice](#voice)). |
| `ask` | Right-click → **Ask Boxby…**, or ask with the talk key. Answers come from a local [Ollama](https://ollama.com) model or from the cloud (Claude Code or Hermes): you pick in **Ask settings…** (see [Asking](#asking)). |
| `agents` | An inbox for notes from AI agents and scripts; hooks for Claude Code and Codex included. Notify-only. |
| `routine` | Quiet hours, an optional shift rota, and a daily briefing. |
| `focus` | A Pomodoro timer. Holds non-urgent bubbles and turns on GNOME Do Not Disturb, restoring it afterwards. |
| `glance` | Rest the cursor on him for CPU, RAM, GPU and VRAM (and optional crypto prices). He sweats when your machine is under load. |
| `pet` | Pet mode: he strolls, looks around, naps while you're away, and gets hungry (Feed and Play in the menu). Purely cosmetic. |
| `follow` | Hops to the screen you're working on. |
| `clipboard` | Right-click → **Explain clipboard**: reads the clipboard once, when clicked, into the Ask panel. |

He has two looks: `skin = "drawn"` (painted live) and `skin = "blender"` (pre-rendered frames, made by [`skins/blender/build_boxby.py`](skins/blender/build_boxby.py)).

## Install

### Linux

Requirements: Linux with X11 (GNOME tested), Python 3.11+, and the `libxcb-cursor0` system package that Qt needs.

```bash
git clone https://github.com/<you>/boxby.git ~/Projects/boxby
cd ~/Projects/boxby
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
bin/boxby
```

The first run writes a commented `~/.config/boxby/config.toml`. Edit it and restart Boxby.

To add him to your app grid, and optionally start him at login:

```bash
bin/boxby-install --autostart
```

`bin/boxby-install --remove` takes both entries away again.

### Windows

Requirements: Windows 10 or 11 and Python 3.11+ from python.org, with "Add to PATH" ticked.

```powershell
git clone https://github.com/<you>/boxby.git $HOME\boxby
cd $HOME\boxby
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m boxby --install
```

This adds **Boxby** and **Quit Boxby** to the Start menu. The shortcuts are written directly through the Windows shell; no PowerShell or other helper is started, and nothing is put in Startup. To start him at login, press Win+R, type `shell:startup` and copy the Boxby shortcut there. Start him from the Start menu. To pin him to the taskbar, right-click Boxby in Start and choose **Pin to taskbar** (Windows doesn't let programs do that themselves). `python -m boxby --uninstall` removes the shortcuts.

On Windows:

- **Talk key:** defaults to `<Ctrl><Alt>space`, because Win+Space switches keyboard layouts there.
- **Speech daemons:** reached over localhost TCP (`tcp://127.0.0.1:5761` for speech-to-text, `5762` for text-to-speech). Unix sockets aren't reliably available in Windows Python.
- **Microphone:** recording uses the Windows audio API, so nothing extra to install.
- **Focus:** can't switch Windows' Focus Assist, because there's no public API for it. Boxby still holds his own bubbles.
- **Measuring:** `--measure` reports private bytes instead of PSS, and skips the GPU check.
- **Config and tokens:** stored in `%APPDATA%\Boxby`. State (position, inbox, logs) is in `%LOCALAPPDATA%\Boxby`.
- **Logs:** started from the Start menu there is no console, so messages and errors go to `%LOCALAPPDATA%\Boxby\boxby.log`. Include it in bug reports.

Other commands:

| Command | What it does |
|---|---|
| `bin/boxby --measure 600` | Run Boxby and log his memory, CPU and GPU use for 10 minutes. |
| `python -m boxby --quit` | Quit a running Boxby. Starting him again while he runs makes him say hello. |
| `bin/boxby --render out.png --mood all` | Draw every mood to an image. |
| `bin/boxby-notify note MyBot "Render finished"` | Leave him a note from any script. |

Run the tests with:

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest discover -s tests
```

## Google Calendar and Gmail

Boxby uses your **own** Google OAuth client, so no third party is ever involved. It asks only for `calendar.readonly` and `gmail.metadata`, and refuses tokens with wider scopes.

1. In [Google Cloud Console](https://console.cloud.google.com), create a project and enable the **Google Calendar API** and the **Gmail API**.
2. Set up the OAuth consent screen (External). Add the two scopes above and add yourself as a test user.
3. Create an OAuth client of type **Desktop app**. Then do one of these:
   - download its JSON to `~/.config/boxby/client_secret.json`;
   - or run `bin/boxby --google-client` and paste the ID and secret. The secret is typed hidden and saved as a 0600 file.
4. Run `bin/boxby --google-login` and approve in your browser.
5. Set `enabled = true` under `[plugins.gcal]` and `[plugins.gmail]`.

While the consent screen is in *Testing*, Google expires the sign-in after 7 days. Publish it to *In production* to avoid re-signing in each week.

## Voice

Boxby records with `pw-record` (PipeWire) on Linux and the built-in audio API on Windows. He talks to two small daemons; any implementation works if it speaks these one-line JSON protocols.

Each address is a unix socket path or `tcp://127.0.0.1:PORT`; TCP is loopback-only.

| Daemon | Request | Reply |
|---|---|---|
| Speech-to-text (`stt_socket`) | `{"wav": "/path/clip.wav", "model": "small.en"}` | `{"ok": true, "text": "…"}` |
| Text-to-speech (`tts_socket`) | `{"text": "…", "voice": "af_heart", "lang": "a", "speed": 1.0}` | `{"ok": true, "wav": "/tmp/….wav"}` |

A faster-whisper server and a [Kokoro](https://github.com/hexgrad/kokoro) server each take a few dozen lines.

If `tts_start_cmd` is set, Boxby starts the text-to-speech daemon the first time he needs it and stops it after `tts_idle_min` quiet minutes. He only ever stops a daemon he started himself.

Pick a `talk_key` that your desktop doesn't already use. Boxby warns you if GNOME has a shortcut on it.

## Asking

Right-click Boxby → **Ask settings…** (or the gear on the Ask panel). The first question you ask opens it anyway, because Boxby won't guess where to send it.

- **On this computer (Ollama).** Boxby lists the models you have pulled; pick one. If Ollama isn't running, this option is greyed out and says why. Tick **Also offer an "Ask Claude" button** to keep a second, cloud button for the odd hard question.
- **In the cloud.** For a computer with no local models (a laptop, say). Pick **Claude** (needs the [Claude Code](https://claude.com/claude-code) command line, `claude`, installed and signed in once) or **Hermes**. The Ask button and the talk key then go straight to it. Boxby keeps no keys: the command uses its own sign-in.

Your choice is saved in Boxby's state file, so `config.toml` stays as you wrote it. Its `backend`, `model` and `cloud` lines are only the starting values.

## Privacy

- **Local first.** Config and tokens live in `~/.config/boxby/` (0700, files 0600). They are never printed, logged or committed.
- **You choose local or cloud.** Nothing goes to the cloud until you pick it in Ask settings. The local backend is Ollama on `127.0.0.1` only.
- **The cloud gets the question and nothing else.** Whether it's your main backend or the extra button, it gets only the question you typed or said, and only after a guard passes it. The guard refuses anything with:
  - IP or MAC addresses;
  - serial-like codes;
  - e-mail addresses;
  - internal host names;
  - any term in `work_terms`. Put your employer, clients and sites there.
- **Mail and calendar stay on screen.** Their content is never sent to an LLM.
- **Agent notes are display-only.** Boxby never runs or opens anything a note says.
- **Crypto prices are off by default.** When enabled, he fetches them from CoinGecko's public API, sending only coin ids. He has no wallet features of any kind.

## Agent hooks

Claude Code (`~/.claude/settings.json`):

```json
"hooks": {
  "Stop": [{"hooks": [{"type": "command", "command": "/path/to/boxby/bin/boxby-notify claude-stop"}]}],
  "Notification": [{"hooks": [{"type": "command", "command": "/path/to/boxby/bin/boxby-notify claude-notification"}]}]
}
```

On Windows the file is `%USERPROFILE%\.claude\settings.json`, and the script needs Python in front of it, because Windows ignores its `#!` line:

```json
"hooks": {
  "Stop": [{"hooks": [{"type": "command", "command": "C:\\path\\to\\boxby\\.venv\\Scripts\\python.exe C:\\path\\to\\boxby\\bin\\boxby-notify claude-stop"}]}],
  "Notification": [{"hooks": [{"type": "command", "command": "C:\\path\\to\\boxby\\.venv\\Scripts\\python.exe C:\\path\\to\\boxby\\bin\\boxby-notify claude-notification"}]}]
}
```

Codex (`~/.codex/config.toml`). If you already had a notify command, put it after `--`; it still runs, with the same input:

```toml
notify = ["/path/to/boxby/bin/boxby-notify", "codex", "--", "your", "old", "notify", "command"]
```

Notes carry only the agent's name, the project folder name and a short status, never prompts or answers.

## Licence

MIT, see [LICENSE](LICENSE).
