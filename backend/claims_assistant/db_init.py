"""Create the business tables in Neon and load the sample data.

    python -m claims_assistant.db_init

People and policies come from backend/sample_data.json, which git ignores
(copy sample_data.example.json to start). Policy forms and endorsements come
from the catalog, policy_docs/seed_forms_endorsements.json. Forms and
endorsements that left the catalog (such as the old HO-3 codes) are deleted
once no policy uses them.

Safe to run more than once: tables use IF NOT EXISTS, and sample rows are
upserted, so editing sample_data.json and re-running updates them.
Claims, escalations and existing user accounts are never touched.

If DEMO_PASSWORD, DEMO_SECURITY_ANSWER_1 and DEMO_SECURITY_ANSWER_2 are set,
it also creates the demo logins "priya" (PH-001) and "sam" (PH-002). Dana
(PH-003) is left for you to register through the sign-up page.
"""

from __future__ import annotations

import os
from pathlib import Path

from claims_assistant.config import ConfigError, get_database_url
from claims_assistant.catalog import get_catalog
from claims_assistant.store import load_sample_data, sample_data_path

SCHEMA_SQL = Path(__file__).parent / "sql" / "schema.sql"


def init_db(pool, data: dict) -> None:
    with pool.connection() as conn, conn.transaction():
        conn.execute(SCHEMA_SQL.read_text(encoding="utf-8"))

        catalog = get_catalog()
        for code, form in catalog.forms.items():
            conn.execute(
                """
                insert into policy_forms (form_code, name, description, covered_perils)
                values (%s, %s, %s, %s)
                on conflict (form_code) do update
                set name = excluded.name, description = excluded.description,
                    covered_perils = excluded.covered_perils
                """,
                (code, form.name, form.description, list(form.covered_perils)),
            )

        for code, e in catalog.endorsements.items():
            conn.execute(
                """
                insert into endorsements (code, name, description, adds_perils, state)
                values (%s, %s, %s, %s, %s)
                on conflict (code) do update
                set name = excluded.name, description = excluded.description,
                    adds_perils = excluded.adds_perils, state = excluded.state
                """,
                (code, e.name, e.description, list(e.adds_perils), e.state),
            )

        for h in data["policyholders"]:
            conn.execute(
                """
                insert into policyholders (policyholder_id, first_name, last_name, date_of_birth)
                values (%(policyholder_id)s, %(first_name)s, %(last_name)s, %(date_of_birth)s)
                on conflict (policyholder_id) do update
                set first_name = excluded.first_name, last_name = excluded.last_name,
                    date_of_birth = excluded.date_of_birth
                """,
                h,
            )

        for p in data["policies"]:
            conn.execute(
                """
                insert into policies (policy_number, policyholder_id, holder_name, property_address,
                                      form_code, form_edition, status, effective_date, expiry_date,
                                      deductible_usd, coverage_a_usd)
                values (%(policy_number)s, %(policyholder_id)s, %(holder_name)s, %(property_address)s,
                        %(form_code)s, %(form_edition)s, %(status)s, %(effective_date)s, %(expiry_date)s,
                        %(deductible_usd)s, %(coverage_a_usd)s)
                on conflict (policy_number) do update
                set policyholder_id = excluded.policyholder_id, holder_name = excluded.holder_name,
                    property_address = excluded.property_address, form_code = excluded.form_code,
                    form_edition = excluded.form_edition, status = excluded.status,
                    effective_date = excluded.effective_date, expiry_date = excluded.expiry_date,
                    deductible_usd = excluded.deductible_usd, coverage_a_usd = excluded.coverage_a_usd
                """,
                p,
            )
            conn.execute("delete from policy_endorsements where policy_number = %s", (p["policy_number"],))
            for code in p["endorsements"]:
                conn.execute(
                    "insert into policy_endorsements (policy_number, endorsement_code) values (%s, %s)",
                    (p["policy_number"], code),
                )

        # Old codes (HO-3, HO 04 54, ...) that no policy uses any more.
        conn.execute(
            """
            delete from endorsements e
            where e.code <> all(%s)
              and not exists (select 1 from policy_endorsements pe where pe.endorsement_code = e.code)
            """,
            (list(catalog.endorsements),),
        )
        conn.execute(
            """
            delete from policy_forms f
            where f.form_code <> all(%s)
              and not exists (select 1 from policies p where p.form_code = f.form_code)
            """,
            (list(catalog.forms),),
        )


def main() -> None:
    if not get_database_url():
        raise SystemExit("DATABASE_URL is not set. Add your Neon connection string to backend/.env.")

    path = sample_data_path()
    if not path.exists():
        raise SystemExit(
            f"{path} not found. Copy sample_data.example.json to sample_data.json and fill in "
            "your demo people and policies (git ignores it)."
        )
    try:
        data = load_sample_data(path)
    except ValueError as exc:
        raise SystemExit(f"Sample data error: {exc}") from None

    from claims_assistant.db import get_pool, get_repo

    try:
        pool = get_pool()
    except ConfigError as exc:
        raise SystemExit(f"Config error: {exc}") from None

    init_db(pool, data)

    password = os.getenv("DEMO_PASSWORD", "").strip()
    if password:
        from claims_assistant.auth import seed_demo_users

        try:
            created = seed_demo_users(
                get_repo(), password,
                os.getenv("DEMO_SECURITY_ANSWER_1", ""), os.getenv("DEMO_SECURITY_ANSWER_2", ""),
            )
        except ValueError as exc:
            raise SystemExit(f"Demo accounts not created: {exc}") from None
        print("Demo logins created:", ", ".join(created) if created else "none (they already exist)")
    else:
        print("DEMO_PASSWORD not set, so no demo logins were created.")

    with pool.connection() as conn:
        counts = conn.execute(
            """
            select (select count(*) from policy_forms) as policy_forms,
                   (select count(*) from policyholders) as policyholders,
                   (select count(*) from users) as users,
                   (select count(*) from endorsements) as endorsements,
                   (select count(*) from policies) as policies,
                   (select count(*) from policy_endorsements) as policy_endorsements,
                   (select count(*) from claims) as claims,
                   (select count(*) from escalations) as escalations
            """
        ).fetchone()
    print("Tables ready:", ", ".join(f"{k}={v}" for k, v in counts.items()))

    print(f"\nLoaded from {path}:")
    for p in data["policies"]:
        print(
            f"  {p['policy_number']:10} {p['policyholder_id']}  {p['holder_name']:16} "
            f"{p['form_code']} {p['form_edition']}  {p['status']:8} {', '.join(p['endorsements']) or '-'}"
        )


if __name__ == "__main__":
    main()
