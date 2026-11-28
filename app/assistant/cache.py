"""Cache de respostas: exato (chave pelo escopo + pergunta) e semântico (pgvector, filtrado pelo escopo).

Every cached answer lives under a ``Scope``. A lookup only ever sees answers
written under the same scope, so an answer generated for one tenant is never
served to another (INC-01). Personal questions never reach this module (INC-02).

Extension point (F05): add the tenant's knowledge version as a field of
``Scope``, include it in ``parts()`` and filter on it in ``get_semantic``.
"""

import hashlib
import re
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import config, db

_SEPARATOR = "\x1f"


@dataclass(frozen=True)
class Scope:
    """Partition of the answer caches: tenant now; F05 appends the knowledge version."""

    tenant_id: str

    def parts(self) -> tuple[str, ...]:
        return (self.tenant_id,)

    def key(self) -> str:
        return _SEPARATOR.join(self.parts())


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def exact_key(scope: Scope, question: str) -> str:
    return hashlib.sha256(f"{scope.key()}{_SEPARATOR}{normalize(question)}".encode()).hexdigest()


def get_exact(scope: Scope, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s AND tenant_id = %s",
                           (exact_key(scope, question), scope.tenant_id)).fetchone()
    return row[0] if row else None


def put_exact(scope: Scope, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, question, response) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(scope, question), scope.tenant_id, question, Jsonb(response)),
        )


def get_semantic(scope: Scope, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "WHERE tenant_id = %s ORDER BY embedding <=> %s::vector LIMIT 1",
            (vector, scope.tenant_id, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(scope: Scope, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, question, embedding, response) VALUES (%s, %s, %s::vector, %s)",
            (scope.tenant_id, question, db.vector_literal(embedding), Jsonb(response)),
        )
