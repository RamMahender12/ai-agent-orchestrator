"""Hugging Face chatbots: free public Spaces (called without a token) and paid Inference Providers models (HF_TOKEN)."""
import json
from typing import Any, Dict, List

import httpx

from core.llm import NoApiKey, _chat, _key

URL = "https://router.huggingface.co/v1"
# ponytail: list lives in code; edit it here to add or swap a chatbot.
# "space" entries are free community demos with no website of their own: they can be slow or disappear.
# Give "website" only when it really belongs to the chatbot's maker.
# Model ids: https://router.huggingface.co/v1/models
BOTS = [
    {"id": "jdherman94/novapay-chatbot", "name": "NovaPay support bot", "tagline": "Payment and transfer support",
     "about": "Answers customer support questions for a demo payments service: sending money, failed payments, refunds and account problems. Its answers are examples, not real company policy. Try: How do I send money?", "space": "jdherman94-novapay-chatbot", "api": "/chat"},
    {"id": "niangmariame513/wolof-assistant-demo", "name": "Wolof learning assistant", "tagline": "Wolof language learning help",
     "about": "An educational assistant for the Wolof language, spoken mainly in Senegal. Ask it about words, phrases and learning the language. Try: How do I greet someone in Wolof?",
     "space": "niangmariame513-wolof-assistant-demo", "api": "/generate"},
    {"id": "openai/gpt-oss-120b", "name": "GPT-OSS 120B", "maker": "OpenAI", "website": "https://openai.com/open-models/",
     "tagline": "Reasoning, code and writing",
     "about": "OpenAI's open-weight chat model. Use it to work through problems step by step, get help with code and draft text. Try: How would you design a rate limiter?"},
    {"id": "meta-llama/Llama-3.3-70B-Instruct", "name": "Llama 3.3 70B", "maker": "Meta", "website": "https://www.llama.com/",
     "tagline": "Everyday questions and writing",
     "about": "Meta's general chat model. Use it to answer questions, summarise or rewrite text and brainstorm ideas. Try: Rewrite this email to sound friendlier."},
    {"id": "Qwen/Qwen3.8-27B", "name": "Qwen 3.8 27B", "maker": "Qwen", "website": "https://qwen.ai/",
     "tagline": "Multilingual chat and code",
     "about": "General chat model from the Qwen team. Use it for questions in different languages, translation and coding help. Try: Translate this product description into Hindi."},
    {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "name": "DeepSeek V4.1 Flash", "maker": "DeepSeek", "website": "https://www.deepseek.com/",
     "tagline": "Quick answers and code help",
     "about": "DeepSeek's lighter, faster chat model. Use it for short answers, explanations and debugging code. Try: Why does this SQL query run slowly?"},
    {"id": "google/gemma-4-31B-it", "name": "Gemma 4 31B", "maker": "Google", "website": "https://deepmind.google/models/gemma/",
     "tagline": "Explanations and summaries",
     "about": "Google's open chat model. Use it to explain topics in plain language, summarise text and answer general questions. Try: Explain the CAP theorem simply."},
    {"id": "zai-org/GLM-5.3-Flash", "name": "GLM 5.3 Flash", "maker": "Z.ai", "website": "https://z.ai/",
     "tagline": "Quick general-purpose chat",
     "about": "Z.ai's lighter, faster chat model. Use it for quick questions, writing and planning tasks. Try: Plan a three-step product launch."},
]
_SYSTEM = "You are a helpful chatbot. Answer in a few short sentences."


def _space_reply(bot: Dict[str, str], message: str) -> str:
    """Gradio HTTP API: post the inputs, then read the result stream. HF_TOKEN is never sent: Spaces are third-party code."""
    base = f"https://{bot['space']}.hf.space/gradio_api"
    with httpx.Client(timeout=110) as client:
        info = client.get(f"{base}/info").raise_for_status().json()
        params = info["named_endpoints"][bot["api"]]["parameters"]
        data: List[Any] = [message] + [p.get("parameter_default") for p in params[1:]]
        event = client.post(f"{base}/call{bot['api']}", json={"data": data}).raise_for_status().json()["event_id"]
        stream = client.get(f"{base}/call{bot['api']}/{event}").raise_for_status().text
    last = stream.strip().split("\n\n")[-1]
    if not last.startswith("event: complete"):
        raise RuntimeError("the free Space returned an error or is busy. Try again or pick another chatbot.")
    out = json.loads(last.split("data: ", 1)[1])[0]
    return out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)


def reply(bot_id: str, history: List[Dict[str, str]]) -> str:
    """history: [{"role": "agent" | "bot", "text": ...}], ending with the agent's newest message."""
    bot = {b["id"]: b for b in BOTS}[bot_id]  # KeyError: unknown chatbot
    if "space" in bot:
        # ponytail: these two APIs take one message and keep no history, so each message is answered on its own
        return _space_reply(bot, history[-1]["text"]).strip()
    token = _key("HF_TOKEN")
    if not token:
        raise NoApiKey("Add HF_TOKEN to the .env file and try again.")
    messages = [{"role": "system", "content": _SYSTEM}]
    messages += [{"role": "user" if t["role"] == "agent" else "assistant", "content": t["text"]} for t in history]
    # fallback=False: a failure must not be answered by a different model under this bot's name
    text, _ = _chat(token, URL, bot_id, messages, fallback=False)
    return text.strip()


def public() -> List[Dict[str, Any]]:
    """Catalog for the UI: each chatbot with where it comes from."""
    rows = []
    for b in BOTS:
        free = "space" in b
        rows.append({
            **{k: b[k] for k in ("id", "name", "tagline", "about")}, "maker": b.get("maker") or b["id"].split("/")[0], "free": free,
            "source": "Hugging Face Space (community demo)" if free else "Hugging Face Inference Providers",
            "website": b.get("website") or f"https://huggingface.co/spaces/{b['id']}",
            "preview": f"https://{b['space']}.hf.space" if free else "",
            "cost": "Free" if free else "Paid model",
            "memory": "None: each message is answered on its own." if free else "Remembers the last 40 messages of this chat.",
        })
    return rows


def credits() -> str:
    """Can the paid models answer right now? "ok", "none" (no credits), "token" (missing or refused) or "unknown"."""
    token = _key("HF_TOKEN")
    if not token:
        return "token"
    # a one-token request is the check: Hugging Face answers 402 when the account cannot pay for it
    probe = {"model": "meta-llama/Llama-3.3-70B-Instruct", "messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1}
    try:
        code = httpx.post(f"{URL}/chat/completions", headers={"Authorization": f"Bearer {token}"}, json=probe, timeout=30).status_code
    except httpx.HTTPError:
        return "unknown"
    return {200: "ok", 402: "none", 401: "token", 403: "token"}.get(code, "unknown")


def explain(exc: Exception) -> str:
    if getattr(exc, "status_code", None) == 402:
        return ("Hugging Face needs inference credits for this account. Buy credits or subscribe to PRO at "
                "https://huggingface.co/settings/billing, or pick a free chatbot.")
    return f"Hugging Face chatbot failed: {exc}"
