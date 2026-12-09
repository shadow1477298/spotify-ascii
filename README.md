# Spotify ASCII Album Art 🎵

A terminal app that shows the **album cover** of the currently playing Spotify track as
**colored ASCII art**, with a **beat-reactive splash** that spreads across the whole
terminal, plus **synced lyrics** in large text.

![demo placeholder](https://img.shields.io/badge/terminal-ascii%20art-blue)

## Features

- 🎨 Colored ASCII album art (true color)
- 💥 Beat-reactive splash that spreads from the center like a visualizer
- 📝 Synced lyrics in large centered text (via LRCLIB)
- 🎧 Uses system audio (PulseAudio/PipeWire) for beat detection
- 🖥️ Adapts to terminal size

## Requirements

- Python 3.9+
- Spotify Premium/Free account + a Spotify app (Client ID/Secret)
- PulseAudio or PipeWire (for beat detection)
- `figlet` (for large lyrics text)
- A true-color terminal

## Setup

### 1. Create a Spotify app

1. Go to https://developer.spotify.com/dashboard and log in.
2. Click **Create app**.
   - App name: anything (e.g. "ASCII Art")
   - Redirect URI: `http://127.0.0.1:8888/callback` (must match exactly)
   - Check "Web API" under APIs used.
3. Open the app → **Settings** → copy **Client ID** and **Client Secret**.

### 2. Install dependencies

```bash
git clone https://github.com/<your-username>/spotify-ascii.git
cd spotify-ascii
./setup.sh   # creates .venv and installs deps
```

Or manually:
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

### 3. Install figlet

```bash
# Arch
sudo pacman -S figlet
# Debian/Ubuntu
sudo apt install figlet
# Fedora
sudo dnf install figlet
```

### 4. Run

```bash
./run.sh
```

On first run you'll be prompted for your **Client ID** and **Client Secret**
(saved to `config.json`, gitignored). A browser window opens for Spotify OAuth.
Play a track and watch the art react.

## Controls

- `Ctrl+C` to quit.

## Notes

- Beat reactivity captures system audio via the default sink's monitor source.
  Play music through your default output device.
- Spotify's audio-analysis endpoint is restricted for newer dev-mode apps, so
  beats come from system audio instead.
- Lyrics are fetched from LRCLIB (best-effort; not all tracks have synced lyrics).
- Colors are 24-bit ANSI (true color).

## Project structure

```
spotify_ascii.py   # main app
requirements.txt   # python deps
setup.sh / run.sh  # venv helpers
```

## Contributing

This project is maintained by **Shadow1477298**. Pull requests and issues welcome.

## License

MIT
EOF