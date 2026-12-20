"""Lightweight local ONNX semantic embeddings (hs-embed-1) and cross-encoder reranker (hs-rerank-1).

Stores a compact 384-d float16 incremental vector index under `<state_root>/semantic-index.sqlite`
so read-only sealed vaults (`0o500`) gain multilingual semantic search and reranking without PyTorch.
"""

from __future__ import annotations

import hashlib
import importlib
import math
import os
import sqlite3
import tempfile
import urllib.request
from collections.abc import Callable, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol

from sb.ontology_indexer import clean_label, split_frontmatter, vault_generation_id
from sb.search import committed_paths, committed_text, git_run

DEFAULT_EMBED_MODEL: Final = "hindsight-ai/hs-embed-1"
DEFAULT_RERANK_MODEL: Final = "hindsight-ai/hs-rerank-1"
DEFAULT_VECTOR_DIM: Final = 384
HF_BASE_URL: Final = "https://huggingface.co"
_MODEL_FILES: Final[tuple[str, ...]] = ("onnx/model.onnx", "tokenizer.json", "config.json")
_SCAN_PREFIXES: Final[tuple[str, ...]] = ("wiki/", "daily/")


class SemanticOnnxUnavailable(RuntimeError):
    """Raised when ONNX runtime, tokenizers, or local model weights are unavailable."""


class EmbedderProtocol(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def encode(self, texts: Sequence[str]) -> list[list[float]]: ...


class RerankerProtocol(Protocol):
    @property
    def model_id(self) -> str: ...

    def score(self, query: str, documents: Sequence[str]) -> list[float]: ...


@dataclass(frozen=True, slots=True)
class SemanticHit:
    page_id: str
    title: str
    updated: str | None
    status: str
    snippet: str
    score: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "page_id": self.page_id,
            "title": self.title,
            "updated": self.updated,
            "status": self.status,
            "snippet": self.snippet,
            "score": round(self.score, 6),
        }


@dataclass(frozen=True, slots=True)
class SemanticBuildSummary:
    built_at: str
    vault_generation: str
    model_id: str
    dim: int
    pages_total: int
    pages_encoded: int
    pages_reused: int
    pages_removed: int
    index_path: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "built_at": self.built_at,
            "vault_generation": self.vault_generation,
            "model_id": self.model_id,
            "dim": self.dim,
            "pages_total": self.pages_total,
            "pages_encoded": self.pages_encoded,
            "pages_reused": self.pages_reused,
            "pages_removed": self.pages_removed,
            "index_path": self.index_path,
        }


def _default_state_root() -> Path:
    base = os.environ.get("XDG_STATE_HOME")
    return (Path(base) if base else Path.home() / ".local/state") / "second-brain"


def default_models_dir(state_root: Path | None = None) -> Path:
    env = os.environ.get("SB_ONNX_MODEL_DIR")
    if env:
        return Path(env).expanduser()
    root = state_root if state_root is not None else _default_state_root()
    return root / "models"


def semantic_index_path(state_root: Path | None = None) -> Path:
    env = os.environ.get("SB_SEMANTIC_INDEX_PATH")
    if env:
        return Path(env).expanduser()
    root = state_root if state_root is not None else _default_state_root()
    return root / "semantic-index.sqlite"


def model_subdir(models_dir: Path, model_id: str) -> Path:
    return models_dir / model_id.replace("/", "__")


def model_ready(models_dir: Path, model_id: str) -> bool:
    base = model_subdir(models_dir, model_id)
    return (base / "onnx" / "model.onnx").is_file() and (base / "tokenizer.json").is_file()


def _download_atomic(url: str, dest: Path, *, timeout: int = 180) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp_name = tempfile.mkstemp(prefix=".dl-", dir=dest.parent)
    tmp_path = Path(tmp_name)
    completed = False
    total = 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "second-brain-sb/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                total += len(chunk)
            out.flush()
            os.fsync(out.fileno())
        if total <= 0:
            raise SemanticOnnxUnavailable(f"empty download from {url}")
        os.replace(tmp_path, dest)
        completed = True
        return total
    finally:
        if not completed:
            tmp_path.unlink(missing_ok=True)


def warmup_onnx_models(
    models_dir: Path | None = None,
    *,
    embed_model: str = DEFAULT_EMBED_MODEL,
    rerank_model: str = DEFAULT_RERANK_MODEL,
    include_reranker: bool = True,
    base_url: str = HF_BASE_URL,
    timeout: int = 300,
) -> dict[str, Any]:
    """Download lightweight ONNX model weights & tokenizers into `<state_root>/models/`."""
    root = models_dir if models_dir is not None else default_models_dir()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    targets = [embed_model] + ([rerank_model] if include_reranker else [])
    results: dict[str, dict[str, Any]] = {}
    for model_id in targets:
        target_dir = model_subdir(root, model_id)
        downloaded: list[str] = []
        skipped: list[str] = []
        total_bytes = 0
        for rel in _MODEL_FILES:
            dest = target_dir / rel
            if dest.is_file() and dest.stat().st_size > 0:
                skipped.append(rel)
                total_bytes += dest.stat().st_size
                continue
            url = f"{base_url.rstrip('/')}/{model_id}/resolve/main/{rel}"
            total_bytes += _download_atomic(url, dest, timeout=timeout)
            downloaded.append(rel)
        results[model_id] = {
            "path": str(target_dir),
            "downloaded": downloaded,
            "skipped": skipped,
            "total_bytes": total_bytes,
            "ready": model_ready(root, model_id),
        }
    return {"models_dir": str(root), "models": results}


def _import_onnx_stack() -> tuple[Any, Any, Any]:
    try:
        np_mod = importlib.import_module("numpy")
        ort_mod = importlib.import_module("onnxruntime")
        tok_mod = importlib.import_module("tokenizers")
    except ImportError as exc:
        raise SemanticOnnxUnavailable(f"ONNX semantic stack unavailable: {exc}") from exc
    return np_mod, ort_mod, tok_mod


def _create_ort_session(ort_mod: Any, model_path: Path) -> Any:
    opts = ort_mod.SessionOptions()
    cpu_count = os.cpu_count() or 2
    opts.intra_op_num_threads = max(1, min(cpu_count, 4))
    opts.inter_op_num_threads = 1
    opts.log_severity_level = 3
    return ort_mod.InferenceSession(
        str(model_path),
        sess_options=opts,
        providers=["CPUExecutionProvider"],
    )


class OnnxEmbedder:
    """CPU-friendly ONNX bi-encoder with mean pooling and L2 normalization."""

    def __init__(
        self,
        model_dir: Path,
        *,
        model_id: str = DEFAULT_EMBED_MODEL,
        dim: int = DEFAULT_VECTOR_DIM,
        max_length: int = 512,
    ) -> None:
        onnx_path = model_dir / "onnx" / "model.onnx"
        tok_path = model_dir / "tokenizer.json"
        if not onnx_path.is_file() or not tok_path.is_file():
            raise SemanticOnnxUnavailable(f"ONNX embedder weights missing in {model_dir}")
        np_mod, ort_mod, tok_mod = _import_onnx_stack()
        self._np: Any = np_mod
        self._model_id: str = model_id
        self._dim: int = dim
        self._max_length: int = max_length
        self._session: Any = _create_ort_session(ort_mod, onnx_path)
        self._input_names: tuple[str, ...] = tuple(i.name for i in self._session.get_inputs())
        tokenizer: Any = tok_mod.Tokenizer.from_file(str(tok_path))
        tokenizer.enable_truncation(max_length=max_length)
        pad_id = tokenizer.token_to_id("[PAD]")
        if pad_id is None:
            pad_id = tokenizer.token_to_id("<pad>") or 0
        tokenizer.enable_padding(pad_id=pad_id, pad_token="[PAD]")
        self._tokenizer: Any = tokenizer

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dim(self) -> int:
        return self._dim

    def encode(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        np = self._np
        cleaned = [t if t.strip() else " " for t in texts]
        encodings = self._tokenizer.encode_batch(cleaned)
        input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, Any] = {}
        if "input_ids" in self._input_names:
            feeds["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)
        outputs = self._session.run(None, feeds)
        hidden = np.asarray(outputs[0], dtype=np.float32)
        if hidden.ndim == 3:
            mask = attention_mask.astype(np.float32)[..., None]
            summed = (hidden * mask).sum(axis=1)
            denom = np.clip(mask.sum(axis=1), 1e-9, None)
            pooled = summed / denom
        elif hidden.ndim == 2:
            pooled = hidden
        else:
            raise SemanticOnnxUnavailable(f"unexpected ONNX embedding shape: {hidden.shape}")
        if pooled.shape[1] > self._dim:
            pooled = pooled[:, : self._dim]
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        norms = np.clip(norms, 1e-12, None)
        normalized = pooled / norms
        return [[float(v) for v in row] for row in normalized]


class OnnxReranker:
    """CPU-friendly ONNX cross-encoder reranker (hindsight-ai/hs-rerank-1)."""

    def __init__(
        self,
        model_dir: Path,
        *,
        model_id: str = DEFAULT_RERANK_MODEL,
        max_length: int = 512,
    ) -> None:
        onnx_path = model_dir / "onnx" / "model.onnx"
        tok_path = model_dir / "tokenizer.json"
        if not onnx_path.is_file() or not tok_path.is_file():
            raise SemanticOnnxUnavailable(f"ONNX reranker weights missing in {model_dir}")
        np_mod, ort_mod, tok_mod = _import_onnx_stack()
        self._np: Any = np_mod
        self._model_id: str = model_id
        self._session: Any = _create_ort_session(ort_mod, onnx_path)
        self._input_names: tuple[str, ...] = tuple(i.name for i in self._session.get_inputs())
        tokenizer: Any = tok_mod.Tokenizer.from_file(str(tok_path))
        tokenizer.enable_truncation(max_length=max_length)
        pad_id = tokenizer.token_to_id("[PAD]")
        if pad_id is None:
            pad_id = tokenizer.token_to_id("<pad>") or 0
        tokenizer.enable_padding(pad_id=pad_id, pad_token="[PAD]")
        self._tokenizer: Any = tokenizer

    @property
    def model_id(self) -> str:
        return self._model_id

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        if not documents:
            return []
        np = self._np
        pairs = [(query or " ", doc if doc.strip() else " ") for doc in documents]
        encodings = self._tokenizer.encode_batch(pairs)
        input_ids = np.asarray([e.ids for e in encodings], dtype=np.int64)
        attention_mask = np.asarray([e.attention_mask for e in encodings], dtype=np.int64)
        feeds: dict[str, Any] = {}
        if "input_ids" in self._input_names:
            feeds["input_ids"] = input_ids
        if "attention_mask" in self._input_names:
            feeds["attention_mask"] = attention_mask
        if "token_type_ids" in self._input_names:
            feeds["token_type_ids"] = np.asarray([e.type_ids for e in encodings], dtype=np.int64)
        outputs = self._session.run(None, feeds)
        logits = np.asarray(outputs[0], dtype=np.float32)
        if logits.ndim == 2:
            raw_scores = logits[:, -1] if logits.shape[1] > 1 else logits[:, 0]
        elif logits.ndim == 1:
            raw_scores = logits
        else:
            raise SemanticOnnxUnavailable(f"unexpected ONNX reranker shape: {logits.shape}")
        scores: list[float] = []
        for val in raw_scores:
            x = float(val)
            if x >= 0:
                z = math.exp(-x)
                scores.append(1.0 / (1.0 + z))
            else:
                z = math.exp(x)
                scores.append(z / (1.0 + z))
        return scores


_EMBEDDER_CACHE: dict[tuple[str, str], OnnxEmbedder] = {}
_RERANKER_CACHE: dict[tuple[str, str], OnnxReranker] = {}


def load_embedder(
    models_dir: Path | None = None,
    *,
    model_id: str = DEFAULT_EMBED_MODEL,
) -> OnnxEmbedder:
    root = models_dir if models_dir is not None else default_models_dir()
    sub = model_subdir(root, model_id)
    key = (str(sub), model_id)
    cached = _EMBEDDER_CACHE.get(key)
    if cached is not None:
        return cached
    inst = OnnxEmbedder(sub, model_id=model_id)
    _EMBEDDER_CACHE[key] = inst
    return inst


def load_reranker(
    models_dir: Path | None = None,
    *,
    model_id: str = DEFAULT_RERANK_MODEL,
) -> OnnxReranker | None:
    root = models_dir if models_dir is not None else default_models_dir()
    sub = model_subdir(root, model_id)
    if not model_ready(root, model_id):
        return None
    key = (str(sub), model_id)
    cached = _RERANKER_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        inst = OnnxReranker(sub, model_id=model_id)
    except SemanticOnnxUnavailable:
        return None
    _RERANKER_CACHE[key] = inst
    return inst


def _pack_vector(vec: Sequence[float]) -> bytes:
    np = importlib.import_module("numpy")
    arr = np.asarray(vec, dtype=np.float32)
    norm = float(np.linalg.norm(arr))
    if norm > 1e-12:
        arr = arr / norm
    return bytes(arr.astype(np.float16).tobytes())


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS page_vectors (
            page_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            updated TEXT,
            status TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            snippet TEXT NOT NULL,
            vector BLOB NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_page_vectors_status_updated
            ON page_vectors(status, updated);
        """
    )


def _scan_vault_pages(
    vault_root: Path,
    *,
    max_chars: int = 1800,
    max_pages: int | None = None,
) -> list[tuple[str, str, str | None, str, str, str, str]]:
    """Return list of (page_id, title, updated, status, content_hash, snippet, embed_text)."""
    rows: list[tuple[str, str, str | None, str, str, str, str]] = []
    head = git_run(vault_root, "rev-parse", "--verify", "HEAD")
    if head is None:
        raise SemanticOnnxUnavailable("semantic indexing requires a committed vault revision")
    revision = head.strip()
    paths = committed_paths(vault_root, _SCAN_PREFIXES, revision=revision, required=True)
    for prefix in _SCAN_PREFIXES:
        for rel in sorted(path for path in paths if path.startswith(prefix)):
            if "/_proposed/" in f"/{rel}":
                continue
            raw_text = committed_text(vault_root, rel, revision=revision)
            if raw_text is None:
                raise SemanticOnnxUnavailable(f"could not read committed page {rel}")
            page_id = rel.removesuffix(".md")
            fm, body = split_frontmatter(raw_text)
            raw_title = str(fm.get("title") or "")
            title = clean_label(raw_title, body, page_id)
            status_raw = str(fm.get("status") or "active").strip().lower()
            if fm.get("superseded_by"):
                status_raw = "superseded"
            updated_raw = str(fm.get("updated") or "").strip()
            updated = updated_raw[:32] if updated_raw else None
            snippet = body[:360].strip().replace("\n", " ")
            embed_text = f"{title}\n{body[:max_chars]}".strip()
            content_hash = hashlib.sha256(embed_text.encode("utf-8")).hexdigest()[:32]
            rows.append((page_id, title, updated, status_raw, content_hash, snippet, embed_text))
            if max_pages is not None and len(rows) >= max_pages:
                return rows
    return rows


def build_semantic_index(
    vault_root: Path | str,
    index_path: Path | None = None,
    *,
    embedder: EmbedderProtocol | None = None,
    models_dir: Path | None = None,
    batch_size: int = 32,
    max_chars: int = 1800,
    max_pages: int | None = None,
) -> SemanticBuildSummary:
    """Incrementally build or refresh `<state_root>/semantic-index.sqlite` from a read-only vault."""
    root = Path(vault_root).expanduser().resolve(strict=False)
    target = index_path if index_path is not None else semantic_index_path()
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    enc: EmbedderProtocol = embedder if embedder is not None else load_embedder(models_dir)
    built_at = datetime.now(UTC).isoformat(timespec="seconds")
    generation = vault_generation_id(root)

    pages = _scan_vault_pages(root, max_chars=max_chars, max_pages=max_pages)

    existing_hashes: dict[str, str] = {}
    with closing(sqlite3.connect(str(target))) as conn, conn:
        _init_schema(conn)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        conn.execute("BEGIN IMMEDIATE")
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        same_model = (
            meta_rows.get("model_id") == enc.model_id
            and meta_rows.get("dim") == str(enc.dim)
        )
        if same_model:
            for pid, chash in conn.execute("SELECT page_id, content_hash FROM page_vectors"):
                existing_hashes[str(pid)] = str(chash)
        else:
            conn.execute("DELETE FROM page_vectors")

        current_ids = {row[0] for row in pages}
        stale_ids = [pid for pid in existing_hashes if pid not in current_ids]
        if stale_ids:
            conn.executemany(
                "DELETE FROM page_vectors WHERE page_id = ?",
                [(pid,) for pid in stale_ids],
            )

        to_encode = [row for row in pages if existing_hashes.get(row[0]) != row[4]]
        reused = len(pages) - len(to_encode)

        conn.executemany(
            "UPDATE page_vectors SET title = ?, updated = ?, status = ?, snippet = ? WHERE page_id = ?",
            [
                (title, updated, status, snippet, pid)
                for pid, title, updated, status, chash, snippet, _ in pages
                if existing_hashes.get(pid) == chash
            ],
        )

        encoded_count = 0
        step = max(batch_size, 1)
        for i in range(0, len(to_encode), step):
            batch = to_encode[i : i + step]
            vectors = enc.encode([item[6] for item in batch])
            if len(vectors) != len(batch):
                raise SemanticOnnxUnavailable("embedder output count mismatch")
            payload = []
            for item, vec in zip(batch, vectors, strict=True):
                if len(vec) != enc.dim:
                    raise SemanticOnnxUnavailable(
                        f"embedder dimension mismatch: expected {enc.dim}, got {len(vec)}"
                    )
                payload.append(
                    (item[0], item[1], item[2], item[3], item[4], item[5], _pack_vector(vec))
                )
            conn.executemany(
                """
                INSERT INTO page_vectors(page_id, title, updated, status, content_hash, snippet, vector)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(page_id) DO UPDATE SET
                    title=excluded.title,
                    updated=excluded.updated,
                    status=excluded.status,
                    content_hash=excluded.content_hash,
                    snippet=excluded.snippet,
                    vector=excluded.vector
                """,
                payload,
            )
            encoded_count += len(batch)

        meta_updates = [
            ("model_id", enc.model_id),
            ("dim", str(enc.dim)),
            ("vault_generation", generation),
            ("built_at", built_at),
            ("pages_total", str(len(pages))),
        ]
        conn.executemany(
            "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            meta_updates,
        )

    return SemanticBuildSummary(
        built_at=built_at,
        vault_generation=generation,
        model_id=enc.model_id,
        dim=enc.dim,
        pages_total=len(pages),
        pages_encoded=encoded_count,
        pages_reused=reused,
        pages_removed=len(stale_ids),
        index_path=str(target),
    )


def semantic_index_summary(
    index_path: Path | None = None,
    *,
    models_dir: Path | None = None,
) -> dict[str, Any]:
    """Return content-free aggregate stats for `<state_root>/semantic-index.sqlite`."""
    target = index_path if index_path is not None else semantic_index_path()
    m_dir = models_dir if models_dir is not None else default_models_dir()
    reranker_ready = model_ready(m_dir, DEFAULT_RERANK_MODEL)
    embedder_ready = model_ready(m_dir, DEFAULT_EMBED_MODEL)
    if not target.is_file():
        return {
            "state_loaded": False,
            "path": str(target),
            "embedder_ready": embedder_ready,
            "reranker_ready": reranker_ready,
            "pages_total": 0,
        }
    try:
        with closing(sqlite3.connect(f"file:{target.resolve()}?mode=ro", uri=True)) as conn:
            meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
            count_row = conn.execute("SELECT COUNT(*) FROM page_vectors").fetchone()
            pages_count = int(count_row[0]) if count_row else 0
    except (OSError, sqlite3.Error):
        return {
            "state_loaded": False,
            "path": str(target),
            "embedder_ready": embedder_ready,
            "reranker_ready": reranker_ready,
            "pages_total": 0,
        }
    return {
        "state_loaded": pages_count > 0,
        "path": str(target),
        "model_id": meta.get("model_id", DEFAULT_EMBED_MODEL),
        "dim": int(meta.get("dim", str(DEFAULT_VECTOR_DIM))),
        "vault_generation": meta.get("vault_generation"),
        "built_at": meta.get("built_at"),
        "pages_total": pages_count,
        "embedder_ready": embedder_ready,
        "reranker_ready": reranker_ready,
        "size_bytes": target.stat().st_size,
    }


def query_semantic_index(
    index_path: Path,
    query: str,
    *,
    embedder: EmbedderProtocol | None = None,
    models_dir: Path | None = None,
    limit: int = 15,
    include_superseded: bool = False,
    date_from: str | None = None,
    date_to: str | None = None,
    visible: Callable[[str], bool] | None = None,
) -> tuple[SemanticHit, ...]:
    """Run vectorized cosine similarity search over `<state_root>/semantic-index.sqlite`.

    Pages `visible` rejects do not use up `limit`.
    """
    if not query.strip() or limit <= 0 or not index_path.is_file():
        return ()
    enc: EmbedderProtocol = embedder if embedder is not None else load_embedder(models_dir)
    q_vecs = enc.encode([query])
    if not q_vecs or len(q_vecs[0]) != enc.dim:
        return ()
    np = importlib.import_module("numpy")
    q_arr = np.asarray(q_vecs[0], dtype=np.float32)
    q_norm = float(np.linalg.norm(q_arr))
    if q_norm <= 1e-12:
        return ()
    q_arr = q_arr / q_norm

    clauses: list[str] = []
    params: list[Any] = []
    if not include_superseded:
        clauses.append("status != 'superseded'")
    if date_from:
        clauses.append("(updated IS NOT NULL AND updated >= ?)")
        params.append(date_from)
    if date_to:
        clauses.append("(updated IS NOT NULL AND updated <= ?)")
        params.append(date_to + "\uffff")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    with closing(sqlite3.connect(f"file:{index_path.resolve()}?mode=ro", uri=True)) as conn:
        meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        if meta.get("model_id") != enc.model_id or int(meta.get("dim", "0")) != enc.dim:
            return ()
        rows = conn.execute(
            f"SELECT page_id, title, updated, status, snippet, vector FROM page_vectors {where}",
            params,
        ).fetchall()

    if not rows:
        return ()

    dim = enc.dim
    expected_bytes = dim * 2
    valid_rows = [r for r in rows if isinstance(r[5], (bytes, bytearray)) and len(r[5]) == expected_bytes]
    if not valid_rows:
        return ()

    blob_cat = b"".join(bytes(r[5]) for r in valid_rows)
    matrix = np.frombuffer(blob_cat, dtype=np.float16).reshape(len(valid_rows), dim).astype(np.float32)
    scores = matrix @ q_arr
    top_k = len(valid_rows) if visible is not None else min(limit, len(valid_rows))
    if top_k < len(valid_rows):
        idx = np.argpartition(scores, -top_k)[-top_k:]
        idx = idx[np.argsort(scores[idx])[::-1]]
    else:
        idx = np.argsort(scores)[::-1]

    hits: list[SemanticHit] = []
    for i in idx:
        if len(hits) == limit:
            break
        r = valid_rows[int(i)]
        score_val = float(scores[int(i)])
        if not math.isfinite(score_val) or (visible is not None and not visible(str(r[0]))):
            continue
        hits.append(
            SemanticHit(
                page_id=str(r[0]),
                title=str(r[1]),
                updated=str(r[2]) if r[2] is not None else None,
                status=str(r[3]),
                snippet=str(r[4]),
                score=score_val,
            )
        )
    return tuple(hits)
