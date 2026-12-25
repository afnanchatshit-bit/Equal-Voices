"""
Enchanted Class Notebook - server (runs on the Raspberry Pi).

Endpoints used by the website (static/index.html):
  POST /api/transcribe   multipart: file (webm chunk) + language   -> {"text": "..."}
  POST /api/tts          json: {text, language}                     -> audio/mpeg
  GET  /api/pico/live    ?after=N                                   -> {"next": N, "items": [...]}

Endpoint used by the Raspberry Pi Pico 2 W microphone:
  POST /api/pico/audio?lang=ar&final=0   raw body: 16-bit little-endian mono PCM, 16 kHz
  (final=1 means "this was the end of a phrase, transcribe now")

Endpoint used by the Pico 2 W speaker (Read aloud):
  GET  /api/pico/tts     -> audio/wav (16 kHz, 16-bit, mono) if Read aloud was pressed, otherwise 204
"""
import io
import json
import os
import tempfile
import time
import traceback
import urllib.request
import threading
import wave

import edge_tts
import numpy as np
from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# ---------------- Settings (override with environment variables) ----------------
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")      # tiny / base / small (small is better for Arabic)
PICO_SECONDS = float(os.getenv("PICO_SECONDS", "600"))     # transcribe Pico audio every N seconds
PICO_GAIN = float(os.getenv("PICO_GAIN", "1.0"))         # raise if the Pico mic is too quiet
PICO_RATE = 16000
PICO_SPEAKS = os.getenv("PICO_SPEAKS", "1") == "1"        # 1 = Read aloud also plays on the Pico speaker
HERE = os.path.dirname(os.path.abspath(__file__))


def _read_cloud_url() -> str:
    """Firebase Realtime Database URL: from the CLOUD_DB_URL variable, or from cloud_url.txt next to this file."""
    v = os.getenv("CLOUD_DB_URL", "")
    if not v.strip():
        path = os.path.join(HERE, "cloud_url.txt")
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig") as f:   # utf-8-sig also removes the hidden BOM mark Notepad may add
                v = f.read()
    return v.strip().strip('"').strip().rstrip("/")


CLOUD_DB_URL = _read_cloud_url()
CLOUD_DB_AUTH = os.getenv("CLOUD_DB_AUTH", "").strip()                # database secret/token (optional)

VOICES = {
    "ar": "ar-EG-SalmaNeural",
    "en": "en-US-AriaNeural",
    "fr": "fr-FR-DeniseNeural",
    "es": "es-ES-ElviraNeural",
    "de": "de-DE-KatjaNeural",
}

app = FastAPI(title="Enchanted Class Notebook")

# ---------------- Speech to text (Whisper) ----------------
_model = None
_model_lock = threading.Lock()


STT_DIR = os.getenv("STT_MODEL_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "whisper_model"))
HF_LANGS = {"ar": "arabic", "en": "english", "fr": "french", "es": "spanish", "de": "german"}
_hf = None


def _use_custom_stt() -> bool:
    return os.path.exists(os.path.join(STT_DIR, "model.safetensors"))


def decode_audio_file(path: str) -> "np.ndarray":
    """Decode any audio file (webm, wav, mp3...) to 16 kHz mono float32 using PyAV directly."""
    import av
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    parts = []

    def collect(frames):
        if frames is None:
            return
        if not isinstance(frames, (list, tuple)):
            frames = [frames]
        for f in frames:
            parts.append(f.to_ndarray().reshape(-1))

    with av.open(path) as container:
        stream = container.streams.audio[0]
        for frame in container.decode(stream):
            collect(resampler.resample(frame))
        collect(resampler.resample(None))
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts).astype(np.float32) / 32768.0


def _transcribe_custom(source, language: str) -> str:
    """Your own fine-tuned Whisper model, loaded from the whisper_model folder."""
    global _hf
    if _hf is None:
        from transformers import pipeline
        _hf = pipeline("automatic-speech-recognition", model=STT_DIR, device=-1)
    if isinstance(source, str):  # a file path (browser recording): decode to 16 kHz samples
        source = decode_audio_file(source)
    lang_name = HF_LANGS.get(language[:2] or "ar", "arabic")
    try:
        peak = float(np.abs(source).max()) if len(source) else 0.0
        print(f"[stt] audio={len(source)/16000:.1f}s peak={peak:.2f} language={lang_name}", flush=True)
    except Exception:
        pass
    out = _hf(
        {"raw": source, "sampling_rate": 16000},
        chunk_length_s=30,
        generate_kwargs={"language": lang_name, "task": "transcribe"},
    )
    text = out["text"].strip()
    try:
        print("[stt] text:", text, flush=True)
    except Exception:
        print("[stt] text: (could not print)", flush=True)
    return text


def transcribe(source, language: str = "") -> str:
    """source = file path or float32 numpy array (16 kHz mono)."""
    global _model
    with _model_lock:  # the Pi can only do one transcription at a time
        if _use_custom_stt():
            return _transcribe_custom(source, language)
        if _model is None:
            from faster_whisper import WhisperModel
            _model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
        segments, _ = _model.transcribe(
            source, language=(language or None), vad_filter=True, beam_size=1
        )
        return " ".join(s.text.strip() for s in segments).strip()


@app.post("/api/transcribe")
def api_transcribe(file: UploadFile = File(...), language: str = Form("")):
    suffix = os.path.splitext(file.filename or "")[1] or ".webm"
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(file.file.read())
        path = tmp.name
    try:
        text = transcribe(path, language[:2])
    except Exception as e:
        traceback.print_exc()
        raise HTTPException(500, f"transcribe failed: {type(e).__name__}: {e}")
    finally:
        os.unlink(path)
    return {"text": text}


# ---------------- Text to speech ----------------
class TTSBody(BaseModel):
    text: str
    language: str = "en"


@app.post("/api/tts")
async def api_tts(body: TTSBody, background: BackgroundTasks):
    voice = VOICES.get(body.language[:2], VOICES["en"])
    audio = b""
    try:
        async for chunk in edge_tts.Communicate(body.text, voice).stream():
            if chunk["type"] == "audio":
                audio += chunk["data"]
    except Exception as e:
        raise HTTPException(502, f"TTS failed: {e}")
    if PICO_SPEAKS and audio:
        background.add_task(queue_for_pico, audio)   # also send it to the Pico speaker
    return Response(content=audio, media_type="audio/mpeg")


# ---------------- Cloud (Firebase Realtime Database, plain REST) ----------------
cloud_status = {"last": "never"}


def cloud_enabled() -> bool:
    return CLOUD_DB_URL.startswith("http")


def _cloud_post(path: str, payload: dict):
    url = f"{CLOUD_DB_URL}/{path}.json" + (f"?auth={CLOUD_DB_AUTH}" if CLOUD_DB_AUTH else "")
    data = json.dumps({**payload, "ts": int(time.time() * 1000)}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8"))


def cloud_push(path: str, payload: dict):
    """Send data to the cloud in the background. Never raises: the lesson must work even if the internet is down."""
    if not cloud_enabled():
        return
    try:
        _cloud_post(path, payload)
        cloud_status["last"] = "ok at " + time.strftime("%H:%M:%S")
    except Exception as e:
        cloud_status["last"] = f"error: {e}"
        print("[cloud] push failed:", e, flush=True)


class SessionBody(BaseModel):
    title: str = ""
    text: str
    language: str = ""


@app.post("/api/cloud/session")
def cloud_session(body: SessionBody, background: BackgroundTasks):
    if not cloud_enabled():
        return {"ok": False, "reason": "cloud not configured"}
    background.add_task(cloud_push, "sessions", {"title": body.title, "text": body.text, "language": body.language})
    return {"ok": True}


@app.get("/api/cloud/test")
def cloud_test():
    if not cloud_enabled():
        return {"ok": False, "reason": "cloud URL not found. Create a file named cloud_url.txt in this folder and restart the server", "folder": HERE}
    try:
        return {"ok": True, "response": _cloud_post("test", {"hello": "Enchanted Class Notebook"})}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ---------------- Pico microphone ----------------
pico_items: list[str] = []
pico_buf = bytearray()
pico_lock = threading.Lock()


def process_pico(pcm: bytes, lang: str):
    audio = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    audio = np.clip(audio * PICO_GAIN, -1.0, 1.0)
    try:
        text = transcribe(audio, lang[:2])
    except Exception:
        traceback.print_exc()
        return
    if text:
        with pico_lock:
            pico_items.append(text)
        threading.Thread(target=cloud_push, args=("transcripts", {"text": text, "source": "pico", "lang": lang}), daemon=True).start()


@app.post("/api/pico/audio")
async def pico_audio(request: Request, background: BackgroundTasks, lang: str = "ar", final: int = 0):
    data = await request.body()
    chunk = None
    with pico_lock:
        pico_buf.extend(data[: len(data) // 2 * 2])  # keep whole 16-bit samples only
        if final or len(pico_buf) >= PICO_RATE * 2 * PICO_SECONDS:
            chunk = bytes(pico_buf)
            pico_buf.clear()
    if chunk:
        background.add_task(process_pico, chunk, lang)
    return {"ok": True}


# ---------------- Pico speaker (Read aloud -> MAX98357A) ----------------
pico_tts_queue: list[bytes] = []


def mp3_to_wav16k(mp3: bytes) -> bytes:
    """Convert the TTS mp3 to a 16 kHz, 16-bit, mono WAV (what the Pico plays)."""
    import av
    resampler = av.AudioResampler(format="s16", layout="mono", rate=PICO_RATE)
    parts = []

    def collect(frames):
        if frames is None:
            return
        if not isinstance(frames, (list, tuple)):
            frames = [frames]
        for f in frames:
            parts.append(f.to_ndarray().reshape(-1))

    with av.open(io.BytesIO(mp3)) as container:
        stream = container.streams.audio[0]
        for frame in container.decode(stream):
            collect(resampler.resample(frame))
        collect(resampler.resample(None))
    pcm = np.concatenate(parts).astype("<i2").tobytes() if parts else b""
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(PICO_RATE)
        w.writeframes(pcm)
    return out.getvalue()


def queue_for_pico(mp3: bytes):
    try:
        wav = mp3_to_wav16k(mp3)
    except Exception:
        traceback.print_exc()
        return
    with pico_lock:
        pico_tts_queue.append(wav)
        del pico_tts_queue[:-3]          # keep only the 3 newest


@app.get("/api/pico/tts")
def pico_tts():
    with pico_lock:
        wav = pico_tts_queue.pop(0) if pico_tts_queue else None
    if wav is None:
        return Response(status_code=204)
    return Response(content=wav, media_type="audio/wav")


# ---------------- Start / Stop recording (controlled from the website) ----------------
pico_state = {"recording": False}


@app.get("/api/pico/state")
def pico_get_state():
    return {"recording": pico_state["recording"]}


@app.post("/api/pico/control")
def pico_control(cmd: str):
    """cmd=start -> the Pico starts recording. cmd=stop -> the Pico sends the rest and the server transcribes."""
    pico_state["recording"] = (cmd == "start")
    return {"recording": pico_state["recording"]}


CONTROL_HTML = r"""<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>تحكم التسجيل</title>
<style>
body{font-family:system-ui,sans-serif;max-width:640px;margin:2rem auto;padding:0 1rem}
button{font-size:1.2rem;padding:.7rem 1.4rem;margin:.3rem;border:0;border-radius:10px;cursor:pointer;color:#fff}
#start{background:#2e9e5b}#stop{background:#d64545}
#st{margin:1rem 0;font-weight:600}
#out{white-space:pre-wrap;border:1px solid #8886;border-radius:10px;padding:1rem;min-height:8rem}
</style></head><body>
<h2>التسجيل من البيكو</h2>
<button id="start">ابدأ التسجيل</button>
<button id="stop">إيقاف وإرسال</button>
<div id="st">الحالة: واقف</div>
<div id="out"></div>
<script>
let after = 0;
function show(on){ document.getElementById('st').textContent = 'الحالة: ' + (on ? 'بيسجل...' : 'واقف (بيتحول لنص)'); }
async function call(c){
  const r = await fetch('/api/pico/control?cmd=' + c, {method: 'POST'});
  const j = await r.json();
  show(j.recording);
}
document.getElementById('start').onclick = () => call('start');
document.getElementById('stop').onclick = () => call('stop');
async function tick(){
  try{
    const r = await fetch('/api/pico/live?after=' + after);
    const j = await r.json();
    if(j.items.length){
      const o = document.getElementById('out');
      o.textContent += (o.textContent ? '\n' : '') + j.items.join('\n');
    }
    after = j.next;
  }catch(e){}
}
setInterval(tick, 1000);
</script></body></html>"""


@app.get("/control")
def control_page():
    return HTMLResponse(CONTROL_HTML)


@app.get("/api/pico/live")
def pico_live(after: int = 0):
    with pico_lock:
        return {"next": len(pico_items), "items": pico_items[after:]}


@app.get("/api/health")
def health():
    return {"ok": True, "custom_stt": _use_custom_stt(), "whisper": WHISPER_MODEL, "cloud": cloud_enabled(), "cloud_last": cloud_status["last"]}


# Website (must be last)
app.mount("/", StaticFiles(directory=os.path.join(os.path.dirname(__file__), "static"), html=True), name="static")
