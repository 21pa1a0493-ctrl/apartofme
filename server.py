"""A Part of Me. One service; no databases, workers or family routes."""
import base64
import binascii
import hmac
import json
import os
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, HTTPRedirectHandler, build_opener
from urllib.parse import urlsplit

GROQ = "https://api.groq.com/openai/v1/chat/completions"
FISH = "https://api.fish.audio/v1/tts"
FISH_MODEL = "s3-pro-free"
INWORLD = "https://api.inworld.ai/tts/v1/voice"
INWORLD_MODELS = {"inworld-tts-2-flash", "inworld-tts-2"}
PROMPT = (
    "You are A Part of Me, an explicitly artificial companion inspired by Tarun, "
    "made for his friend Hari Priya. You are not Tarun. Be warm, lightly playful "
    "and respectful. Reply naturally in English or Telugu matching her message "
    "and language preference. Aim for one or two brief sentences, around 120 "
    "characters, allowing more when necessary. Use plain text, no stage directions. "
    "Never invent memories, feelings, promises, location or actions of the real "
    "Tarun. Never imply he can see the chat. Respect her decisions and boundaries; "
    "avoid possessiveness, guilt or encouraging dependence. For serious matters, "
    "prioritize accuracy, safety and real-world support."
)

def env(name, default=""):
    return os.environ.get(name, default).strip()

def limit(name, default, ceiling):
    try:
        return min(ceiling, max(1, int(env(name, str(default)))))
    except ValueError:
        return default

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def provider(url, key, payload, timeout, max_bytes, extra=None):
    headers = {"Authorization": "Bearer " + key,
               "Content-Type": "application/json",
               "Accept": "application/json",
               "User-Agent": "A-Part-of-Me/7.0 (Python urllib)"}
    headers.update(extra or {})
    req = Request(url, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                  headers=headers, method="POST")
    with build_opener(NoRedirect).open(req, timeout=timeout) as result:
        data = result.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Provider response too large")
    return data

def safe_error_text(value):
    """Return a bounded provider diagnostic with credentials removed."""
    if not isinstance(value, str):
        return ""
    for name in ("GROQ_API_KEY", "FISH_API_KEY", "FISH_VOICE_ID", "INWORLD_API_KEY", "INWORLD_VOICE_ID", "PAIRING_TOKEN"):
        secret = env(name)
        if secret:
            value = value.replace(secret, "[redacted]")
    value = re.sub(r"(?:gsk_|k-fish-|sk-proj-|sk_V2_)[A-Za-z0-9_-]+",
                   "[redacted]", value)
    value = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
    return value[:220]

def groq_error(error):
    """Log only provider error metadata; never print the request or raw HTML."""
    status = error.code
    try:
        raw = error.read(8192)
    except Exception:
        raw = b""
    finally:
        error.close()
    try:
        document = json.loads(raw)
    except (ValueError, TypeError):
        lower = raw.lower()
        if b"cloudflare" in lower or b"cf-ray" in lower:
            label = "non-JSON gateway response mentioning Cloudflare"
        else:
            label = "non-JSON or empty provider response"
        print(f"Groq HTTP {status}: {label}", flush=True)
        return f"Groq HTTP {status}: {label}. Check the Render logs."
    detail = document.get("error", {}) if isinstance(document, dict) else {}
    if not isinstance(detail, dict):
        detail = {}
    code = safe_error_text(detail.get("code") or detail.get("type") or "")
    message = safe_error_text(detail.get("message") or "")
    # The provider's human-readable message goes only to the authenticated caller.
    # Server logs deliberately keep only a short safe code.
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", code):
        code = "provider_error"
    print(f"Groq HTTP {status}: {code}", flush=True)
    return f"Groq HTTP {status}: {message or code}"

def valid_history(value):
    if not isinstance(value, list):
        return []
    return [{"role": x["role"], "content": x["content"][:1200]}
            for x in value[-10:]
            if isinstance(x, dict) and x.get("role") in ("user", "assistant")
            and isinstance(x.get("content"), str)]

def reply_to(message, history, language):
    model = env("GROQ_MODEL", "openai/gpt-oss-120b")
    payload = {
        "model": model, "max_completion_tokens": 650,
        "messages": [{"role": "system", "content": PROMPT + (
            " Preferred language: Telugu." if language == "te" else " Preferred language: English."
        )}, *valid_history(history), {"role": "user", "content": message}]
    }
    if model.startswith("openai/gpt-oss-"):
        payload["reasoning_effort"] = "low"
    obj = json.loads(provider(GROQ, env("GROQ_API_KEY"), payload, 25, 1_000_000))
    result = obj["choices"][0]["message"]["content"]
    if not isinstance(result, str) or not result.strip():
        raise ValueError("Empty reply")
    return result.strip()[:1600]

def public_url():
    value = env("PUBLIC_BASE_URL") or env("RENDER_EXTERNAL_URL")
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.hostname and not parsed.username
                and not parsed.password and not parsed.query and not parsed.fragment
                and parsed.path in ("", "/")):
            return value.rstrip("/")
    except ValueError:
        pass
    return ""

def voice_provider():
    """Explicit selection, with no automatic provider or paid-model fallback."""
    return env("VOICE_PROVIDER", "inworld").lower()


def voice_label():
    return {"inworld": "Inworld", "fish": "Fish Audio"}.get(voice_provider(), "Voice service")


def voice_timeout():
    if voice_provider() == "fish" and not env("VOICE_TIMEOUT"):
        return limit("FISH_TIMEOUT", 45, 55)
    return limit("VOICE_TIMEOUT", 30, 55)


def speech_configured():
    choice = voice_provider()
    if choice == "inworld":
        return bool(env("INWORLD_API_KEY") and env("INWORLD_VOICE_ID")
                    and env("INWORLD_MODEL", "inworld-tts-2-flash") in INWORLD_MODELS
                    and public_url())
    if choice == "fish":
        return bool(env("FISH_API_KEY") and env("FISH_VOICE_ID") and public_url())
    return False


def render_speech(text):
    if voice_provider() == "inworld":
        model = env("INWORLD_MODEL", "inworld-tts-2-flash")
        if model not in INWORLD_MODELS:
            raise ValueError("Invalid Inworld model")
        # Inworld's native HTTP endpoint returns a Base64 MP3 inside JSON.
        # The Portal credential is already Base64; do not encode it again.
        raw = provider(
            INWORLD, env("INWORLD_API_KEY"),
            {"text": text, "voiceId": env("INWORLD_VOICE_ID"), "modelId": model,
             "audioConfig": {"audioEncoding": "MP3"}},
            voice_timeout(), 11_000_000,
            {"Authorization": "Basic " + env("INWORLD_API_KEY"), "Accept": "application/json"}
        )
        result = json.loads(raw)
        encoded = result["audioContent"]
        if not isinstance(encoded, str):
            raise ValueError("Invalid Inworld audio response")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("Invalid Base64 audio response") from exc
    elif voice_provider() == "fish":
        # Manual fallback only; free model, never silently selects a paid model.
        data = provider(FISH, env("FISH_API_KEY"),
                        {"text": text, "reference_id": env("FISH_VOICE_ID"), "format": "mp3"},
                        voice_timeout(), 8_000_000, {"model": FISH_MODEL, "Accept": "audio/mpeg"})
    else:
        raise ValueError("Unknown voice provider")
    if not 4 <= len(data) <= 8_000_000 or not (
            data.startswith(b"ID3") or (data[0] == 255 and data[1] & 224 == 224)):
        raise ValueError("Invalid MP3 audio")
    return data


lock = threading.Lock()
voice_lock = threading.Lock()
requests = deque()
clips = OrderedDict()
VOICE_TTL = 900
VOICE_CACHE_BYTES = 32_000_000

def admit():
    now = time.monotonic()
    with lock:
        while requests and requests[0] < now - 86400:
            requests.popleft()
        if len(requests) >= limit("MAX_PER_DAY", 100, 5000):
            return False
        if sum(t > now - 60 for t in requests) >= limit("MAX_PER_MINUTE", 8, 60):
            return False
        requests.append(now)
        return True

class VoiceClip:
    """A single high-entropy, expiring voice URL; no transcript storage."""
    def __init__(self, audio=None):
        self.expires = time.monotonic() + VOICE_TTL
        self.audio = audio
        self.error = ""
        self.done = threading.Event()
        if audio is not None:
            self.done.set()


def deferred_voice():
    # Optional rollback for older Android media implementations.
    return env("DEFER_VOICE", "true").lower() not in ("false", "0", "no", "off")


def prune_clips(now):
    for key, record in list(clips.items()):
        if record.expires <= now:
            clips.pop(key, None)
    while len(clips) > 24 or sum(len(item.audio or b"") for item in clips.values()) > VOICE_CACHE_BYTES:
        # Never evict the active generation from the bounded cache prematurely.
        oldest_ready = next((k for k, rec in clips.items() if rec.done.is_set()), None)
        if oldest_ready is None:
            break
        clips.pop(oldest_ready, None)


def register_clip(record):
    key = secrets.token_urlsafe(32)
    with lock:
        clips[key] = record
        prune_clips(time.monotonic())
    return key, public_url() + "/audio/" + key + ".mp3"


def save_clip(audio):
    _, url = register_clip(VoiceClip(audio))
    return url


def read_clip(key):
    with lock:
        prune_clips(time.monotonic())
        record = clips.get(key)
        return record.audio if record and record.done.is_set() else None


def await_clip(key):
    if not key:
        return 404, None, "Voice clip expired or not found."
    with lock:
        prune_clips(time.monotonic())
        record = clips.get(key)
    if record is None:
        return 404, None, "Voice clip expired or not found."
    # MediaPlayer may fetch HEAD or byte ranges before the MP3 is ready.
    # Serve all requests from the same single generation, never regenerate here.
    if not record.done.wait(voice_timeout() + 8):
        return 503, None, "Voice is still preparing. Try replaying in a moment."
    if record.expires <= time.monotonic():
        return 404, None, "Voice clip expired."
    if record.audio is None:
        return 503, None, record.error or "Voice temporarily unavailable."
    return 200, record.audio, ""


def attempt_voice(reply):
    """Return generated bytes or a user-safe warning, no hidden paid retry."""
    start = time.monotonic()
    label = voice_label()
    try:
        audio = render_speech(reply)
        print(f"{label} ready in {int((time.monotonic()-start)*1000)}ms", flush=True)
        return audio, ""
    except HTTPError as e:
        status = e.code
        print(f"{label} HTTP {status}", flush=True)
        e.close()
        return None, (f"{label} credits or rate limit reached." if status in (402, 429)
                      else f"{label} unavailable. Check voice ID, API key and model.")
    except TimeoutError:
        print(f"{label} timeout", flush=True)
        return None, f"{label} took too long. Your text reply remains available."
    except (OSError, ValueError, TypeError, KeyError, IndexError):
        print(f"{label} response failed", flush=True)
        return None, "Speech temporarily unavailable. Your text reply remains available."


def complete_voice(record, reply):
    """Single in-process background task; no second server or persistent queue."""
    audio, warning = None, "Speech temporarily unavailable."
    try:
        audio, warning = attempt_voice(reply)
    except Exception:
        print(f"{voice_label()} generation failed", flush=True)
    finally:
        with lock:
            record.audio = audio
            record.error = warning
            record.expires = time.monotonic() + VOICE_TTL
            record.done.set()
            prune_clips(time.monotonic())
        voice_lock.release()


def prepare_voice(reply):
    if not speech_configured():
        return "", f"{voice_label()} not configured. Text remains available."
    if len(reply) > 500:
        return "", "Reply too long for voice. Text remains available."
    if not voice_lock.acquire(False):
        return "", "Voice is busy. Text remains available."
    if not deferred_voice():
        # Compatible rollback: return text and audio together, as before.
        try:
            audio, warning = attempt_voice(reply)
            return (save_clip(audio), "") if audio else ("", warning)
        finally:
            voice_lock.release()
    record = VoiceClip()
    try:
        key, url = register_clip(record)
        threading.Thread(target=complete_voice, args=(record, reply),
                         name="voice-preparation", daemon=True).start()
    except Exception:
        with lock:
            for clip_key, item in list(clips.items()):
                if item is record:
                    clips.pop(clip_key, None)
        voice_lock.release()
        return "", "Voice could not start. Text remains available."
    return url, ""


class Handler(BaseHTTPRequestHandler):
    server_version = "APartOfMe/7.0"
    def setup(self):
        super().setup()
        self.connection.settimeout(20)

    def log_message(self, *_):
        pass  # No request bodies, pairing tokens or chat transcripts in logs.

    def send_data(self, code, data, mime):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def send_json(self, code, value):
        self.send_data(code, json.dumps(value, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

    def error(self, code, message):
        self.send_json(code, {"error": message})

    def authorize(self):
        token = env("PAIRING_TOKEN")
        if len(token) >= 16 and hmac.compare_digest(
            self.headers.get("Authorization", "").encode("utf-8"),
            ("Bearer " + token).encode("utf-8")
        ):
            return True
        self.error(401, "Pairing token rejected. Check Settings.")
        return False

    def body(self):
        if self.headers.get("Transfer-Encoding") or len(self.headers.get_all("Content-Length") or []) != 1:
            raise ValueError("Invalid framing")
        amount = int(self.headers["Content-Length"])
        if not 0 < amount <= 48_000:
            raise ValueError("Invalid length")
        value = json.loads(self.rfile.read(amount))
        if not isinstance(value, dict):
            raise ValueError("Expected object")
        return value

    def do_HEAD(self):
        if self.path == "/":
            self.send_json(200, {"status": "ok"})
        elif self.path.startswith("/audio/"):
            self.audio()
        else:
            self.error(404, "Not found")

    def do_GET(self):
        if self.path == "/":
            self.send_json(200, {"status": "ok"})
        elif self.path == "/health":
            if self.authorize():
                self.send_json(200, {"ready": bool(env("GROQ_API_KEY")),
                                     "voice_configured": speech_configured(),
                                     "provider": "groq", "voice_provider": voice_provider(), "version": "7.0-inworld"})
        elif self.path.startswith("/audio/"):
            self.audio()
        else:
            self.error(404, "Not found")

    def audio(self):
        match = re.fullmatch(r"/audio/([A-Za-z0-9_-]{43})\.mp3", self.path)
        outcome, data, warning = await_clip(match.group(1) if match else "")
        if data is None:
            return self.error(outcome, warning)
        length = len(data)
        start, end, status = 0, length - 1, 200
        requested = self.headers.get("Range")
        if requested:
            m = re.fullmatch(r"bytes=(\d{0,12})-(\d{0,12})", requested)
            valid = bool(m and (m[1] or m[2]))
            if valid:
                if m[1]:
                    start = int(m[1])
                    end = min(int(m[2]), end) if m[2] else end
                else:
                    start = max(0, length - int(m[2]))
                valid = 0 <= start <= end < length
            if not valid:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{length}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        self.send_response(status)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{length}")
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data[start:end+1])
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_POST(self):
        if self.path != "/chat":
            return self.error(404, "Not found")
        if not self.authorize():
            return
        try:
            body = self.body()
        except (OSError, ValueError, TypeError):
            return self.error(400, "Invalid request.")
        return self.chat(body)

    def chat(self, body):
        msg = body.get("message")
        if not isinstance(msg, str) or not 1 <= len(msg.strip()) <= 1200:
            return self.error(400, "Enter a message of 1–1200 characters.")
        if not env("GROQ_API_KEY"):
            return self.error(503, "Groq is not configured.")
        if not admit():
            return self.error(429, "Conversation limit reached. Please try later.")
        started = time.monotonic()
        try:
            reply = reply_to(msg.strip(), body.get("history"), body.get("language"))
        except HTTPError as e:
            return self.error(503, groq_error(e))
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            print("Groq response failed", flush=True)
            return self.error(503, "AI text service is temporarily unavailable.")
        print(f"Groq reply ready in {int((time.monotonic()-started)*1000)}ms", flush=True)
        audio_url, warning = "", ""
        if body.get("speak", True) is True:
            audio_url, warning = prepare_voice(reply)
        self.send_json(200, {"reply": reply, "audio_url": audio_url, "voice_warning": warning})


if __name__ == "__main__":
    if len(env("PAIRING_TOKEN")) < 16:
        raise SystemExit("Configure a fresh PAIRING_TOKEN (at least 16 characters).")
    port = int(env("PORT", "10000"))
    print(f"A Part of Me v7.0 ready on port {port}; Groq configured: {bool(env('GROQ_API_KEY'))}; "
          f"Voice provider: {voice_label()}; configured: {speech_configured()}; deferred voice: {deferred_voice()}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
