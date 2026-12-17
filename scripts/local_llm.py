#!/usr/bin/env python3
"""Local text LLM (no API keys): talks to a llama.cpp `llama-server` on localhost through its OpenAI-compatible
/v1/chat/completions endpoint, starting the server itself when it is not running yet.

    import local_llm as L
    text = L.chat([{"role": "system", "content": "..."}, {"role": "user", "content": "..."}], temperature=0.7,
                  max_tokens=2000)
    obj = L.chat_json(messages, max_tokens=3000)            # JSON-grammar constrained, parsed
    obj = L.chat_json(messages, schema={...})               # constrained to a JSON schema
    obj = L.see_json("Rate this image ...", ["a.png"], schema={...})   # VISION (needs LLM_MMPROJ, see below)

CLI:  python scripts/local_llm.py start | stop | status | test

env (scripts/setup_llm.sh writes these to $GITHUB_ENV):
  LLM_URL         default http://127.0.0.1:8080
  LLM_BIN         path to llama-server        LLM_MODEL_PATH  path to the .gguf
  LLM_MMPROJ      optional multimodal projector .gguf (e.g. mmproj-gemma-4-12b-it-F16.gguf): the server starts
                  with --mmproj and accepts images (OpenAI image_url parts, base64 data URLs)
  LLM_CTX         context size (default 8192)  LLM_THREADS     default nproc
  LLM_TIMEOUT     hard cap per request in seconds (default 3600)
  LLM_TG_TPS / LLM_PP_TPS   expected generation / prompt speed, used for timeouts + budgets (defaults 3 / 12,
                  measured-ish for Gemma 4 12B Q4_K_M on a 4 vCPU GitHub runner; real speeds are logged per call)
"""
import json, os, re, subprocess, sys, time, urllib.error, urllib.request

URL = os.environ.get("LLM_URL", "http://127.0.0.1:8080").rstrip("/")
CTX = int(os.environ.get("LLM_CTX", "8192"))
HARD_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "3600"))
TG_TPS = float(os.environ.get("LLM_TG_TPS", "3"))
PP_TPS = float(os.environ.get("LLM_PP_TPS", "12"))
LOG = os.environ.get("LLM_SERVER_LOG", "/tmp/llama-server.log")
PIDFILE = os.environ.get("LLM_PIDFILE", "/tmp/llama-server.pid")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # localhost: never through a proxy
STATS = {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "seconds": 0.0}


class LocalLLMUnavailable(RuntimeError):
    pass


# ------------------------------------------------------------------------------------------------ server
def _http(path, body=None, timeout=10.0):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(URL + path, data=data, headers={"Content-Type": "application/json"},
                                 method="GET" if body is None else "POST")
    with _OPENER.open(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "{}")


def healthy():
    try:
        return _http("/health", timeout=3).get("status") == "ok"
    except Exception:
        return False


def model_name():
    try:
        return os.path.basename(_http("/v1/models", timeout=5)["data"][0]["id"])
    except Exception:
        return "local"


def start(wait=600):
    """Start llama-server in the background (detached, survives this process) and wait until it is ready."""
    if healthy():
        return True
    try:   # a server started earlier (e.g. by the workflow in the background) is still loading: wait for it
        pid = int(open(PIDFILE).read().strip())
        os.kill(pid, 0)
        print(f"llama-server (pid {pid}) is still loading, waiting", flush=True)
        t0 = time.time()
        while time.time() - t0 < wait:
            if healthy():
                return True
            os.kill(pid, 0)   # raises once it died -> start a fresh one below
            time.sleep(2)
    except (OSError, ValueError):
        pass
    bin_, model = os.environ.get("LLM_BIN"), os.environ.get("LLM_MODEL_PATH")
    if not (bin_ and model and os.path.isfile(bin_) and os.path.isfile(model)):
        raise LocalLLMUnavailable("local LLM not installed (run scripts/setup_llm.sh; LLM_BIN / LLM_MODEL_PATH unset)")
    port = URL.rsplit(":", 1)[-1].split("/")[0]
    threads = os.environ.get("LLM_THREADS") or str(os.cpu_count() or 4)
    cmd = [bin_, "-m", model, "--host", "127.0.0.1", "--port", port, "-c", str(CTX), "-t", threads,
           "-tb", threads, "-np", "1", "--jinja", "--no-webui"]
    mmproj = os.environ.get("LLM_MMPROJ")
    if mmproj and os.path.isfile(mmproj):
        cmd += ["--mmproj", mmproj]
    cmd += os.environ.get("LLM_SERVER_ARGS", "").split()
    print("starting llama-server:", " ".join(cmd), flush=True)
    log = open(LOG, "ab")
    env = dict(os.environ, LD_LIBRARY_PATH=os.path.dirname(bin_) + ":" + os.environ.get("LD_LIBRARY_PATH", ""))
    p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                         start_new_session=True)
    try:
        open(PIDFILE, "w").write(str(p.pid))
    except Exception:
        pass
    t0 = time.time()
    while time.time() - t0 < wait:
        if p.poll() is not None:
            raise LocalLLMUnavailable(f"llama-server exited ({p.returncode}): " + _tail(LOG))
        if healthy():
            print(f"llama-server ready in {time.time() - t0:.0f}s (pid {p.pid}, model {model_name()})", flush=True)
            return True
        time.sleep(2)
    raise LocalLLMUnavailable("llama-server did not become ready in time: " + _tail(LOG))


def stop():
    try:
        os.kill(int(open(PIDFILE).read().strip()), 15)
    except Exception:
        subprocess.run(["pkill", "-x", "llama-server"], check=False)   # exact name: never matches our own shell


def ensure():
    if not healthy():
        start()


def available():
    """True when a server answers or can be started (no exception)."""
    try:
        ensure()
        return True
    except Exception as e:
        print("local LLM unavailable:", str(e)[:200], flush=True)
        return False


def _tail(path, n=1200):
    try:
        return open(path, "rb").read()[-n:].decode("utf-8", "replace")
    except Exception:
        return ""


# ------------------------------------------------------------------------------------------------ tokens
def count_tokens(text):
    try:
        return len(_http("/tokenize", {"content": text}, timeout=60).get("tokens", []))
    except Exception:
        return len(text) // 3 + 1


IMG_TOKENS = int(os.environ.get("LLM_IMG_TOKENS", "300"))   # Gemma 4 vision: 256 soft tokens per image (+ wrappers)


def _text_of(content):
    """Text of a message content (str, or OpenAI parts list: images count as IMG_TOKENS each, never their base64)."""
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return str(content)


def _n_images(msgs):
    return sum(1 for m in msgs if isinstance(m.get("content"), list)
               for p in m["content"] if isinstance(p, dict) and p.get("type") == "image_url")


def _fit(messages, max_tokens, min_out=256):
    """Clamp max_tokens to the context left after the prompt; if the prompt alone leaves less than min_out tokens,
    cut the middle of the longest user message (keeps the instructions at its start and the ask at its end)."""
    msgs = [dict(m) for m in messages]
    n = 0
    for _ in range(6):
        n = (count_tokens("\n".join(_text_of(m.get("content", "")) for m in msgs)) + 16 * len(msgs) + 48
             + IMG_TOKENS * _n_images(msgs))
        room = CTX - n - 32
        if room >= min_out:
            return msgs, max(32, min(max_tokens, room)), n
        cands = [k for k, m in enumerate(msgs) if m.get("role") == "user" and not isinstance(m.get("content"), list)]
        if not cands:
            return msgs, max(32, room), n
        i = max(cands, key=lambda k: len(str(msgs[k]["content"])))
        s = str(msgs[i]["content"])
        n_msg = max(1, count_tokens(s))
        target = n_msg - (min_out - room) - 64          # tokens this message may keep
        keep = max(400, int(len(s) * target / n_msg))   # same chars-per-token ratio as the message itself
        msgs[i]["content"] = s[:keep * 2 // 3] + "\n...[trimmed]...\n" + s[-(keep // 3):]
        print(f"local LLM: prompt {n} tok too long for ctx {CTX}, trimmed the longest message to {keep} chars", flush=True)
    return msgs, min_out, n


# ------------------------------------------------------------------------------------------------ chat
def chat(messages, temperature=0.7, max_tokens=2048, json=False, schema=None, retries=2, timeout=None, label="",
         think=None, **extra):
    """One chat completion from the local server; returns the reply text. json=True forces a JSON object via grammar;
    schema=<JSON schema> constrains it further. Retries (and restarts a dead server) on transport errors."""
    import json as _json
    ensure()
    if think is None:
        think = os.environ.get("LLM_THINK", "0") == "1"
    if think:
        max_tokens += int(os.environ.get("LLM_THINK_TOKENS", "1500"))   # room for the thought block
    msgs, max_tokens, n_prompt = _fit(messages, max_tokens)
    body = {"model": "local", "messages": msgs, "temperature": temperature, "max_tokens": max_tokens,
            "top_p": 0.95, "min_p": 0.05, "repeat_penalty": 1.05, "cache_prompt": True, "stream": False}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}}
    elif json:
        body["response_format"] = {"type": "json_object"}
    if think:   # Gemma 4 thinking mode: slower, better multi-step plans (agent / autofix); reasoning is stripped
        body["chat_template_kwargs"] = {"enable_thinking": True}
    body.update(extra)
    tmo = timeout or min(HARD_TIMEOUT, 120 + 1.6 * (n_prompt / PP_TPS + max_tokens / TG_TPS))
    last = None
    for attempt in range(retries + 1):
        t0 = time.time()
        try:
            req = urllib.request.Request(URL + "/v1/chat/completions", data=_json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
            with _OPENER.open(req, timeout=tmo) as r:
                data = _json.loads(r.read().decode("utf-8", "replace"))
            ch = (data.get("choices") or [{}])[0]
            text = (ch.get("message") or {}).get("content") or ""
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
            text = re.sub(r"<\|channel>thought.*?<channel\|>", "", text, flags=re.S).strip()   # Gemma 4 thought block
            u, tm = data.get("usage") or {}, data.get("timings") or {}
            dt = time.time() - t0
            STATS["calls"] += 1
            STATS["prompt_tokens"] += u.get("prompt_tokens", 0)
            STATS["completion_tokens"] += u.get("completion_tokens", 0)
            STATS["seconds"] += dt
            print(f"  local LLM {label}: {u.get('prompt_tokens', '?')} in / {u.get('completion_tokens', '?')} out tok "
                  f"in {dt:.0f}s (pp {tm.get('prompt_per_second', 0):.1f} t/s, tg {tm.get('predicted_per_second', 0):.1f} t/s"
                  f"{', cut at max_tokens' if ch.get('finish_reason') == 'length' else ''})", flush=True)
            if not text:
                raise RuntimeError("empty reply")
            return text
        except urllib.error.HTTPError as e:
            last = RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")
            if e.code == 400 and "exceed" in str(last):
                raise RuntimeError(f"local LLM ({label}): prompt too long for ctx {CTX}: {last}")
            if e.code == 400 and "response_format" in body and attempt == 0 and "grammar" in str(last).lower():
                body.pop("response_format")   # a schema the grammar converter rejects: fall back to free text
        except Exception as e:
            last = e
            if not healthy():
                print("local LLM: server not answering, restarting", flush=True)
                try:
                    stop(); time.sleep(2); start()
                except Exception as e2:
                    last = e2
        print(f"::warning title=local llm {label}::attempt {attempt + 1} failed: {str(last)[:250]}", flush=True)
        time.sleep(3)
    raise RuntimeError(f"local LLM failed ({label}): {last}")


def extract_json(text):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"[\{\[].*[\}\]]", text, flags=re.S)
    if not m:
        raise ValueError("no JSON in reply: " + text[:200])
    return json.loads(m.group(0))


def chat_json(messages, temperature=0.7, max_tokens=2048, schema=None, **kw):
    return extract_json(chat(messages, temperature=temperature, max_tokens=max_tokens, json=True, schema=schema, **kw))


def ask_json(prompt, system="Reply with strictly valid JSON only.", **kw):
    return chat_json([{"role": "system", "content": system}, {"role": "user", "content": prompt}], **kw)


def image_part(path, max_side=896):
    """OpenAI image_url part (base64 JPEG data URL), downscaled so the projector does not waste time on pixels."""
    import base64, io
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}


def see(prompt, images, system=None, **kw):
    """Vision chat: one user turn with the images first, then the prompt. Needs a server started with --mmproj."""
    parts = [image_part(p) for p in images] + [{"type": "text", "text": prompt}]
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": parts}]
    return chat(msgs, **kw)


def see_json(prompt, images, system=None, schema=None, **kw):
    kw.setdefault("temperature", 0.2)
    return extract_json(see(prompt, images, system=system, json=True, schema=schema, **kw))


def summary():
    s = STATS
    tps = s["completion_tokens"] / s["seconds"] if s["seconds"] else 0
    return (f"local LLM total: {s['calls']} calls, {s['prompt_tokens']} prompt + {s['completion_tokens']} completion "
            f"tokens in {s['seconds'] / 60:.1f} min (~{tps:.1f} completion tok/s end to end)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    elif cmd == "status":
        print("healthy" if healthy() else "down", model_name() if healthy() else "")
    elif cmd == "test":
        print(chat([{"role": "user", "content": "Say hello in Telugu and Hindi, one line each."}], max_tokens=60))
        print(ask_json('Return {"ok": true, "lang": "te"} exactly.', max_tokens=40))
        print(summary())
