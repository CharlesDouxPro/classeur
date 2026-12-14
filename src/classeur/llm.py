"""Petit modèle de langage local : MLX sur Mac Apple Silicon, llama.cpp partout ailleurs.

Les deux moteurs font tourner le même modèle, Qwen3-4B-Instruct-2507 quantifié en 4 bits :
au format MLX (~2,1 Go) sur Mac, en GGUF Q4_K_M (~2,5 Go) avec llama.cpp sur Windows,
Linux et les Mac Intel, sur le processeur. Téléchargé une fois dans le cache Hugging
Face, puis tout reste sur la machine.

`CLASSEUR_LLM=mlx|llamacpp` force un moteur.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import sys
from collections.abc import Callable
from functools import cache

ENGINES = ("mlx", "llamacpp")
ENGINE_ENV = "CLASSEUR_LLM"
MLX_MODEL = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
GGUF_REPO = "unsloth/Qwen3-4B-Instruct-2507-GGUF"
GGUF_FILE = "Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
CONTEXT_TOKENS = 4096  # consigne + 3 000 caractères d'extrait + réponse JSON
INSTALL_HINT = "installe les modèles locaux : `uv sync --extra models`"

# (messages au format chat, nombre maximal de jetons) -> réponse du modèle
Chat = Callable[[list[dict[str, str]], int], str]


class LLMUnavailable(RuntimeError):
    """Le moteur demandé n'est pas installé."""


def engine_name() -> str:
    """Le moteur forcé par `CLASSEUR_LLM`, sinon MLX sur Mac Apple Silicon, llama.cpp ailleurs."""
    forced = os.environ.get(ENGINE_ENV, "").strip().lower()
    if forced:
        if forced not in ENGINES:
            raise ValueError(f"{ENGINE_ENV}={forced!r} : moteur inconnu (choix : {', '.join(ENGINES)}).")
        return forced
    return "mlx" if _mlx_available() else "llamacpp"


def _mlx_available() -> bool:
    on_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
    return on_apple_silicon and importlib.util.find_spec("mlx_lm") is not None


@cache
def load_chat(engine: str | None = None) -> Chat:
    """Charge le modèle une seule fois par processus (fiches et noms de dossiers le partagent)."""
    engine = engine or engine_name()
    return _mlx_chat() if engine == "mlx" else _llamacpp_chat()


def _mlx_chat() -> Chat:
    try:
        from mlx_lm import generate, load
        from mlx_lm.sample_utils import make_sampler
    except ImportError as error:
        raise LLMUnavailable(f"MLX indisponible (Mac Apple Silicon) : {INSTALL_HINT}.") from error
    model, tokenizer = load(MLX_MODEL)
    sampler = make_sampler(temp=0.0)

    def chat(messages: list[dict[str, str]], max_tokens: int) -> str:
        prompt = tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
        return generate(model, tokenizer, prompt=prompt, max_tokens=max_tokens, sampler=sampler)

    return chat


def _llamacpp_chat() -> Chat:
    try:
        from huggingface_hub import hf_hub_download
        from llama_cpp import Llama
    except ImportError as error:
        raise LLMUnavailable(f"llama.cpp indisponible : {INSTALL_HINT}.") from error
    # Pas `Llama.from_pretrained` : il interroge l'API Hugging Face à chaque chargement et
    # échoue hors ligne. hf_hub_download lit le cache sans réseau une fois le modèle téléchargé.
    model = Llama(model_path=hf_hub_download(GGUF_REPO, GGUF_FILE), n_ctx=CONTEXT_TOKENS, verbose=False)

    def chat(messages: list[dict[str, str]], max_tokens: int) -> str:
        response = model.create_chat_completion(
            messages=messages, max_tokens=max_tokens, temperature=0.0
        )
        return response["choices"][0]["message"]["content"] or ""

    return chat
