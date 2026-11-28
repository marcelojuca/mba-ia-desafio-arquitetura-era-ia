"""Base de conhecimento de cada empresa: documentos publicados pelo RH, chunking e indexação."""

import hashlib
import logging
from pathlib import Path

from . import cache, config, content_policy, db, llm

log = logging.getLogger("assistant.knowledge")


def content_hash(title: str, content: str) -> str:
    return hashlib.sha256(f"{title}\n{content}".encode()).hexdigest()


def parse_markdown(text: str, fallback_title: str) -> tuple[str, str]:
    """Separa o front matter (só o campo title é lido) do corpo do documento."""
    title = fallback_title
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def chunk(title: str, content: str) -> list[str]:
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in content.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), []))
        elif not line.startswith("# "):
            sections[-1][1].append(line)

    chunks = []
    for section, lines in sections:
        body = "\n".join(lines).strip()
        if not body:
            continue
        header = f"# {title} | {section}" if section else f"# {title}"
        current = ""
        for paragraph in body.split("\n\n"):
            if current and len(current) + len(paragraph) > config.CHUNK_MAX_CHARS:
                chunks.append(f"{header}\n{current.strip()}")
                current = ""
            current += paragraph + "\n\n"
        if current.strip():
            chunks.append(f"{header}\n{current.strip()}")
    return chunks


def upsert_document(tenant_id: str, doc_id: str, title: str, content: str, conn=None) -> None:
    """Stores the document; identical content (same hash) leaves the row untouched."""
    if conn is None:
        with db.connect() as own:
            return upsert_document(tenant_id, doc_id, title, content, own)
    conn.execute(
        "INSERT INTO documents (tenant_id, doc_id, title, content, content_hash) VALUES (%s, %s, %s, %s, %s) "
        "ON CONFLICT (tenant_id, doc_id) DO UPDATE SET title = EXCLUDED.title, content = EXCLUDED.content, "
        "content_hash = EXCLUDED.content_hash, updated_at = NOW() "
        "WHERE documents.content_hash IS DISTINCT FROM EXCLUDED.content_hash",
        (tenant_id, doc_id, title, content, content_hash(title, content)),
    )


def version(tenant_id: str, conn=None) -> str:
    """Knowledge version of the tenant: SHA-256 over the sorted `doc_id:content_hash` lines of
    its documents. Republishing identical content keeps it; any other change alters it."""
    if conn is None:
        with db.connect() as own:
            return version(tenant_id, own)
    rows = conn.execute("SELECT doc_id, content_hash FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                        (tenant_id,)).fetchall()
    return hashlib.sha256("\n".join(f"{r[0]}:{r[1]}" for r in rows).encode()).hexdigest()


def list_documents(tenant_id: str) -> list[dict]:
    with db.connect() as conn:
        rows = conn.execute("SELECT doc_id, title, updated_at FROM documents WHERE tenant_id = %s ORDER BY doc_id",
                            (tenant_id,)).fetchall()
    return [{"doc_id": r[0], "title": r[1], "updated_at": r[2].isoformat()} for r in rows]


def _read_state(tenant_id: str) -> tuple[dict[str, tuple[str, str, str]], dict[str, str]]:
    """Documents of the tenant ({doc_id: (title, content, hash)}) and the hash each indexed doc_id carries."""
    with db.connect() as conn:
        documents = {r[0]: (r[1], r[2], r[3]) for r in conn.execute(
            "SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
            (tenant_id,)).fetchall()}
        indexed = {r[0]: r[1] for r in conn.execute(
            "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}
    return documents, indexed


def _prepare(documents: dict[str, tuple[str, str, str]], indexed: dict[str, str]) -> dict:
    """Chunks and embeds every new or changed document. Runs before any write: an embedding
    failure raises here and leaves the stored knowledge base untouched."""
    prepared = {}
    for doc_id in sorted(documents):
        title, content, doc_hash = documents[doc_id]
        if indexed.get(doc_id) == doc_hash:
            continue
        pieces = chunk(title, content)
        vectors = llm.embed(pieces) if pieces else []
        prepared[doc_id] = (doc_hash, title, pieces, vectors)
    return prepared


def _apply(conn, tenant_id: str, documents: dict, prepared: dict) -> dict:
    """Writes prepared chunks, removes chunks of documents that no longer exist (R12) and purges
    the tenant's cached answers of any other knowledge version (R13). Must run inside the
    caller's transaction, after the document change."""
    for doc_id, (doc_hash, title, pieces, vectors) in prepared.items():
        conn.execute("DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s", (tenant_id, doc_id))
        for ordinal, (text, vector) in enumerate(zip(pieces, vectors)):
            conn.execute(
                "INSERT INTO chunks (tenant_id, doc_id, doc_hash, ordinal, title, content, embedding) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s::vector)",
                (tenant_id, doc_id, doc_hash, ordinal, title, text, db.vector_literal(vector)),
            )
    removed = sorted({r[0] for r in conn.execute(
        "DELETE FROM chunks WHERE tenant_id = %s AND doc_id NOT IN "
        "(SELECT doc_id FROM documents WHERE tenant_id = %s) RETURNING doc_id",
        (tenant_id, tenant_id)).fetchall()})
    purged = cache.purge_stale(conn, tenant_id, version(tenant_id, conn))
    summary = {"indexed": sorted(prepared),
               "unchanged": sorted(d for d in documents if d not in prepared),
               "removed": removed}
    log.info("reindex tenant=%s indexed=%s unchanged=%s removed=%s purged_cache_rows=%s",
             tenant_id, summary["indexed"], summary["unchanged"], summary["removed"], purged)
    return summary


def reindex(tenant_id: str) -> dict:
    """Indexes new or changed documents and removes chunks of documents that no longer exist.
    Running it twice in a row changes nothing (idempotent)."""
    documents, indexed = _read_state(tenant_id)
    prepared = _prepare(documents, indexed)
    with db.connect() as conn, conn.transaction():
        return _apply(conn, tenant_id, documents, prepared)


def publish(tenant_id: str, doc_id: str, title: str, content: str) -> dict:
    """Publishes a document atomically: embeds first (outside any transaction), then stores the
    document, its chunks and the cache purge in one transaction. Raises httpx.HTTPError when embedding fails,
    with nothing written. Returns the reindex summary."""
    documents, indexed = _read_state(tenant_id)
    documents[doc_id] = (title, content, content_hash(title, content))
    prepared = _prepare(documents, indexed)
    with db.connect() as conn, conn.transaction():
        upsert_document(tenant_id, doc_id, title, content, conn)
        return _apply(conn, tenant_id, documents, prepared)


def delete(tenant_id: str, doc_id: str) -> dict | None:
    """Deletes a document, its chunks and the stale cached answers in one transaction. Returns None when it does not exist."""
    documents, indexed = _read_state(tenant_id)
    if documents.pop(doc_id, None) is None:
        return None
    prepared = _prepare(documents, indexed)
    with db.connect() as conn, conn.transaction():
        if conn.execute("DELETE FROM documents WHERE tenant_id = %s AND doc_id = %s",
                        (tenant_id, doc_id)).rowcount == 0:
            return None
        return _apply(conn, tenant_id, documents, prepared)


def seed() -> None:
    """Carrega a base inicial de cada empresa quando o banco está vazio."""
    with db.connect() as conn:
        if conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] > 0:
            return
    base = Path(config.KNOWLEDGE_BASE_DIR)
    tenants: dict[str, list[tuple[str, str, str]]] = {}
    for tenant_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        docs = tenants.setdefault(tenant_dir.name, [])
        for path in sorted(tenant_dir.glob("*.md")):
            title, body = parse_markdown(path.read_text(encoding="utf-8"), path.stem)
            # The shipped base passes the same content policy as any publication (INC-05);
            # a violation fails startup loudly, before anything is stored.
            violation = content_policy.check_document(title, body)
            if violation is not None:
                raise RuntimeError(f"seed document {tenant_dir.name}/{path.name} violates the content policy: "
                                   f"{violation.reason}: {violation.excerpt}")
            docs.append((path.stem, title, body))
    for tenant, docs in tenants.items():
        for doc_id, title, body in docs:
            upsert_document(tenant, doc_id, title, body)
        reindex(tenant)
