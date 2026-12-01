"""Hugging Face chatbots: free public Spaces (called without a token) and paid Inference Providers models (HF_TOKEN)."""
import json
from typing import Any, Dict, List

import httpx

from core.llm import NoApiKey, _chat, _key

URL = "https://router.huggingface.co/v1"
# ponytail: list lives in code; edit it here to add or swap a chatbot.
# "space" entries are free community demos: they can be slow or disappear. Model ids: https://router.huggingface.co/v1/models
BOTS = [
    {"id": "jdherman94/novapay-chatbot", "name": "NovaPay support bot (free)", "space": "jdherman94-novapay-chatbot", "api": "/chat"},
    {"id": "niangmariame513/wolof-assistant-demo", "name": "Learning assistant (free)",
     "space": "niangmariame513-wolof-assistant-demo", "api": "/generate"},
    {"id": "openai/gpt-oss-120b", "name": "GPT-OSS 120B"},
    {"id": "meta-llama/Llama-3.3-70B-Instruct", "name": "Llama 3.3 70B"},
    {"id": "Qwen/Qwen3.8-27B", "name": "Qwen 3.8 27B"},
    {"id": "deepseek-ai/DeepSeek-V4.1-Flash", "name": "DeepSeek V4.1 Flash"},
    {"id": "google/gemma-4-31B-it", "name": "Gemma 4 31B"},
    {"id": "zai-org/GLM-5.3-Flash", "name": "GLM 5.3 Flash"},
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


def explain(exc: Exception) -> str:
    if getattr(exc, "status_code", None) == 402:
        return ("Hugging Face needs inference credits for this account. Buy credits or subscribe to PRO at "
                "https://huggingface.co/settings/billing, or pick a chatbot marked (free).")
    return f"Hugging Face chatbot failed: {exc}"
