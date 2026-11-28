"""Cache de respostas: exato (chave pelo escopo + pergunta) e semântico (pgvector, filtrado pelo escopo).

Every cached answer lives under a ``Scope``. A lookup only ever sees answers
written under the same scope, so an answer generated for one tenant is never
served to another (INC-01). Personal questions never reach this module (INC-02).

The scope also carries the tenant's knowledge version (F05, INC-03): any
publish or delete that changes the tenant's documents changes the version, so
answers cached before the change become unreachable by construction;
``purge_stale`` then deletes their rows for storage hygiene.
"""

import hashlib
import re
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import config, db

_SEPARATOR = "\x1f"


@dataclass(frozen=True)
class Scope:
    """Partition of the answer caches: tenant and the tenant's knowledge version."""

    tenant_id: str
    knowledge_version: str

    def parts(self) -> tuple[str, ...]:
        return (self.tenant_id, self.knowledge_version)

    def key(self) -> str:
        return _SEPARATOR.join(self.parts())


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(scope: Scope, question: str) -> str:
    return hashlib.sha256(f"{scope.key()}{_SEPARATOR}{normalize(question)}".encode()).hexdigest()


def get_exact(scope: Scope, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s AND tenant_id = %s "
                           "AND knowledge_version = %s",
                           (exact_key(scope, question), scope.tenant_id, scope.knowledge_version)).fetchone()
    return row[0] if row else None


def put_exact(scope: Scope, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, knowledge_version, question, response) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(scope, question), scope.tenant_id, scope.knowledge_version, question, Jsonb(response)),
        )


def get_semantic(scope: Scope, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s AND knowledge_version = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, scope.tenant_id, scope.knowledge_version, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(scope: Scope, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, knowledge_version, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (scope.tenant_id, scope.knowledge_version, question, db.vector_literal(embedding), Jsonb(response)),
        )


def purge_stale(conn, tenant_id: str, knowledge_version: str) -> int:
    """Deletes the tenant's cached answers written under any other knowledge version.
    Runs inside the caller's transaction; returns the number of rows removed."""
    removed = 0
    for table in ("answer_cache", "semantic_cache"):
        removed += conn.execute(f"DELETE FROM {table} WHERE tenant_id = %s AND knowledge_version <> %s",
                                (tenant_id, knowledge_version)).rowcount
    return removed
