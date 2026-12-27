"""Register and sign in the sample policyholders through the API."""

from fastapi.testclient import TestClient

PASSWORD = "correct horse battery"

# What each test policyholder would type on the sign-up page (tests/sample_data.json).
DETAILS = {
    "PH-001": {"policy_number": "HOME-2001", "last_name": "Raman", "date_of_birth": "1986-04-12", "zip_code": "62704"},
    "PH-002": {"policy_number": "HOME-2003", "last_name": "Okafor", "date_of_birth": "1979-09-03", "zip_code": "43215"},
    "PH-003": {"policy_number": "HOME-3001", "last_name": "Whitfield", "date_of_birth": "1991-01-27", "zip_code": "91105"},
}


def registration(policyholder_id: str, **overrides) -> dict:
    body = {
        **DETAILS[policyholder_id],
        "username": f"user-{policyholder_id.lower()}",
        "password": PASSWORD,
        "security_question_1": "first_pet",
        "security_answer_1": "Biscuit",
        "security_question_2": "birth_city",
        "security_answer_2": "Chennai",
    }
    body.update(overrides)
    return body


def auth_headers(client: TestClient, policyholder_id: str) -> dict[str, str]:
    """Register the policyholder (or sign in if already registered) and return
    the Authorization header."""
    body = registration(policyholder_id)
    r = client.post("/auth/register", json=body)
    if r.status_code == 409:
        r = client.post("/auth/login", json={"username": body["username"], "password": PASSWORD})
    assert r.status_code in (200, 201), r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
