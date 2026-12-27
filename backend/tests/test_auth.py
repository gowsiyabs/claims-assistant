"""Register, sign in, forgot password, and tokens."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient

from claims_assistant.api import create_app
from claims_assistant.auth import MAX_FAILED_ATTEMPTS, seed_demo_users
from claims_assistant.store import reset_store
from tests.auth_helpers import PASSWORD, auth_headers, registration
from tests.test_agent import ScriptedModel

SECRET = "test-secret-that-is-at-least-32-characters-long"  # same as conftest.py


@pytest.fixture(autouse=True)
def fresh_store():
    return reset_store()


@pytest.fixture
def c():
    return TestClient(create_app(ScriptedModel(messages=iter([]))))


def login(c, username, password=PASSWORD):
    return c.post("/auth/login", json={"username": username, "password": password})


def reset_body(**overrides):
    body = {
        "username": "user-ph-003",
        "last_name": "Whitfield",
        "date_of_birth": "1991-01-27",
        "security_answer_1": "Biscuit",
        "security_answer_2": "Chennai",
        "new_password": "a brand new password",
    }
    body.update(overrides)
    return body


# --- Register ---------------------------------------------------------------


def test_register_signs_you_in_and_links_the_policyholder(c):
    r = c.post("/auth/register", json=registration("PH-003"))
    assert r.status_code == 201
    headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

    me = c.get("/me", headers=headers).json()
    assert me["policyholder_id"] == "PH-003"
    assert me["first_name"] == "Dana"
    assert me["role"] == "user"
    assert [p["policy_number"] for p in me["policies"]] == ["HOME-3001"]


def test_register_ignores_case_and_spaces_in_last_name_and_zip_plus_four(c):
    body = registration("PH-001", last_name="  raman ", zip_code="62704-1234", policy_number="home-2001")
    assert c.post("/auth/register", json=body).status_code == 201


@pytest.mark.parametrize("field,value", [
    ("last_name", "Smith"),
    ("date_of_birth", "1986-04-13"),
    ("zip_code", "62705"),
    ("policy_number", "HOME-9999"),
    ("policy_number", "HOME-2003"),  # a real policy, but someone else's
])
def test_register_rejects_details_that_dont_match_with_one_message(c, field, value):
    r = c.post("/auth/register", json=registration("PH-001", **{field: value}))
    assert r.status_code == 400
    assert r.json()["detail"].startswith("We couldn't match those details")


def test_one_account_per_policyholder(c):
    assert c.post("/auth/register", json=registration("PH-001")).status_code == 201
    r = c.post("/auth/register", json=registration("PH-001", username="priya2"))
    assert r.status_code == 409
    assert "already exists" in r.json()["detail"]


def test_username_must_be_unique_ignoring_case(c):
    assert c.post("/auth/register", json=registration("PH-001", username="Priya")).status_code == 201
    r = c.post("/auth/register", json=registration("PH-002", username="priya"))
    assert r.status_code == 409
    assert "username" in r.json()["detail"]


@pytest.mark.parametrize("overrides", [
    {"security_question_2": "first_pet"},           # same question twice
    {"security_question_1": "favorite_color"},      # not on the list
    {"security_answer_1": "   "},                   # blank answer
    {"password": "short"},                          # under 8 characters
    {"username": "has space"},
])
def test_register_validates_the_form(c, overrides):
    assert c.post("/auth/register", json=registration("PH-001", **overrides)).status_code == 422


def test_secrets_are_stored_only_as_hashes(c, fresh_store):
    c.post("/auth/register", json=registration("PH-003"))
    user = fresh_store.get_user_by_username("user-ph-003")
    stored = " ".join(str(v) for v in user.values())
    for secret in (PASSWORD, "Biscuit", "biscuit", "Chennai", "chennai"):
        assert secret not in stored
    assert user["password_hash"].startswith("$argon2")


# --- Sign in ----------------------------------------------------------------


def test_login_with_any_case_username(c):
    c.post("/auth/register", json=registration("PH-003"))
    assert login(c, "USER-PH-003").status_code == 200


def test_wrong_password_and_unknown_user_get_the_same_answer(c):
    c.post("/auth/register", json=registration("PH-003"))
    wrong = login(c, "user-ph-003", "not my password")
    unknown = login(c, "nobody", "not my password")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_too_many_wrong_passwords_lock_sign_in(c):
    c.post("/auth/register", json=registration("PH-003"))
    for _ in range(MAX_FAILED_ATTEMPTS):
        assert login(c, "user-ph-003", "wrong password").status_code == 401
    # Locked now, even with the right password.
    r = login(c, "user-ph-003")
    assert r.status_code == 429
    assert "Try again in 15 minutes" in r.json()["detail"]


def test_a_good_login_clears_earlier_failures(c, fresh_store):
    c.post("/auth/register", json=registration("PH-003"))
    for _ in range(MAX_FAILED_ATTEMPTS - 1):
        login(c, "user-ph-003", "wrong password")
    assert login(c, "user-ph-003").status_code == 200
    assert fresh_store.get_user_by_username("user-ph-003")["failed_logins"] == 0


def test_login_is_rate_limited_per_ip(c):
    statuses = [login(c, f"nobody{i}", "x").status_code for i in range(11)]
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429


# --- Tokens -----------------------------------------------------------------


def test_expired_token_is_refused(c, fresh_store):
    c.post("/auth/register", json=registration("PH-003"))
    user = fresh_store.get_user_by_username("user-ph-003")
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    token = jwt.encode({"sub": str(user["user_id"]), "role": "user", "phid": "PH-003", "ver": 0,
                        "iat": past - timedelta(hours=8), "exp": past}, SECRET, algorithm="HS256")
    r = c.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401
    assert "expired" in r.json()["detail"]


def test_token_signed_with_another_key_is_refused(c, fresh_store):
    c.post("/auth/register", json=registration("PH-003"))
    user = fresh_store.get_user_by_username("user-ph-003")
    forged = jwt.encode({"sub": str(user["user_id"]), "ver": 0,
                         "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                        "someone-elses-key-that-is-32-chars-long", algorithm="HS256")
    assert c.get("/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401


# --- Forgot password ----------------------------------------------------------


def test_reset_questions_are_the_ones_chosen_at_sign_up(c):
    c.post("/auth/register", json=registration("PH-003"))
    r = c.post("/auth/forgot-password/questions", json={"username": "user-ph-003"})
    assert [q["id"] for q in r.json()] == ["first_pet", "birth_city"]


def test_unknown_username_still_gets_two_stable_questions(c):
    first = c.post("/auth/forgot-password/questions", json={"username": "ghost"}).json()
    again = c.post("/auth/forgot-password/questions", json={"username": "ghost"}).json()
    assert len(first) == 2 and first[0]["id"] != first[1]["id"]
    assert first == again


def test_reset_password_then_sign_in_with_the_new_one(c):
    old_headers = auth_headers(c, "PH-003")
    # Answers ignore case and extra spaces.
    r = c.post("/auth/reset-password", json=reset_body(security_answer_1=" biscuit ", last_name="WHITFIELD"))
    assert r.status_code == 200

    assert login(c, "user-ph-003").status_code == 401
    assert login(c, "user-ph-003", "a brand new password").status_code == 200
    # Logins from before the reset are signed out.
    assert c.get("/me", headers=old_headers).status_code == 401


@pytest.mark.parametrize("overrides", [
    {"last_name": "Smith"},
    {"date_of_birth": "1991-01-28"},
    {"security_answer_1": "Rex"},
    {"security_answer_2": "Paris"},
    {"username": "nobody"},
])
def test_reset_fails_if_anything_is_wrong(c, overrides):
    c.post("/auth/register", json=registration("PH-003"))
    r = c.post("/auth/reset-password", json=reset_body(**overrides))
    assert r.status_code == 400
    assert r.json()["detail"] == "Those details don't match our records."
    assert login(c, "user-ph-003").status_code == 200  # old password still works


def test_too_many_failed_resets_lock_reset(fresh_store):
    c = TestClient(create_app(ScriptedModel(messages=iter([]))))
    c.post("/auth/register", json=registration("PH-003"))
    # Under the 5/minute IP limit, so this tests the per-account lock.
    fresh_store.update_user(fresh_store.get_user_by_username("user-ph-003")["user_id"], {"failed_resets": MAX_FAILED_ATTEMPTS - 1})
    assert c.post("/auth/reset-password", json=reset_body(security_answer_1="Rex")).status_code == 400
    r = c.post("/auth/reset-password", json=reset_body())  # right answers, but locked
    assert r.status_code == 429


# --- Demo accounts ------------------------------------------------------------


def test_demo_accounts_leave_dana_free_and_run_twice_safely(c, fresh_store):
    assert seed_demo_users(fresh_store, "demo-password", "Rex", "Austin") == ["priya", "sam"]
    assert seed_demo_users(fresh_store, "demo-password", "Rex", "Austin") == []
    assert login(c, "priya", "demo-password").status_code == 200
    assert login(c, "sam", "demo-password").status_code == 200
    assert c.post("/auth/register", json=registration("PH-003")).status_code == 201


def test_demo_accounts_need_a_real_password(fresh_store):
    with pytest.raises(ValueError):
        seed_demo_users(fresh_store, "short", "Rex", "Austin")
