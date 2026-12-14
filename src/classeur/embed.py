"""Vecteurs sémantiques des documents (titre + fiche + début du contenu).

- `tfidf` : sans modèle, pour les tests et le premier essai. Lexical seulement.
- `st` : un modèle d'embedding multilingue local via sentence-transformers
  (Qwen3-Embedding-0.6B par défaut), réellement sémantique.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np
from scipy import sparse

from classeur.scan import Record

ST_MODEL = "Qwen/Qwen3-Embedding-0.6B"
MONTH_NAMES = [
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]  # fmt: skip


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> np.ndarray | sparse.csr_matrix: ...


def document_text(record: Record, max_chars: int = 1500) -> str:
    fiche = record.fiche or {}
    if fiche.get("doc_type") == "photo":
        date = fiche.get("date") or ""
        month = MONTH_NAMES[int(date[5:7]) - 1] + " " + date[:4] if len(date) >= 7 else ""
        return f"photo {month}".strip()
    head = ". ".join(
        part
        for part in (
            fiche.get("doc_type", ""),
            fiche.get("title", ""),
            ", ".join(fiche.get("entities", [])),
        )
        if part
    )
    return f"{head}.\n{(record.extraction.get('text') or '')[:max_chars]}"


class TfidfEmbedder:
    name = "tfidf"

    def embed(self, texts: list[str]) -> sparse.csr_matrix:
        """Creux : une matrice dense documents × vocabulaire pèserait des Go à 10 000 documents."""
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.preprocessing import normalize

        vectorizer = TfidfVectorizer(
            lowercase=True,
            ngram_range=(1, 2),
            sublinear_tf=True,
            max_df=0.5 if len(texts) >= 10 else 1.0,  # mots présents partout : bruit
            token_pattern=r"(?u)\b[^\W\d_]{3,}\b",
        )
        return normalize(vectorizer.fit_transform(texts))


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str = ST_MODEL):
        self.name = f"st:{model_name}"
        self.model_name = model_name

    def embed(self, texts: list[str]) -> np.ndarray:
        from sentence_transformers import SentenceTransformer

        model = SentenceTransformer(self.model_name)
        return np.asarray(model.encode(texts, normalize_embeddings=True, batch_size=16))


def get_embedder(name: str) -> Embedder:
    if name == "tfidf":
        return TfidfEmbedder()
    if name == "st":
        return SentenceTransformerEmbedder()
    if name.startswith("st:"):
        return SentenceTransformerEmbedder(name[3:])
    raise ValueError(f"embedder inconnu : {name}")
