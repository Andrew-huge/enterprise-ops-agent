"""Chroma-backed Enterprise RAG service with section-aware chunking and citation metadata."""

from __future__ import annotations

import hashlib
import io
import math
import re
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.core.config import Settings, get_settings


class LocalHashEmbedder:
    """Zero-download deterministic bilingual (CJK + EN) n-gram hashed embedder for offline/CI use."""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def _embed_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        cleaned = re.sub(r"\s+", " ", text.lower()).strip()
        if not cleaned:
            return vec

        # Word tokens (English/numbers/order codes/SLA terms)
        tokens = re.findall(r"[a-z0-9_-]{2,}", cleaned)
        # CJK unigrams & bigrams for strong Chinese SOP matching without heavy weights
        cjk_chars = re.findall(r"[\u4e00-\u9fff]", cleaned)
        features: list[tuple[str, float]] = [(t, 2.0) for t in tokens]
        features.extend((c, 0.6) for c in cjk_chars)
        features.extend((cjk_chars[i] + cjk_chars[i + 1], 1.8) for i in range(len(cjk_chars) - 1))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[idx] += sign * weight

        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed_one(text)


class RAGService:
    """Manages document ingestion, metadata indexing, and cited vector retrieval in Chroma."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: ClientAPI | None = None
        self._collection: Collection | None = None
        self._embedder: Any = None

    def _get_client(self) -> ClientAPI:
        if self._client is None:
            if self.settings.chroma_host:
                self._client = chromadb.HttpClient(
                    host=self.settings.chroma_host,
                    port=self.settings.chroma_port,
                )
            else:
                persist_path = Path(self.settings.chroma_persist_dir).expanduser().resolve()
                persist_path.mkdir(parents=True, exist_ok=True)
                self._client = chromadb.PersistentClient(path=str(persist_path))
        return self._client

    def _get_collection(self) -> Collection:
        if self._collection is None:
            client = self._get_client()
            self._collection = client.get_or_create_collection(
                name=self.settings.chroma_collection_name,
                metadata={"hnsw:space": "cosine"},
            )
        return self._collection

    def _get_embedder(self) -> Any:
        if self._embedder is None:
            provider = self.settings.embedding_provider.strip().lower()
            has_key = bool(self.settings.effective_embedding_key) and not (
                self.settings.effective_embedding_key.startswith("your_")
                or self.settings.effective_embedding_key == "replace_with_your_api_key"
            )
            if provider == "openai_compatible" and has_key:
                self._embedder = OpenAIEmbeddings(
                    api_key=self.settings.effective_embedding_key,
                    base_url=self.settings.embedding_base_url,
                    model=self.settings.embedding_model,
                )
            else:
                self._embedder = LocalHashEmbedder(dim=384)
        return self._embedder

    def chunk_count(self) -> int:
        return int(self._get_collection().count())

    def extract_text(self, filename: str, raw_bytes: bytes) -> str:
        suffix = Path(filename).suffix.lower()
        if suffix == ".pdf":
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(page.extract_text() or "").strip() for page in reader.pages]
            return "\n\n".join(p for p in pages if p)
        return raw_bytes.decode("utf-8", errors="ignore")

    def _split_with_sections(self, text: str) -> list[tuple[str, str]]:
        policy = self.settings.load_policy().get("rag", {})
        chunk_size = int(policy.get("chunk_size", 420))
        chunk_overlap = int(policy.get("chunk_overlap", 60))

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n## ", "\n### ", "\n\n", "\n", "。", "；", " "],
        )

        # Split by markdown heading first to preserve clean section attribution
        sections: list[tuple[str, str]] = []
        current_section = "总览"
        buffer: list[str] = []
        for line in text.splitlines():
            heading = re.match(r"^#{1,3}\s+(.+)$", line.strip())
            if heading:
                if buffer:
                    sections.append((current_section, "\n".join(buffer).strip()))
                    buffer = []
                current_section = heading.group(1).strip()
            buffer.append(line)
        if buffer:
            sections.append((current_section, "\n".join(buffer).strip()))

        results: list[tuple[str, str]] = []
        for sec_title, sec_body in sections:
            if not sec_body:
                continue
            for piece in splitter.split_text(sec_body):
                cleaned = piece.strip()
                if cleaned:
                    results.append((sec_title, cleaned))
        return results

    def upsert_document(
        self,
        *,
        filename: str,
        content: str,
        department: str = "通用运营",
        doc_id: str | None = None,
    ) -> dict[str, Any]:
        norm_doc_id = doc_id or hashlib.sha1(filename.encode("utf-8")).hexdigest()[:12]
        chunks = self._split_with_sections(content)
        if not chunks:
            raise ValueError("文档内容为空，无法建立向量索引。")

        collection = self._get_collection()
        # Idempotent re-index: remove old chunks belonging to the same doc_id first
        self.delete_document(norm_doc_id)

        texts = [c[1] for c in chunks]
        embeddings = self._get_embedder().embed_documents(texts)
        ids = [f"{norm_doc_id}_chunk_{idx}" for idx in range(len(chunks))]
        metadatas = [
            {
                "doc_id": norm_doc_id,
                "filename": filename,
                "department": department,
                "section": sec_title,
                "chunk_index": idx,
            }
            for idx, (sec_title, _) in enumerate(chunks)
        ]

        collection.add(
            ids=ids,
            documents=texts,
            embeddings=embeddings,
            metadatas=metadatas,
        )
        return {
            "doc_id": norm_doc_id,
            "filename": filename,
            "department": department,
            "chunks_indexed": len(chunks),
        }

    def list_documents(self) -> list[dict[str, Any]]:
        collection = self._get_collection()
        if collection.count() == 0:
            return []
        raw = collection.get(include=["metadatas"])
        grouped: dict[str, dict[str, Any]] = {}
        for meta in raw.get("metadatas") or []:
            if not meta:
                continue
            did = str(meta.get("doc_id", "unknown"))
            if did not in grouped:
                grouped[did] = {
                    "doc_id": did,
                    "filename": str(meta.get("filename", "unknown")),
                    "department": str(meta.get("department", "通用运营")),
                    "chunk_count": 0,
                }
            grouped[did]["chunk_count"] += 1
        return sorted(grouped.values(), key=lambda item: item["filename"])

    def delete_document(self, doc_id: str) -> int:
        collection = self._get_collection()
        existing = collection.get(where={"doc_id": doc_id}, include=[])
        ids = existing.get("ids") or []
        if ids:
            collection.delete(ids=ids)
        return len(ids)

    def search(self, query: str, top_k: int | None = None) -> list[dict[str, Any]]:
        collection = self._get_collection()
        total = collection.count()
        if total == 0:
            return []

        policy = self.settings.load_policy().get("rag", {})
        k = min(top_k or int(policy.get("top_k", 4)), total)
        min_score = float(policy.get("min_relevance_score", 0.25))

        q_vec = self._get_embedder().embed_query(query)
        result = collection.query(
            query_embeddings=[q_vec],
            n_results=k,
            include=["documents", "metadatas", "distances"],
        )
        docs = (result.get("documents") or [[]])[0]
        metas = (result.get("metadatas") or [[]])[0]
        dists = (result.get("distances") or [[]])[0]

        hits: list[dict[str, Any]] = []
        for text, meta, dist in zip(docs, metas, dists, strict=False):
            # Chroma cosine distance in [0, 2]; convert to similarity score in [0, 1]
            score = round(max(0.0, 1.0 - float(dist)), 3)
            if score < min_score:
                continue
            hits.append(
                {
                    "doc_id": str(meta.get("doc_id", "")),
                    "doc": str(meta.get("filename", "unknown")),
                    "department": str(meta.get("department", "通用运营")),
                    "section": str(meta.get("section", "总览")),
                    "score": score,
                    "snippet": text,
                }
            )
        return hits


_rag_service: RAGService | None = None


def get_rag_service(settings: Settings | None = None) -> RAGService:
    global _rag_service
    if _rag_service is None:
        _rag_service = RAGService(settings=settings)
    return _rag_service


def reset_rag_service() -> None:
    global _rag_service
    _rag_service = None
