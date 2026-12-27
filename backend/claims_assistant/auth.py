"""Login for policyholders: register, sign in, forgot password, and who is signed in.

Libraries:
- pwdlib (Argon2) hashes passwords and security answers. Plain values are never stored.
- PyJWT signs the login token (HS256, key = JWT_SECRET). The browser sends it as
  `Authorization: Bearer <token>`. A cookie would not work: the frontend and API
  are on different sites (see README, "Login").
- slowapi limits attempts per IP address (set up in api.py).

Registration proves ownership of a policy with three facts the policyholder
knows: last name, date of birth and the property's ZIP code, plus the policy
number. Forgot password asks for last name, date of birth and the answers to the
two security questions chosen at registration.

Failed attempts are counted per account: 5 wrong passwords lock sign-in for 15
minutes, 5 failed resets lock password reset for 15 minutes.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pwdlib import PasswordHash
from pydantic import BaseModel, Field

from claims_assistant.store import UserExistsError, get_store, zip_from_address

# --- Security questions ---------------------------------------------------

# Stored by id, so the wording can change without breaking saved answers.
SECURITY_QUESTIONS: dict[str, str] = {
    "first_pet": "What was the name of your first pet?",
    "birth_city": "In what city were you born?",
    "first_school": "What was the name of your first school?",
    "childhood_street": "What street did you grow up on?",
    "first_car": "What was the make and model of your first car?",
    "favorite_teacher": "What was the last name of your favorite teacher?",
}

MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 15
ALGORITHM = "HS256"

# --- Hashing --------------------------------------------------------------

_hasher = PasswordHash.recommended()  # Argon2id with pwdlib's default cost
_dummy_hash: str | None = None


def normalize(text: str) -> str:
    """For names and security answers: ignore case and extra spaces."""
    return " ".join(text.split()).casefold()


def hash_secret(value: str) -> str:
    return _hasher.hash(value)


def verify_secret(value: str, hashed: str) -> bool:
    return _hasher.verify(value, hashed)


def _burn_time(value: str) -> None:
    """Spend the time of a real hash check when there is nothing to check, so
    response times don't reveal whether a username exists."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_secret("not-a-real-password")
    verify_secret(value, _dummy_hash)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_locked(locked_until: datetime | None) -> bool:
    return locked_until is not None and locked_until > _now()


def _minutes_left(locked_until: datetime) -> int:
    return max(1, -(-int((locked_until - _now()).total_seconds()) // 60))


def _failure_fields(count: int, prefix: str) -> dict[str, Any]:
    """New failure counter for "login" or "reset", locking at the limit."""
    count += 1
    if count >= MAX_FAILED_ATTEMPTS:
        return {f"failed_{prefix}s": 0, f"{prefix}_locked_until": _now() + timedelta(minutes=LOCK_MINUTES)}
    return {f"failed_{prefix}s": count}


# --- Request and response bodies -----------------------------------------

Username = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9._-]+$",
                 description="3-32 letters, digits, dots, dashes or underscores")
NewPassword = Field(min_length=8, max_length=128)
Answer = Field(min_length=1, max_length=100)


class RegisterRequest(BaseModel):
    policy_number: str = Field(min_length=1, max_length=32)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    zip_code: str = Field(pattern=r"^\d{5}(-\d{4})?$")
    username: str = Username
    password: str = NewPassword
    security_question_1: str
    security_answer_1: str = Answer
    security_question_2: str
    security_answer_2: str = Answer


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class ResetQuestionsRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)


class ResetPasswordRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    security_answer_1: str = Answer
    security_answer_2: str = Answer
    new_password: str = NewPassword


class Question(BaseModel):
    id: str
    text: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds


class PolicySummary(BaseModel):
    policy_number: str
    property_address: str
    form_code: str
    form_name: str
    status: str


class MeResponse(BaseModel):
    username: str
    role: str
    policyholder_id: str | None
    first_name: str
    last_name: str
    policies: list[PolicySummary]


# --- Who is signed in -------------------------------------------------------


@dataclass(frozen=True)
class CurrentUser:
    user_id: int
    username: str
    role: str
    policyholder_id: str | None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


class Auth:
    """Token settings plus the FastAPI dependencies and routes that use them."""

    def __init__(self, secret: str, token_minutes: int) -> None:
        self.secret = secret
        self.token_minutes = token_minutes
        bearer = HTTPBearer(auto_error=False)  # also adds "Authorize" to /docs

        def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> CurrentUser:
            """Any signed-in user. 401 without a valid token."""
            if creds is None or creds.scheme.lower() != "bearer" or not creds.credentials:
                raise _unauthorized("Please sign in.")
            return self.user_from_token(creds.credentials)

        def current_policyholder(user: CurrentUser = Depends(current_user)) -> str:
            """The signed-in policyholder's id, for the chat endpoints."""
            if user.role != "user" or not user.policyholder_id:
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Only policyholders can use the claims chat.")
            return user.policyholder_id

        self.current_user = current_user
        self.current_policyholder = current_policyholder

    # Tokens

    def issue_token(self, user: dict[str, Any]) -> TokenResponse:
        now = _now()
        payload = {
            "sub": str(user["user_id"]),
            "role": user["role"],
            "phid": user["policyholder_id"],
            "ver": user["token_version"],
            "iat": now,
            "exp": now + timedelta(minutes=self.token_minutes),
        }
        token = jwt.encode(payload, self.secret, algorithm=ALGORITHM)
        return TokenResponse(access_token=token, expires_in=self.token_minutes * 60)

    def user_from_token(self, token: str) -> CurrentUser:
        try:
            payload = jwt.decode(token, self.secret, algorithms=[ALGORITHM], options={"require": ["exp", "sub"]})
        except jwt.ExpiredSignatureError:
            raise _unauthorized("Your session has expired. Please sign in again.") from None
        except jwt.InvalidTokenError:
            raise _unauthorized("Please sign in again.") from None

        # Check the account still exists and the password hasn't been reset
        # since this token was issued (a reset bumps token_version).
        try:
            user = get_store().get_user(int(payload["sub"]))
        except ValueError:
            user = None
        if user is None or user["token_version"] != payload.get("ver"):
            raise _unauthorized("Please sign in again.")
        return CurrentUser(user["user_id"], user["username"], user["role"], user["policyholder_id"])

    # Routes

    def router(self, limiter) -> APIRouter:
        router = APIRouter(tags=["auth"])

        @router.get("/auth/security-questions", response_model=list[Question])
        def security_questions() -> list[Question]:
            return [Question(id=k, text=v) for k, v in SECURITY_QUESTIONS.items()]

        @router.post("/auth/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
        @limiter.limit("5/minute")
        def register(request: Request, body: RegisterRequest) -> TokenResponse:
            q1, q2 = body.security_question_1, body.security_question_2
            if q1 not in SECURITY_QUESTIONS or q2 not in SECURITY_QUESTIONS:
                raise HTTPException(422, detail="Pick both security questions from the list.")
            if q1 == q2:
                raise HTTPException(422, detail="Pick two different security questions.")
            a1, a2 = normalize(body.security_answer_1), normalize(body.security_answer_2)
            if not a1 or not a2:
                raise HTTPException(422, detail="Answer both security questions.")

            repo = get_store()
            policy = repo.get_policy(body.policy_number)
            holder = repo.get_policyholder(policy.policyholder_id) if policy else None
            matches = (
                holder is not None
                and normalize(body.last_name) == normalize(holder["last_name"])
                and body.date_of_birth == holder["date_of_birth"]
                and body.zip_code[:5] == zip_from_address(policy.property_address)
            )
            if not matches:
                # One message for every mismatch, so it can't be used to find
                # out which policy numbers exist.
                raise HTTPException(
                    400, detail="We couldn't match those details to a policy. Check them against your policy documents."
                )

            try:
                user = repo.create_user({
                    "username": body.username,
                    "password_hash": hash_secret(body.password),
                    "policyholder_id": policy.policyholder_id,
                    "security_q1": q1,
                    "security_a1_hash": hash_secret(a1),
                    "security_q2": q2,
                    "security_a2_hash": hash_secret(a2),
                })
            except UserExistsError as exc:
                if exc.field == "username":
                    raise HTTPException(409, detail="That username is taken. Choose another.") from None
                raise HTTPException(
                    409, detail="An account already exists for this policyholder. Sign in, or use Forgot password."
                ) from None
            return self.issue_token(user)

        @router.post("/auth/login", response_model=TokenResponse)
        @limiter.limit("10/minute")
        def login(request: Request, body: LoginRequest) -> TokenResponse:
            repo = get_store()
            user = repo.get_user_by_username(body.username)
            if user is None:
                _burn_time(body.password)
                raise _unauthorized("Incorrect username or password.")
            if _is_locked(user["login_locked_until"]):
                minutes = _minutes_left(user["login_locked_until"])
                raise HTTPException(429, detail=f"Too many failed attempts. Try again in {minutes} minutes, or reset your password.")
            if not verify_secret(body.password, user["password_hash"]):
                repo.update_user(user["user_id"], _failure_fields(user["failed_logins"], "login"))
                raise _unauthorized("Incorrect username or password.")
            if user["failed_logins"] or user["login_locked_until"]:
                repo.update_user(user["user_id"], {"failed_logins": 0, "login_locked_until": None})
            return self.issue_token(user)

        @router.post("/auth/forgot-password/questions", response_model=list[Question])
        @limiter.limit("10/minute")
        def reset_questions(request: Request, body: ResetQuestionsRequest) -> list[Question]:
            """The two questions to answer. An unknown username gets two questions
            too (always the same two for that name), so this can't be used to
            check which usernames exist."""
            user = get_store().get_user_by_username(body.username)
            if user is not None:
                ids = [user["security_q1"], user["security_q2"]]
            else:
                ids = self._decoy_questions(body.username)
            return [Question(id=i, text=SECURITY_QUESTIONS.get(i, i)) for i in ids]

        @router.post("/auth/reset-password")
        @limiter.limit("5/minute")
        def reset_password(request: Request, body: ResetPasswordRequest) -> dict:
            repo = get_store()
            user = repo.get_user_by_username(body.username)
            failed = HTTPException(400, detail="Those details don't match our records.")
            if user is None:
                _burn_time(body.security_answer_1)
                raise failed
            if _is_locked(user["reset_locked_until"]):
                minutes = _minutes_left(user["reset_locked_until"])
                raise HTTPException(429, detail=f"Too many failed attempts. Try again in {minutes} minutes.")

            holder = repo.get_policyholder(user["policyholder_id"]) if user["policyholder_id"] else None
            # Check every answer (no early exit), so timing doesn't show which one was wrong.
            checks = [
                holder is not None and normalize(body.last_name) == normalize(holder["last_name"]),
                holder is not None and body.date_of_birth == holder["date_of_birth"],
                verify_secret(normalize(body.security_answer_1), user["security_a1_hash"]),
                verify_secret(normalize(body.security_answer_2), user["security_a2_hash"]),
            ]
            if not all(checks):
                repo.update_user(user["user_id"], _failure_fields(user["failed_resets"], "reset"))
                raise failed

            repo.update_user(user["user_id"], {
                "password_hash": hash_secret(body.new_password),
                "token_version": user["token_version"] + 1,  # signs out every existing login
                "failed_resets": 0,
                "reset_locked_until": None,
                "failed_logins": 0,
                "login_locked_until": None,
            })
            return {"message": "Password changed. Sign in with your new password."}

        @router.get("/me", response_model=MeResponse)
        def me(user: CurrentUser = Depends(self.current_user)) -> MeResponse:
            repo = get_store()
            holder = repo.get_policyholder(user.policyholder_id) if user.policyholder_id else None
            policies = repo.list_policies(user.policyholder_id) if user.policyholder_id else []
            return MeResponse(
                username=user.username,
                role=user.role,
                policyholder_id=user.policyholder_id,
                first_name=holder["first_name"] if holder else user.username,
                last_name=holder["last_name"] if holder else "",
                policies=[
                    PolicySummary(
                        policy_number=p.policy_number,
                        property_address=p.property_address,
                        form_code=p.form_code,
                        form_name=p.form_name,
                        status=p.status,
                    )
                    for p in policies
                ],
            )

        return router

    def _decoy_questions(self, username: str) -> list[str]:
        ids = sorted(SECURITY_QUESTIONS)
        digest = hmac.new(self.secret.encode(), normalize(username).encode(), hashlib.sha256).digest()
        first = digest[0] % len(ids)
        second = (first + 1 + digest[1] % (len(ids) - 1)) % len(ids)
        return [ids[first], ids[second]]


# --- Demo accounts ----------------------------------------------------------

# Accounts created by seed_demo_users(). Dana (PH-003) is left free so you can
# try registration yourself.
DEMO_ACCOUNTS = [
    {"username": "priya", "policyholder_id": "PH-001"},
    {"username": "sam", "policyholder_id": "PH-002"},
]
DEMO_QUESTIONS = ("first_pet", "birth_city")


def seed_demo_users(repo, password: str, answer_1: str, answer_2: str) -> list[str]:
    """Create the demo accounts that don't exist yet. Returns the usernames created.

    The password and answers come from the environment (DEMO_PASSWORD,
    DEMO_SECURITY_ANSWER_1, DEMO_SECURITY_ANSWER_2), never from code, because the
    sample policyholders' names and birth dates are in this repo for anyone to read.
    """
    if len(password) < 8:
        raise ValueError("DEMO_PASSWORD must be at least 8 characters.")
    if not normalize(answer_1) or not normalize(answer_2):
        raise ValueError("DEMO_SECURITY_ANSWER_1 and DEMO_SECURITY_ANSWER_2 must be set.")
    created = []
    for account in DEMO_ACCOUNTS:
        if repo.get_user_by_username(account["username"]) is not None:
            continue
        try:
            repo.create_user({
                **account,
                "password_hash": hash_secret(password),
                "security_q1": DEMO_QUESTIONS[0],
                "security_a1_hash": hash_secret(normalize(answer_1)),
                "security_q2": DEMO_QUESTIONS[1],
                "security_a2_hash": hash_secret(normalize(answer_2)),
            })
        except UserExistsError:
            continue  # that policyholder already registered under another username
        created.append(account["username"])
    return created
