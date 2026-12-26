"""Create the business tables in Neon and load the sample data.

    python -m claims_assistant.db_init

Safe to run more than once: tables use IF NOT EXISTS, and sample rows are
upserted, so editing the sample data in store.py and re-running updates them.
Claims and escalations are never touched.
"""

from __future__ import annotations

from pathlib import Path

from claims_assistant.config import ConfigError, get_database_url
from claims_assistant.store import ENDORSEMENTS, POLICY_FORMS, SAMPLE_POLICIES

SCHEMA_SQL = Path(__file__).parent / "sql" / "schema.sql"


def init_db(pool) -> None:
    with pool.connection() as conn, conn.transaction():
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))

        for code, form in POLICY_FORMS.items():
            conn.execute(
                """
                insert into policy_forms (form_code, name, description, covered_perils)
                values (%s, %s, %s, %s)
                on conflict (form_code) do update
                set name = excluded.name, description = excluded.description,
                    covered_perils = excluded.covered_perils
                """,
                (code, form["name"], form["description"], form["covered_perils"]),
            )

        for code, e in ENDORSEMENTS.items():
            conn.execute(
                """
                insert into endorsements (code, name, description, adds_perils)
                values (%s, %s, %s, %s)
                on conflict (code) do update
                set name = excluded.name, description = excluded.description,
                    adds_perils = excluded.adds_perils
                """,
                (code, e["name"], e["description"], e["adds_perils"]),
            )

        for p in SAMPLE_POLICIES:
            conn.execute(
                """
                insert into policies (policy_number, policyholder_id, holder_name, property_address,
                                      form_code, status, effective_date, expiry_date, deductible_usd)
                values (%(policy_number)s, %(policyholder_id)s, %(holder_name)s, %(property_address)s,
                        %(form_code)s, %(status)s, %(effective_date)s, %(expiry_date)s, %(deductible_usd)s)
                on conflict (policy_number) do update
                set policyholder_id = excluded.policyholder_id, holder_name = excluded.holder_name,
                    property_address = excluded.property_address, form_code = excluded.form_code,
                    status = excluded.status, effective_date = excluded.effective_date,
                    expiry_date = excluded.expiry_date, deductible_usd = excluded.deductible_usd
                """,
                p,
            )
            conn.execute("delete from policy_endorsements where policy_number = %s", (p["policy_number"],))
            for code in p["endorsements"]:
                conn.execute(
                    "insert into policy_endorsements (policy_number, endorsement_code) values (%s, %s)",
                    (p["policy_number"], code),
                )


def main() -> None:
    if not get_database_url():
        raise SystemExit("DATABASE_URL is not set. Add your Neon connection string to backend/.env.")

    from claims_assistant.db import get_pool, get_repo

    try:
        pool = get_pool()
    except ConfigError as exc:
        raise SystemExit(f"Config error: {exc}") from None

    init_db(pool)

    with pool.connection() as conn:
        counts = conn.execute(
            """
            select (select count(*) from policy_forms) as policy_forms,
                   (select count(*) from endorsements) as endorsements,
                   (select count(*) from policies) as policies,
                   (select count(*) from policy_endorsements) as policy_endorsements,
                   (select count(*) from claims) as claims,
                   (select count(*) from escalations) as escalations
            """
        ).fetchone()
    print("Tables ready:", ", ".join(f"{k}={v}" for k, v in counts.items()))

    dana = get_repo().get_policy("HOME-3001")
    print("\nDana's policy (HOME-3001):")
    for key, value in dana.to_public_dict().items():
        print(f"  {key:16} {value}")


if __name__ == "__main__":
    main()
