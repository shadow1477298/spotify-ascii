#!/usr/bin/env python3
"""Spotify ASCII album art with beat-reactive colors in the terminal."""

import os
import sys
import time
import json
import bisect
import random
import signal
import subprocess
import threading
import struct
import shutil
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

import requests
from PIL import Image
from rich.console import Console
from rich.text import Text
from rich.live import Live

from spotipy.oauth2 import SpotifyOAuth

# ---------- Config ----------
SCOPE = "user-read-currently-playing user-read-playback-state"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".spotify_cache.json")
CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")

ASCII_CHARS = " .'`\",:;Il!i><~+_-?][}{1)(|/tfjrxnuvczXYUJCLQ0OZmwqpdbkhao*#MW&8%B@$"
POLL_INTERVAL = 1.0          # seconds between Spotify polls
FRAME_INTERVAL = 1 / 15.0    # ~15 fps render
PULSE_DECAY = 0.18           # seconds for beat pulse to fade


def load_config():
    cfg = {}
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    cfg.setdefault("client_id", os.environ.get("SPOTIFY_CLIENT_ID", ""))
    cfg.setdefault("client_secret", os.environ.get("SPOTIFY_CLIENT_SECRET", ""))
    return cfg


def save_config(cfg):
    with open(CONFIG_PATH, "w") as f:
        json.dump(cfg, f, indent=2)


# ---------- OAuth ----------
class _CallbackHandler(BaseHTTPRequestHandler):
    code = None
    error = None

    def do_GET(self):
        qs = parse_qs(urlparse(self.path).query)
        _CallbackHandler.code = qs.get("code", [None])[0]
        _CallbackHandler.error = qs.get("error", [None])[0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<html><body><h2>Spotify auth complete. You can close this tab.</h2></body></html>")

    def log_message(self, *a):
        pass


def get_spotify_client():
    cfg = load_config()
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        print("Spotify credentials missing.")
        print("Create an app at https://developer.spotify.com/dashboard and set redirect URI to:")
        print("  " + REDIRECT_URI)
        cid = input("Enter SPOTIFY_CLIENT_ID: ").strip()
        csec = input("Enter SPOTIFY_CLIENT_SECRET: ").strip()
        cfg["client_id"] = cid
        cfg["client_secret"] = csec
        save_config(cfg)

    auth = SpotifyOAuth(
        client_id=cfg["client_id"],
        client_secret=cfg["client_secret"],
        redirect_uri=REDIRECT_URI,
        scope=SCOPE,
        cache_path=CACHE_PATH,
        open_browser=False,
    )

    token_info = auth.get_cached_token()
    if not token_info or not auth.validate_token(token_info):
        auth_url = auth.get_authorize_url()
        print("Open this URL in your browser to authorize:")
        print(auth_url)
        try:
            webbrowser.open(auth_url)
        except Exception:
            pass
        # start local server
        server = HTTPServer(("127.0.0.1", 8888), _CallbackHandler)
        _CallbackHandler.code = None
        _CallbackHandler.error = None
        while _CallbackHandler.code is None and _CallbackHandler.error is None:
            server.handle_request()
        server.server_close()
        if _CallbackHandler.error:
            raise RuntimeError("Auth error: " + _CallbackHandler.error)
        token_info = auth.get_access_token(_CallbackHandler.code)
        if not token_info:
            raise RuntimeError("Failed to get access token")

    import spotipy
    sp = spotipy.Spotify(auth_manager=auth)
    return sp, auth


# ---------- Image -> ASCII ----------
def image_to_ascii(img_bytes, cols, rows=None, pulse=1.0, glow=False):
    from io import BytesIO
    img = Image.open(BytesIO(img_bytes)).convert("RGB")
    w, h = img.size
    if rows is None:
        rows = int(h / w * cols * 0.5)
        if rows < 1:
            rows = 1
    img = img.resize((cols, rows), Image.LANCZOS)
    pixels = list(img.getdata())
    # contrast stretch luminance
    lums = [0.299*p[0]+0.587*p[1]+0.114*p[2] for p in pixels]
    lo, hi = min(lums), max(lums)
    if hi - lo < 10:
        lo, hi, rng = 0.0, 255.0, 255.0
    else:
        rng = hi - lo
    n = len(ASCII_CHARS) - 1
    lines = []
    for r in range(rows):
        row_chars = []
        for c in range(cols):
            idx = r * cols + c
            R, G, B = pixels[idx]
            lum = (lums[idx] - lo) / rng * 255.0
            # keep glyph shape stable; pulse affects color only
            char_idx = int((lum / 255.0) * n)
            char_idx = max(0, min(n, char_idx))
            ch = ASCII_CHARS[char_idx]
            f = pulse
            rr = min(255, int(R * f))
            gg = min(255, int(G * f))
            bb = min(255, int(B * f))
            if glow:
                # add white-ish glow
                rr = min(255, rr + 40)
                gg = min(255, gg + 40)
                bb = min(255, bb + 40)
            row_chars.append((ch, rr, gg, bb))
        lines.append(row_chars)
    return lines


def render_lines(lines):
    # build ANSI string
    out = []
    for row in lines:
        for ch, r, g, b in row:
            if ch == " ":
                out.append(" ")
            else:
                out.append(f"\x1b[38;2;{r};{g};{b}m{ch}\x1b[0m")
        out.append("\n")
    return "".join(out)


# ---------- Helpers ----------

def fit_art(img_bytes, tcols, trows, reserved=2):
    from io import BytesIO
    from PIL import Image
    img = Image.open(BytesIO(img_bytes))
    w, h = img.size
    max_cols = max(20, tcols - 2)
    max_rows = max(5, trows - reserved - 1)
    cols = min(max_cols, int(max_rows * w / (h * 0.5)))
    if cols < 20:
        cols = 20
    rows = int(h / w * cols * 0.5)
    if rows < 1:
        rows = 1
    return cols, rows


def extract_palette(img_bytes, k=6):
    from io import BytesIO
    from PIL import Image
    img = Image.open(BytesIO(img_bytes)).convert("RGB").resize((64, 64))
    try:
        q = img.quantize(colors=k, method=Image.Quantize.MEDIANCUT)
        pal = q.getpalette() or []
        colors = [(pal[i], pal[i+1], pal[i+2]) for i in range(0, min(len(pal), k*3), 3)]
    except Exception:
        colors = []
    if not colors:
        px = list(img.getdata())
        step = max(1, len(px)//k)
        colors = [px[i*step] for i in range(k)]
    out = []
    for c in colors:
        if all(x < 8 for x in c):
            continue
        out.append(c)
    return out or [(200, 200, 200)]


def trigger_splash(state, cols, rows):
    palette = state.get("palette") or [(200, 200, 200)]
    if state.get("splash_energy") is None or len(state["splash_energy"]) != rows or (rows>0 and len(state["splash_energy"][0]) != cols):
        energy = [[0.0]*cols for _ in range(rows)]
        color = [[None]*cols for _ in range(rows)]
    else:
        energy = [row[:] for row in state["splash_energy"]]
        color = [row[:] for row in state["splash_color"]]
    centers = [(rows//2, cols//2)]
    for _ in range(random.randint(4, 7)):
        centers.append((random.randrange(rows), random.randrange(cols)))
    for (cr, cc) in centers:
        col = random.choice(palette)
        radius = random.randint(4, max(5, int(cols*0.18)))
        for dr in range(-radius, radius+1):
            for dc in range(-radius, radius+1):
                r2, c2 = cr+dr, cc+dc
                if 0 <= r2 < rows and 0 <= c2 < cols:
                    dist = (dr*dr + dc*dc) ** 0.5
                    if dist <= radius:
                        e = (1.0 - dist/(radius+0.01)) * random.uniform(0.9, 1.0) * 1.75
                        if e > 1.0:
                            e = 1.0
                        if e > energy[r2][c2]:
                            energy[r2][c2] = e
                            color[r2][c2] = col
    state["splash_energy"] = energy
    state["splash_color"] = color


def propagate_splash(state, cols, rows):
    energy = state.get("splash_energy")
    color = state.get("splash_color")
    if energy is None:
        return
    newE = [[0.0]*cols for _ in range(rows)]
    newC = [[None]*cols for _ in range(rows)]
    for r in range(rows):
        for c in range(cols):
            e = energy[r][c]
            if e <= 0:
                continue
            e0 = e * 0.88
            if e0 > newE[r][c]:
                newE[r][c] = e0
                newC[r][c] = color[r][c]
            for dr, dc in ((1,0),(-1,0),(0,1),(0,-1),(1,1),(-1,-1),(1,-1),(-1,1)):
                nr, nc = r+dr, c+dc
                if 0 <= nr < rows and 0 <= nc < cols:
                    ne = e0 * 0.6
                    if ne > newE[nr][nc]:
                        newE[nr][nc] = ne
                        newC[nr][nc] = color[r][c]
    state["splash_energy"] = newE
    state["splash_color"] = newC


def apply_splash(lines, energy, color):
    if not energy or not lines:
        return lines
    rows = len(lines)
    cols = len(lines[0]) if rows else 0
    out = [ [cell for cell in row] for row in lines ]
    for r in range(rows):
        for c in range(cols):
            if r >= len(energy) or c >= len(energy[r]):
                continue
            e = energy[r][c]
            if e and e > 0.12:
                col = color[r][c]
                if col is None:
                    col = (255, 255, 255)
                f = 0.6 + 0.4 * e
                rr = min(255, int(col[0]*f))
                gg = min(255, int(col[1]*f))
                bb = min(255, int(col[2]*f))
                orig_ch = lines[r][c][0]
                # keep logo glyph stable; only splash color.
                # use block glyphs only in empty/background cells for liquid feel
                if orig_ch == " " and e > 0.35:
                    if e > 0.7:
                        ch = "█"
                    elif e > 0.45:
                        ch = "▓"
                    elif e > 0.25:
                        ch = "▒"
                    else:
                        ch = "░"
                else:
                    ch = orig_ch
                out[r][c] = (ch, rr, gg, bb)
    return out


# ---------- Lyrics ----------

def fetch_lyrics(artist, title):
    """Return list of (seconds, text) synced lyrics via LRCLIB."""
    try:
        r = requests.get("https://lrclib.net/api/get", params={"artist_name": artist, "track_name": title}, timeout=8)
        if r.status_code != 200:
            return []
        d = r.json()
        synced = d.get("syncedLyrics")
        if not synced:
            return []
        out = []
        for line in synced.splitlines():
            line = line.strip()
            if not line:
                continue
            # parse [mm:ss.xx]
            if line.startswith("[") and "]" in line:
                tag, text = line[1:].split("]", 1)
                text = text.strip()
                # tag like 00:35.66 or 00:35.66, maybe multiple tags
                # handle one tag
                parts = tag.strip().split(":")
                if len(parts) == 2:
                    try:
                        mm = float(parts[0])
                        ss = float(parts[1])
                        t = mm*60 + ss
                        out.append((t, text))
                    except ValueError:
                        pass
        out.sort(key=lambda x: x[0])
        return out
    except Exception:
        return []


def render_big_text(text, width):
    """Render text in big ASCII font via figlet. Returns list of lines."""
    if not text.strip():
        return []
    try:
        p = subprocess.run(
            ["figlet", "-w", str(max(20, width)), "-c", text],
            capture_output=True, text=True, timeout=5,
        )
        lines = p.stdout.splitlines()
        # trim trailing empty lines
        while lines and not lines[-1].strip():
            lines.pop()
        return lines
    except Exception:
        return [text]


# ---------- Audio capture (system audio) ----------

def find_monitor_source():
    try:
        out = subprocess.check_output(["pactl", "list", "sources", "short"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and ".monitor" in parts[1]:
            return parts[1]
    return None


def start_audio_capture(state, running):
    src = find_monitor_source()
    if not src:
        state["audio_capture_ok"] = False
        state["audio_capture_error"] = "no monitor source found"
        return False
    try:
        proc = subprocess.Popen(
            ["parec", "-d", src, "--format=s16le", "--rate=22050", "--channels=1"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        state["audio_capture_ok"] = False
        state["audio_capture_error"] = str(e)
        return False
    state["audio_capture_ok"] = True
    state["audio_capture_error"] = ""
    state["audio_beat_time"] = 0.0
    state["audio_rms"] = 0.0
    state["_parec"] = proc

    def worker():
        avg = 0.0
        last_beat = 0.0
        chunk = 2048  # bytes ~ 1024 frames
        while running.get("v", True):
            try:
                data = proc.stdout.read(chunk)
            except Exception:
                break
            if not data:
                break
            n = len(data) // 2
            if n == 0:
                continue
            try:
                vals = struct.unpack("<%dh" % n, data[:n*2])
            except struct.error:
                continue
            rms = (sum(v*v for v in vals) / n) ** 0.5 / 32768.0
            avg = avg * 0.96 + rms * 0.04
            now = time.time()
            threshold = max(0.008, avg * 1.3)
            if rms > threshold and (now - last_beat) > 0.2:
                state["audio_beat_time"] = now
                last_beat = now
                state["audio_beat_count"] = state.get("audio_beat_count", 0) + 1
            state["audio_rms"] = rms
            state["audio_avg"] = avg
        try:
            proc.terminate()
        except Exception:
            pass

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    state["_audio_thread"] = t
    return True


# ---------- Main ----------
def main():
    console = Console()
    sp, auth = get_spotify_client()

    # state
    state = {
        "track_id": None,
        "title": "",
        "artist": "",
        "album": "",
        "art_url": None,
        "art_bytes": None,
        "ascii_lines": None,
        "beats": [],          # list of start seconds
        "beat_conf": [],
        "audio_ok": False,
        "audio_error": "",
        "tempo": 0.0,
        "duration_ms": 0,
        "position_ms": 0,
        "position_base_time": time.time(),
        "is_playing": False,
        "last_poll": 0,
        "last_beat_time": 0,
        "pulse": 1.0,
        "splash_energy": None,
        "splash_color": None,
        "palette": [],
        "last_splash_beat": None,
        "last_splash_time": 0.0,
        "audio_capture_ok": False,
        "audio_capture_error": "",
        "audio_beat_time": 0.0,
        "audio_beat_count": 0,
        "audio_rms": 0.0,
        "audio_avg": 0.0,
        "last_splash_audio_beat": 0.0,
        "lyrics": [],
        "lyrics_track_id": None,
        "current_lyric": "",
        "rendered_lyric_lines": [],
        "rendered_lyric_text": "",
        "rendered_lyric_width": 0,
    }

    def poll():
        try:
            cur = sp.current_playback()
        except Exception as e:
            return False
        if not cur or not cur.get("item"):
            return False
        item = cur["item"]
        tid = item["id"]
        progress = cur.get("progress_ms") or 0
        is_playing = cur.get("is_playing", False)

        state["position_ms"] = progress
        state["position_base_time"] = time.time()
        state["is_playing"] = is_playing

        if tid != state["track_id"]:
            state["track_id"] = tid
            state["title"] = item["name"]
            state["artist"] = ", ".join(a["name"] for a in item["artists"])
            state["album"] = item["album"]["name"]
            images = item["album"]["images"]
            art_url = images[0]["url"] if images else None
            state["art_url"] = art_url
            state["ascii_lines"] = None
            state["splash_energy"] = None
            state["lyrics"] = []
            state["lyrics_track_id"] = None
            state["current_lyric"] = ""
            state["rendered_lyric_lines"] = []
            state["rendered_lyric_text"] = ""
            state["splash_color"] = None
            state["palette"] = []
            state["beats"] = []
            state["beat_conf"] = []
            state["audio_ok"] = False
            state["tempo"] = 0.0
            # fetch audio analysis
            try:
                analysis = sp.audio_analysis(tid)
                beats = analysis.get("beats", [])
                state["beats"] = [b["start"] for b in beats]
                state["beat_conf"] = [b.get("confidence", 1.0) for b in beats]
                state["audio_ok"] = True
                # tempo from analysis track
                t = analysis.get("track", {}).get("tempo")
                if t:
                    state["tempo"] = float(t)
            except Exception as e:
                state["beats"] = []
                state["audio_ok"] = False
                state["audio_error"] = str(e)
            # fallback: audio features tempo
            if not state["audio_ok"]:
                try:
                    af = sp.audio_features([tid])[0]
                    if af and af.get("tempo"):
                        state["tempo"] = float(af["tempo"])
                except Exception:
                    pass
            # fetch art bytes
            if art_url:
                try:
                    r = requests.get(art_url, timeout=10)
                    state["art_bytes"] = r.content
                    state["palette"] = extract_palette(r.content)
                except Exception:
                    state["art_bytes"] = None
                    state["palette"] = []
            # fetch lyrics
            try:
                lys = fetch_lyrics(state["artist"], state["title"])
                state["lyrics"] = lys
                state["lyrics_track_id"] = tid
            except Exception:
                state["lyrics"] = []
        return True

    # initial poll
    poll()

    cols, rows = shutil.get_terminal_size()
    if state.get("art_bytes"):
        art_cols, art_rows = fit_art(state["art_bytes"], cols, rows, 2)
    else:
        art_cols = min(cols - 2, 120)
        if art_cols < 20:
            art_cols = 20
        art_rows = max(5, rows - 3)

    running = {"v": True}

    start_audio_capture(state, running)

    def handle_sig(sig, frame):
        running["v"] = False

    signal.signal(signal.SIGINT, handle_sig)
    signal.signal(signal.SIGTERM, handle_sig)

    # Pre-render ascii if art available
    def ensure_ascii():
        if state["ascii_lines"] is None and state["art_bytes"]:
            lines = image_to_ascii(state["art_bytes"], art_cols, art_rows, 1.0)
            state["ascii_lines"] = lines

    with Live(console=console, refresh_per_second=15, screen=True) as live:
        while running["v"]:
            now = time.time()
            tcols, trows = shutil.get_terminal_size()
            splash_cols, splash_rows = tcols, trows
            if state.get("art_bytes"):
                new_art_cols, new_art_rows = fit_art(state["art_bytes"], tcols, trows, 2)
            else:
                new_art_cols = min(tcols - 2, 120)
                if new_art_cols < 20:
                    new_art_cols = 20
                new_art_rows = max(5, trows - 3)
            # only reflow art if terminal size changed noticeably
            if abs(new_art_cols - art_cols) > 2 or abs(new_art_rows - art_rows) > 2:
                art_cols = new_art_cols
                art_rows = new_art_rows
                state["ascii_lines"] = None
            if now - state["last_poll"] >= POLL_INTERVAL:
                poll()
                state["last_poll"] = now
                ensure_ascii()

            # compute current position
            if state.get("is_playing", True):
                pos_ms = state["position_ms"] + (now - state["position_base_time"]) * 1000.0
            else:
                pos_ms = state["position_ms"]
            pos_s = pos_ms / 1000.0

            # beat detection
            beats = state["beats"]
            confs = state["beat_conf"]
            pulse = 1.0
            glow = False
            if beats:
                i = bisect.bisect_right(beats, pos_s) - 1
                if i >= 0:
                    beat_start = beats[i]
                    dt = pos_s - beat_start
                    if dt < PULSE_DECAY:
                        t = dt / PULSE_DECAY
                        c = confs[i] if i < len(confs) else 1.0
                        pulse = 1.0 + 0.9 * c * (1.0 - t)
                        if pulse > 1.4:
                            glow = True
                        state["last_beat_time"] = beat_start
                    # trigger splash on new beat
                    if beat_start != state.get("last_splash_beat") and dt < 0.12:
                        trigger_splash(state, splash_cols, splash_rows)
                        state["last_splash_beat"] = beat_start
            elif state.get("audio_capture_ok"):
                abt = state.get("audio_beat_time", 0.0)
                if abt and (now - abt) < PULSE_DECAY:
                    dt = now - abt
                    t = dt / PULSE_DECAY
                    rms = state.get("audio_rms", 0.0)
                    intensity = min(1.0, rms * 4.0 + 0.25)
                    pulse = 1.0 + 1.0 * intensity * (1.0 - t)
                    if pulse > 1.3:
                        glow = True
                if abt and abt != state.get("last_splash_audio_beat", 0.0) and (now - abt) < 0.12:
                    trigger_splash(state, splash_cols, splash_rows)
                    state["last_splash_audio_beat"] = abt
            elif state["tempo"] and state["tempo"] > 0:
                # fallback: pulse at tempo (BPM)
                beat_period = 60.0 / state["tempo"]
                phase = (pos_s % beat_period) / beat_period
                if phase < 0.15:
                    pulse = 1.0 + 0.6 * (1.0 - phase / 0.15)
                    if pulse > 1.3:
                        glow = True
                if phase < 0.08 and (now - state.get("last_splash_time", 0.0)) > beat_period * 0.5:
                    trigger_splash(state, splash_cols, splash_rows)
                    state["last_splash_time"] = now

            splash_cols, splash_rows = tcols, trows
            # propagate splash (full screen)
            if state.get("splash_energy") is not None:
                if len(state["splash_energy"]) != splash_rows or (splash_rows>0 and len(state["splash_energy"][0]) != splash_cols):
                    state["splash_energy"] = None
                    state["splash_color"] = None
                else:
                    propagate_splash(state, splash_cols, splash_rows)

            # continuous energy injection from system audio (reacts to every beat/energy)
            if state.get("audio_capture_ok"):
                rms = state.get("audio_rms", 0.0)
                if rms > 0.005:
                    if state.get("splash_energy") is None:
                        state["splash_energy"] = [[0.0]*splash_cols for _ in range(splash_rows)]
                        state["splash_color"] = [[None]*splash_cols for _ in range(splash_rows)]
                    energy = state["splash_energy"]
                    color = state["splash_color"]
                    palette = state.get("palette") or [(200,200,200)]
                    inject = min(0.95, rms * 3.0 * 1.75)
                    cr, cc = splash_rows//2, splash_cols//2
                    points = [(cr, cc)]
                    for _ in range(6):
                        points.append((random.randrange(splash_rows), random.randrange(splash_cols)))
                    for (r, c) in points:
                        if 0 <= r < splash_rows and 0 <= c < splash_cols:
                            if inject > energy[r][c]:
                                energy[r][c] = max(energy[r][c], inject * random.uniform(0.7, 1.0))
                                color[r][c] = random.choice(palette)

            if state["art_bytes"]:
                lines = image_to_ascii(state["art_bytes"], art_cols, art_rows, pulse, glow)
                if state.get("splash_energy") is not None:
                    lines = apply_splash(lines, state["splash_energy"], state["splash_color"])
            else:
                lines = None

            # update current lyric
            lys = state.get("lyrics") or []
            cur_text = ""
            for (t, txt) in lys:
                if t <= pos_s:
                    cur_text = txt
                else:
                    break
            if cur_text != state.get("current_lyric", ""):
                state["current_lyric"] = cur_text
                state["rendered_lyric_lines"] = render_big_text(cur_text, tcols)
                state["rendered_lyric_text"] = cur_text

            # build full-screen splash grid (ASCII chars with colors)
            splash_ramp = " .:-=+*#%@"
            # ensure splash_energy sized to terminal
            if state.get("splash_energy") is None or len(state["splash_energy"]) != trows or (trows>0 and len(state["splash_energy"][0]) != tcols):
                state["splash_energy"] = [[0.0]*tcols for _ in range(trows)]
                state["splash_color"] = [[None]*tcols for _ in range(trows)]
            energy = state["splash_energy"]
            color = state["splash_color"]

            # render base grid
            grid = [[(" ", 0, 0, 0) for _ in range(tcols)] for _ in range(trows)]
            for r in range(trows):
                for c in range(tcols):
                    e = energy[r][c]
                    if e and e > 0.05:
                        col = color[r][c]
                        if col is None:
                            col = (200, 200, 200)
                        idx = int(e * (len(splash_ramp)-1))
                        idx = max(0, min(len(splash_ramp)-1, idx))
                        ch = splash_ramp[idx]
                        if ch == " ":
                            ch = "."
                        f = 0.5 + 0.5 * e
                        rr = min(255, int(col[0]*f))
                        gg = min(255, int(col[1]*f))
                        bb = min(255, int(col[2]*f))
                        grid[r][c] = (ch, rr, gg, bb)

            # overlay album art (stable glyphs), tinted by splash
            lyric_lines = state.get("rendered_lyric_lines") or []
            lyric_height = len(lyric_lines)
            if state.get("art_bytes"):
                lines = image_to_ascii(state["art_bytes"], art_cols, art_rows, pulse, glow)
                if lyric_height > 0:
                    art_top = lyric_height + 2
                else:
                    art_top = (trows - art_rows) // 2
                if art_top + art_rows > trows:
                    art_top = max(0, trows - art_rows)
                art_left = (tcols - art_cols) // 2
                for r in range(art_rows):
                    for c in range(art_cols):
                        tr, tc = art_top + r, art_left + c
                        if 0 <= tr < trows and 0 <= tc < tcols:
                            ch, rr, gg, bb = lines[r][c]
                            if ch == " ":
                                # keep splash visible in empty art cells
                                continue
                            # tint by splash energy
                            e = energy[tr][tc]
                            if e and e > 0.1 and color[tr][tc]:
                                sc = color[tr][tc]
                                blend = min(0.5, e * 0.5)
                                rr = min(255, int(rr*(1-blend) + sc[0]*blend))
                                gg = min(255, int(gg*(1-blend) + sc[1]*blend))
                                bb = min(255, int(bb*(1-blend) + sc[2]*blend))
                            grid[tr][tc] = (ch, rr, gg, bb)

            # overlay lyrics (big font) at top, centered
            lyric_lines = state.get("rendered_lyric_lines") or []
            if lyric_lines:
                # center block horizontally
                maxw = max(len(l) for l in lyric_lines)
                left = max(0, (tcols - maxw)//2)
                top = 0
                # color from palette or white
                pal = state.get("palette") or [(255,255,255)]
                lcolor = pal[0]
                for i, l in enumerate(lyric_lines):
                    r = top + i
                    if r >= trows:
                        break
                    for j, ch in enumerate(l):
                        c = left + j
                        if 0 <= c < tcols and ch != " ":
                            grid[r][c] = (ch, lcolor[0], lcolor[1], lcolor[2])

            # convert grid to ANSI string
            parts = []
            for row in grid:
                for ch, r, g, b in row:
                    if ch == " ":
                        parts.append(" ")
                    else:
                        parts.append(f"\x1b[38;2;{r};{g};{b}m{ch}\x1b[0m")
                parts.append("\n")
            frame = "".join(parts)
            text = Text.from_ansi(frame)

            live.update(text)
            time.sleep(FRAME_INTERVAL)

    # cleanup
    proc = state.get("_parec")
    if proc:
        try:
            proc.terminate()
        except Exception:
            pass
    console.print("\n[bold]stopped.[/bold]")


if __name__ == "__main__":
    main()
