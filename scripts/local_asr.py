#!/usr/bin/env python3
"""Keyless local speech recognition for the long-form pipeline: faster-whisper (CTranslate2, int8, CPU).

Used for (1) the voice check of the extra multilingual voices, (2) the final speech-track check (long_asr_check.py)
and (3) word timings for a line whose TTS gave no word boundaries. No API key, nothing leaves the runner.

Model: BB_WHISPER_MODEL (default "small": ~0.35x real time on 2 vCPU int8, so ~2 min for a 9 min episode on the
4 vCPU runner; "medium" is ~2.5x slower and not clearly better on synthetic Telugu). Weights are cached in
BB_WHISPER_CACHE (default ~/.cache/bb-whisper; the workflow caches that directory).

Whisper often writes Telugu speech in Devanagari letters; the Indic Unicode blocks are parallel (ISCII order), so
similarity() folds Telugu / Bengali / Gujarati / ... onto Devanagari code points and drops virama / nasal marks before
comparing. That makes the score script-independent (synthetic Telugu speech ~0.7, Hindi ~0.85+, garbage <0.4).
"""
import difflib, os, re, subprocess, threading

import numpy as np

SR = 16000
_model = None
_lock = threading.Lock()


def model():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel
            name = os.environ.get("BB_WHISPER_MODEL", "small")
            root = os.environ.get("BB_WHISPER_CACHE", os.path.expanduser("~/.cache/bb-whisper"))
            os.makedirs(root, exist_ok=True)
            _model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 2,
                                  download_root=root)
    return _model


def load(path, t0=None, t1=None):
    """Any audio file (or a slice of it) -> 16 kHz mono float32 (decoded with ffmpeg, not PyAV)."""
    cmd = ["ffmpeg", "-v", "error"]
    if t0 is not None:
        cmd += ["-ss", f"{t0:.3f}"]
    if t1 is not None:
        cmd += ["-to", f"{t1:.3f}"]
    cmd += ["-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32).copy()


def transcribe(audio, lang, words=False):
    """audio: path or 16 kHz float32 array -> (text, [[t0, t1, word], ...] when words else [])."""
    a = load(audio) if isinstance(audio, str) else audio
    if len(a) < SR * 0.2:
        return "", []
    # greedy, ONE temperature: the default fallback ladder re-decodes a 30 s window up to 6 times when Telugu
    # output looks "repetitive", which made a 3 s clip take ~50 s on 2 vCPU. Cap tokens by the speech length.
    segs, _ = model().transcribe(a, language=lang, beam_size=1, temperature=0.0, condition_on_previous_text=False,
                                 word_timestamps=words, without_timestamps=not words, vad_filter=False,
                                 max_new_tokens=int(min(440, 60 + len(a) / SR * 25)), no_repeat_ngram_size=3,
                                 compression_ratio_threshold=None,
                                 log_prob_threshold=None, no_speech_threshold=None)
    text, ww = [], []
    for s in segs:
        text.append(s.text)
        if words:
            ww += [[float(w.start), float(w.end), w.word.strip()] for w in (s.words or []) if w.word.strip()]
    return "".join(text).strip(), ww


_MARKS = re.compile("[\u093c\u094d\u0900-\u0903\u0951-\u0954]")


def fold(x):
    """Indic scripts -> Devanagari code points, no virama / nasal / stress marks, no punctuation or spaces."""
    out = []
    for c in (x or "").lower():
        o = ord(c)
        if 0x0980 <= o <= 0x0D7F:   # Bengali .. Malayalam blocks are 0x80 apart, same layout as Devanagari
            c = chr(0x0900 + (o & 0x7F))
        out.append(c)
    return re.sub(r"[\W_]+", "", _MARKS.sub("", "".join(out)))


def similarity(ref, hyp):
    return difflib.SequenceMatcher(None, fold(ref), fold(hyp)).ratio()


def script_words(text, audio, lang, offset=0.0):
    """Word timings for `text` from Whisper's word timestamps on `audio`: the script's tokens share the recognised
    speech span in proportion to their length (Whisper's own words are often misspelt, the span is reliable)."""
    toks = text.split()
    if not toks:
        return []
    _, ww = transcribe(audio, lang, words=True)
    a = load(audio) if isinstance(audio, str) else audio
    s0, s1 = (ww[0][0], ww[-1][1]) if ww else (0.0, len(a) / SR)
    tot = sum(len(t) for t in toks) or 1
    out, t = [], s0
    for tk in toks:
        d = (s1 - s0) * len(tk) / tot
        out.append([round(offset + t, 3), round(offset + t + d * 0.95, 3), tk])
        t += d
    return out
