-- claims-assistant business tables. Safe to run more than once.
-- LangGraph's own tables (checkpoints*, store*) are created separately by
-- PostgresSaver.setup() and PostgresStore.setup() when the backend starts.

create table if not exists policy_forms (
    form_code       text primary key,              -- e.g. CA-HO3
    name            text not null,
    description     text not null,
    covered_perils  text[] not null
);

create table if not exists endorsements (
    code            text primary key,              -- e.g. CA-EQ1
    name            text not null,
    description     text not null,
    adds_perils     text[] not null default '{}'   -- perils this endorsement adds to the form
);

-- Set for state amendatory endorsements (CA-IL1: IL), which apply by where the home is.
alter table endorsements add column if not exists state text;

-- The people who hold policies. Registration checks last name and date of
-- birth against this table (and the ZIP against the policy's address).
create table if not exists policyholders (
    policyholder_id text primary key,              -- e.g. PH-001
    first_name      text not null,
    last_name       text not null,
    date_of_birth   date not null
);

-- Login accounts. One per policyholder. Passwords and security answers are
-- stored only as Argon2 hashes.
create table if not exists users (
    user_id               bigint generated always as identity primary key,
    username              text not null,
    password_hash         text not null,
    role                  text not null default 'user',  -- only 'user' today; room for staff roles later
    policyholder_id       text unique,                   -- set for role 'user'
    security_q1           text not null,                 -- question id, see auth.SECURITY_QUESTIONS
    security_a1_hash      text not null,
    security_q2           text not null,
    security_a2_hash      text not null,
    token_version         integer not null default 0,    -- bumped on password reset: signs out old logins
    failed_logins         integer not null default 0,
    login_locked_until    timestamptz,
    failed_resets         integer not null default 0,
    reset_locked_until    timestamptz,
    created_at            timestamptz not null default now()
);

-- Usernames are unique ignoring case ("Dana" and "dana" are the same user).
create unique index if not exists users_username_lower_idx on users (lower(username));

create table if not exists policies (
    policy_number    text primary key,
    policyholder_id  text not null,
    holder_name      text not null,
    property_address text not null,
    form_code        text not null references policy_forms (form_code),
    status           text not null check (status in ('active', 'lapsed', 'cancelled')),
    effective_date   date not null,
    expiry_date      date not null,
    deductible_usd   numeric(12, 2) not null
);

create index if not exists policies_policyholder_idx on policies (policyholder_id);

-- Which edition of the form applies to this policy period, e.g. CA-HO5 07-26 (CA-CHG1 4.2).
alter table policies add column if not exists form_edition text;
-- Dwelling limit, shown on the declarations page when known.
alter table policies add column if not exists coverage_a_usd numeric(12, 2);

-- Which endorsements are attached to which policy (many-to-many).
create table if not exists policy_endorsements (
    policy_number    text not null references policies (policy_number) on delete cascade,
    endorsement_code text not null references endorsements (code),
    primary key (policy_number, endorsement_code)
);

create sequence if not exists claim_seq;

create table if not exists claims (
    claim_id                text primary key default ('CLM-' || lpad(nextval('claim_seq')::text, 6, '0')),
    policyholder_id         text not null,
    policy_number           text not null references policies (policy_number),
    loss_date               date not null,
    loss_type               text not null,
    location                text not null,
    description             text not null,
    estimated_loss_usd      numeric(12, 2) not null,
    injuries_or_third_party boolean not null,
    contact_phone           text not null,
    contact_email           text,
    status                  text not null check (status in ('draft', 'pending_adjuster_review')),
    review_reasons          text[] not null default '{}',
    created_at              timestamptz not null default now()
);

create index if not exists claims_policyholder_idx on claims (policyholder_id);

create sequence if not exists escalation_seq;

create table if not exists escalations (
    escalation_id   text primary key default ('ESC-' || lpad(nextval('escalation_seq')::text, 6, '0')),
    policyholder_id text not null,
    claim_id        text references claims (claim_id),
    reason          text not null,
    all_reasons     text[],
    summary         text not null,
    source          text not null check (source in ('agent', 'system')),
    created_at      timestamptz not null default now()
);
