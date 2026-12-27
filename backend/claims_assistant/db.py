"""Neon Postgres: connection pool, the Postgres claims repo, and LangGraph persistence.

One connection pool is shared by three users:
- PostgresRepo: policies, claims, escalations, policyholders, users (our tables, see sql/schema.sql)
- PostgresSaver: conversation checkpoints (short-term memory, per thread_id)
- PostgresStore: long-term memory across threads (namespace ("users", policyholder_id))
"""

from __future__ import annotations

import atexit
from typing import Any

from claims_assistant.config import ConfigError, get_database_url
from claims_assistant.store import UPDATABLE_USER_FIELDS, Policy, UserExistsError, merge_perils

_pool = None
_repo = None


def get_pool():
    """Shared psycopg pool for Neon.

    autocommit + dict_row are what LangGraph's Postgres classes expect.
    prepare_threshold=None turns off server-side prepared statements, which
    Neon's pooled (PgBouncer) connection string does not need.
    """
    global _pool
    if _pool is None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        url = get_database_url()
        if not url:
            raise ConfigError("DATABASE_URL is not set.")
        _pool = ConnectionPool(
            url,
            min_size=1,
            max_size=5,
            kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
            # Neon closes idle connections when it scales to zero; check before use.
            check=ConnectionPool.check_connection,
            open=True,
        )
        atexit.register(close_pool)
    return _pool


def close_pool() -> None:
    global _pool, _repo
    if _pool is not None:
        _pool.close()
        _pool = None
        _repo = None


def make_persistence() -> tuple[Any, Any]:
    """(checkpointer, store): Postgres when DATABASE_URL is set, in-memory otherwise.

    setup() creates LangGraph's tables on first run and is a no-op afterwards.
    """
    if get_database_url():
        from langgraph.checkpoint.postgres import PostgresSaver
        from langgraph.store.postgres import PostgresStore

        pool = get_pool()
        checkpointer = PostgresSaver(pool)
        checkpointer.setup()
        store = PostgresStore(pool)
        store.setup()
        return checkpointer, store

    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore

    return InMemorySaver(), InMemoryStore()


_POLICY_SQL_TEMPLATE = """
select p.*,
       f.name as form_name,
       f.covered_perils,
       coalesce(
           json_agg(json_build_object('code', e.code, 'name', e.name, 'adds_perils', e.adds_perils)
                    order by e.code) filter (where e.code is not null),
           '[]'
       ) as endorsements
from policies p
join policy_forms f on f.form_code = p.form_code
left join policy_endorsements pe on pe.policy_number = p.policy_number
left join endorsements e on e.code = pe.endorsement_code
where {where}
group by p.policy_number, f.form_code
order by p.policy_number
"""


_POLICY_SQL = _POLICY_SQL_TEMPLATE.format(where="p.policy_number = %s")
_POLICIES_FOR_HOLDER_SQL = _POLICY_SQL_TEMPLATE.format(where="p.policyholder_id = %s")


def _policy_from_row(row: dict[str, Any]) -> Policy:
    endorsements = row["endorsements"]
    return Policy(
        policy_number=row["policy_number"],
        policyholder_id=row["policyholder_id"],
        holder_name=row["holder_name"],
        property_address=row["property_address"],
        form_code=row["form_code"],
        form_name=row["form_name"],
        status=row["status"],
        effective_date=row["effective_date"],
        expiry_date=row["expiry_date"],
        deductible_usd=float(row["deductible_usd"]),
        endorsements=[{"code": e["code"], "name": e["name"]} for e in endorsements],
        coverages=merge_perils(row["covered_perils"], [e["adds_perils"] for e in endorsements]),
    )


class PostgresRepo:
    """Same methods as store.MemoryStore, backed by the tables in sql/schema.sql."""

    def __init__(self, pool) -> None:
        self.pool = pool

    def get_policy(self, policy_number: str) -> Policy | None:
        with self.pool.connection() as conn:
            row = conn.execute(_POLICY_SQL, (policy_number.strip().upper(),)).fetchone()
        return _policy_from_row(row) if row else None

    def save_claim(self, claim: dict[str, Any]) -> dict[str, Any]:
        with self.pool.connection() as conn:
            return conn.execute(
                """
                insert into claims (policyholder_id, policy_number, loss_date, loss_type, location,
                                    description, estimated_loss_usd, injuries_or_third_party,
                                    contact_phone, contact_email, status, review_reasons)
                values (%(policyholder_id)s, %(policy_number)s, %(loss_date)s::date, %(loss_type)s,
                        %(location)s, %(description)s, %(estimated_loss_usd)s, %(injuries_or_third_party)s,
                        %(contact_phone)s, %(contact_email)s, %(status)s, %(review_reasons)s)
                returning *
                """,
                claim,
            ).fetchone()

    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]:
        params = {"all_reasons": None, **escalation}
        with self.pool.connection() as conn:
            return conn.execute(
                """
                insert into escalations (policyholder_id, claim_id, reason, all_reasons, summary, source)
                values (%(policyholder_id)s, %(claim_id)s, %(reason)s, %(all_reasons)s, %(summary)s, %(source)s)
                returning *
                """,
                params,
            ).fetchone()

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute("select * from claims where claim_id = %s", (claim_id,)).fetchone()

    def mark_claim_pending(self, claim_id: str) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                "update claims set status = 'pending_adjuster_review' where claim_id = %s", (claim_id,)
            )

    def list_claims(self) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            return conn.execute("select * from claims order by created_at").fetchall()

    def list_escalations(self) -> list[dict[str, Any]]:
        with self.pool.connection() as conn:
            return conn.execute("select * from escalations order by created_at").fetchall()


    # --- Policyholders and login accounts ---------------------------------

    def get_policyholder(self, policyholder_id: str) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute(
                "select * from policyholders where policyholder_id = %s", (policyholder_id,)
            ).fetchone()

    def list_policies(self, policyholder_id: str) -> list[Policy]:
        with self.pool.connection() as conn:
            rows = conn.execute(_POLICIES_FOR_HOLDER_SQL, (policyholder_id,)).fetchall()
        return [_policy_from_row(r) for r in rows]

    def create_user(self, user: dict[str, Any]) -> dict[str, Any]:
        from psycopg import errors

        try:
            with self.pool.connection() as conn:
                return conn.execute(
                    """
                    insert into users (username, password_hash, policyholder_id,
                                       security_q1, security_a1_hash, security_q2, security_a2_hash)
                    values (%(username)s, %(password_hash)s, %(policyholder_id)s,
                            %(security_q1)s, %(security_a1_hash)s, %(security_q2)s, %(security_a2_hash)s)
                    returning *
                    """,
                    user,
                ).fetchone()
        except errors.UniqueViolation as exc:
            constraint = exc.diag.constraint_name or ""
            raise UserExistsError("username" if "username" in constraint else "policyholder") from None

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute("select * from users where user_id = %s", (user_id,)).fetchone()

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.pool.connection() as conn:
            return conn.execute(
                "select * from users where lower(username) = lower(%s)", (username,)
            ).fetchone()

    def update_user(self, user_id: int, fields: dict[str, Any]) -> None:
        unknown = set(fields) - UPDATABLE_USER_FIELDS
        if unknown:
            raise ValueError(f"Cannot update {sorted(unknown)}")
        if not fields:
            return
        # Column names come from the allow-list above, never from input.
        assignments = ", ".join(f"{name} = %({name})s" for name in fields)
        with self.pool.connection() as conn:
            conn.execute(f"update users set {assignments} where user_id = %(user_id)s", {**fields, "user_id": user_id})


def get_repo() -> PostgresRepo:
    global _repo
    if _repo is None:
        _repo = PostgresRepo(get_pool())
    return _repo
