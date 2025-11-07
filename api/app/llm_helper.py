import requests
import os

# Base URL of your hosted LLM API (NAS running Ollama)
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://krish-home-nas.tail4924f5.ts.net:11434/api/generate")

# Default model (can be overridden in .env)
DEFAULT_MODEL = os.getenv("LLM_MODEL", "phi4-mini:3.8b")


def ask_llm(prompt: str, model: str = None) -> str:
    """
    Sends a prompt to the locally hosted LLM through Ollama API
    and returns the plain text response.
    """
    model_to_use = model or DEFAULT_MODEL
    headers = {"Content-Type": "application/json"}
    payload = {
        "model": model_to_use,
        "prompt": prompt,
        "stream": False
    }

    try:
        response = requests.post(OLLAMA_URL, headers=headers, json=payload, timeout=90)
        response.raise_for_status()
        data = response.json()
    except Exception as e:
        raise RuntimeError(f"LLM request failed: {e}")

    # Ollama usually returns: {'model': 'phi4-mini', 'response': '...'}
    text = data.get("response") or data.get("text") or ""
    return text.strip()
