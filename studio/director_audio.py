"""Read-only soundtrack evidence for the episode Director."""
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import unicodedata
import wave

import requests

from . import jobs, store
from .comfy import Comfy

_LOCK = threading.Lock()
_INTENT = re.compile(r"\b(lyrics?|soundtrack|lip[ -]?sync(?:ing)?|singing|sung|vocals?|song|music|transcrib\w*)\b"
                     r"|متن آهنگ|زمان‌بندی|لب‌خوانی|ترانه|آهنگ|sangtekst|lydspor|leppesynk", re.I)
_TIMING = re.compile(r"\b(timestamp\w*|timing|occurrence\w*|word\w*|when|seconds?|exact|locate|find|where|listen|transcrib\w*)\b"
                     r"|زمان|کلمه|ثانیه|پیدا|tidspunkt|tidskod|sekund|ordet", re.I)
_FOLLOW_UP = re.compile(r"^(yes|ok(?:ay)?|go ahead|do it|try again|please|continue)[.!\s]*$", re.I)
_QUOTED = re.compile(r'[«“"]([^»”"\n]{1,110})[»”"]')


def _sources(ep):
    film = ep.get("film") or {}
    cut = (film.get("cut") or {}).get("music") or {}
    primary = [cut.get("file"), (ep.get("music") or {}).get("file"),
               (film.get("music") or {}).get("file"), ((ep.get("timeline") or {}).get("music") or {}).get("file")]
    library = [*(film.get("music_library") or []), *(ep.get("audio_assets") or [])]
    return list(dict.fromkeys(x for x in primary if x)), list(dict.fromkeys(x for x in primary + library if x))


def _word_key(word):
    word = unicodedata.normalize("NFKC", word).casefold().translate(str.maketrans("يك", "یک"))
    return "".join(char for char in word if char.isalnum())


def _words(data):
    result = []
    for item in data.get("words") or []:
        word = str(item.get("word") or "").strip()
        try:
            start, end = float(item["start"]), float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if _word_key(word) and math.isfinite(end) and 0 <= start < end:
            result.append([round(start, 2), round(end, 2), word])
    return sorted(result, key=lambda item: item[0])


def _matches(words, query):
    keys = [key for word in query.split() if (key := _word_key(word))]
    if not keys:
        return []
    count = len(keys)
    word_keys = [_word_key(item[2]) for item in words]
    return [(words[i][0], words[i + count - 1][1]) for i, key in enumerate(word_keys)
            if key == keys[0] and word_keys[i:i + count] == keys
            and all(words[j][0] - words[j - 1][1] <= 1 for j in range(i + 1, i + count))]


def _times(matches):
    return ", ".join(f"{start:.2f}–{end:.2f}" for start, end in matches[:100]) or "none"


def _transcribe(host, path, language=""):
    with open(path, "rb") as audio:
        response = requests.post(host + "/v1/audio/transcriptions", timeout=120,
                                 files={"file": ("soundtrack.wav", audio, "audio/wav")},
                                 data={"model": "whisper-1", "response_format": "verbose_json", "language": language,
                                       "timestamp_granularities[]": "word"})
    response.raise_for_status()
    data = response.json()
    return _words(data), data.get("language") or ""


def _vocal_words(host, path, work, language):
    """Analyze short overlapping windows so the recognizer doesn't skip long runs of singing."""
    found = []
    chunk = os.path.join(work, "vocals_window.wav")
    with wave.open(path, "rb") as source:
        rate = source.getframerate()
        for offset in range(0, source.getnframes(), 8 * rate):
            source.setpos(offset)
            frames = source.readframes(10 * rate)
            with wave.open(chunk, "wb") as out:
                out.setparams(source.getparams())
                out.writeframes(frames)
            words, _ = _transcribe(host, chunk, language)
            for start, end, word in words:
                start, end = round(start + offset / rate, 2), round(end + offset / rate, 2)
                if any(_word_key(word) == _word_key(old) and start < b and a < end for a, b, old in found[-30:]):
                    continue
                found.append([start, end, word])
            if offset + 10 * rate >= source.getnframes():
                break
    return sorted(found, key=lambda item: item[0])


def _analyze(s, sid, eid, source):
    host = str((s.get("voices") or {}).get("host") or "").rstrip("/")
    if not host:
        raise ValueError("VoiceStudio is not configured")
    path = store.abs_media(source)
    stat = os.stat(path)
    key = hashlib.sha256(f"v2:{source}:{stat.st_size}:{stat.st_mtime_ns}:{host}".encode()).hexdigest()
    cache = os.path.join(store.ep_dir(sid, eid), "out", "director_audio", f"{key}.json")
    with _LOCK:
        cached = store._read(cache)
        if cached is not None:
            return cached
        with tempfile.TemporaryDirectory(prefix="reelwright-director-audio-") as work:
            wav = os.path.join(work, "soundtrack.wav")
            subprocess.run([s["ffmpeg"], "-v", "error", "-i", path, "-map", "0:a:0",
                            "-ar", "44100", "-ac", "2", wav], capture_output=True, check=True, timeout=90)
            passes = {}
            language = ""
            try:
                passes["original mix"], language = _transcribe(host, wav)
            except (OSError, ValueError, requests.RequestException):
                pass
            try:
                comfy = Comfy(s["comfy_host"])
                if comfy.has_node("ReelwrightSeparateVocals"):
                    job = jobs.Job("analysis", "Analyze soundtrack", None, {})
                    vocal = jobs.song_vocals(job, s, comfy, sid, eid, wav, max_wait=120)
                    passes["isolated vocals"] = _vocal_words(host, vocal, work, language)
            except (OSError, RuntimeError, ValueError, wave.Error, requests.RequestException):
                pass
        if not passes:
            raise ValueError("VoiceStudio could not analyze the soundtrack")
        if any(passes.values()):
            store._write(cache, passes)
        return passes


def context(s, sid, eid, episode, message, history):
    """Only analyze when the conversation asks about this episode's audio."""
    primary, available = _sources(episode)
    named = [item for item in available if os.path.basename(item).casefold() in message.casefold()]
    recent = " ".join(turn["content"] for turn in history[-6:] if turn.get("role") == "user")
    if not (named or (_INTENT.search(message) and _TIMING.search(message))
            or (_INTENT.search(recent) and (_TIMING.search(message) or _FOLLOW_UP.fullmatch(message) or _QUOTED.search(message)))):
        return ""
    heading = "\n\nSOUNDTRACK ANALYSIS (local audio evidence, times in seconds from the start of the source file):\n"
    choices = named or primary[:1] or available
    if len(choices) != 1:
        return heading + ("Choose the track by filename: " + ", ".join(map(os.path.basename, choices))
                          if choices else "No soundtrack is registered for this episode.")
    source = choices[0]
    heading += os.path.basename(source) + "\n"
    try:
        passes = _analyze(s, sid, eid, source)
    except FileNotFoundError:
        return heading + "The soundtrack or local audio decoder could not be found."
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, requests.RequestException):
        return heading + "Local audio analysis failed. No word timing is available."
    lines = []
    queries = list(dict.fromkeys(_QUOTED.findall(message) or _QUOTED.findall(recent)))[:5]
    for name, words in passes.items():
        lines.append(f"{name}: {len(words)} timestamped words.")
        for query in queries:
            matches = _matches(words, query)
            lines.append(f"{query!r}: {len(matches)} exact ASR matches ({_times(matches)})")
        lines.extend(f"{start:.2f}–{end:.2f} {word[:100]}" for start, end, word in words[:700])
        if len(words) > 700:
            lines.append("Word list shortened. Exact match counts above use the full transcript.")
    if len(passes) == 2:
        for query in queries:
            mix = _matches(passes["original mix"], query)
            vocals = _matches(passes["isolated vocals"], query)
            agree = [(start, end) for start, end in mix if any(start < b and a < end for a, b in vocals)]
            lines.append(f"{query!r}: time ranges supported by both passes (using mix timestamps): {_times(agree)}.")
    return heading + ("\n".join(lines) if any(passes.values()) else "No reliable word timestamps were returned.")
