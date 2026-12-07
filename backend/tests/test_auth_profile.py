"""Signup, login, token handling, profile validation (fake DB)."""
GOOD = {"full_name": " Ayush S ", "email": "Ayush@Test.com",
        "password": "abcd1234", "gate_paper": "cs"}
API = "/api/v1"


def signup(client, **over):
    return client.post(f"{API}/auth/signup", json={**GOOD, **over})


def headers(client):
    token = signup(client).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_signup_normalises_email(client):
    r = signup(client)
    assert r.status_code == 200
    assert r.json()["student"]["email"] == "ayush@test.com"


def test_signup_rejects_bad_input(client):
    for bad in [{"password": "abc12"}, {"password": "abcdefgh"},
                {"email": "nope"}, {"gate_paper": "ME"},
                {"password": "a1" * 40}]:
        r = signup(client, **{"email": "b@x.com", **bad})
        assert r.status_code == 400, bad


def test_duplicate_email_any_case(client):
    assert signup(client).status_code == 200
    assert signup(client, email="AYUSH@test.com").status_code == 400


def test_login_case_insensitive_and_same_error(client):
    signup(client)
    ok = client.post(f"{API}/auth/login",
                     json={"email": "AYUSH@TEST.COM", "password": "abcd1234"})
    assert ok.status_code == 200
    wrong = client.post(f"{API}/auth/login",
                        json={"email": "ayush@test.com", "password": "wrong"})
    unknown = client.post(f"{API}/auth/login",
                          json={"email": "nobody@test.com", "password": "wrong1234"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_login_throttle(client):
    signup(client)
    for _ in range(9):
        r = client.post(f"{API}/auth/login",
                        json={"email": "ayush@test.com", "password": "wrong"})
    assert r.status_code == 429
    r = client.post(f"{API}/auth/login",
                    json={"email": "ayush@test.com", "password": "abcd1234"})
    assert r.status_code == 429


def test_token_only_from_header(client):
    token = signup(client).json()["token"]
    assert client.get(f"{API}/auth/me",
                      headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert client.get(f"{API}/auth/me?token={token}").status_code == 401
    assert client.get(f"{API}/auth/me").status_code == 401
    assert client.get(f"{API}/auth/me",
                      headers={"Authorization": "Bearer abc"}).status_code == 401


def test_protected_routes_need_token(client):
    for method, path in [("get", "/recommend"),
                         ("get", "/choice-filing/round-list"),
                         ("get", "/choice-filing/part1"),
                         ("get", "/profile")]:
        assert getattr(client, method)(API + path).status_code == 401, path


def test_gate_validation(client):
    h = headers(client)
    g = {"gate_score": 612.5, "gate_year": 2026, "gate_air": None,
         "category": "OBC"}
    assert client.post(f"{API}/profile/gate", json=g, headers=h).status_code == 200
    for bad in [{"gate_score": 0}, {"gate_score": 5000},
                {"category": "GENERAL"}, {"gate_year": 1999}, {"gate_air": 0}]:
        r = client.post(f"{API}/profile/gate", json={**g, **bad}, headers=h)
        assert r.status_code == 422, bad


def test_validation_detail_is_a_string(client):
    h = headers(client)
    r = client.post(f"{API}/profile/gate",
                    json={"gate_score": None, "gate_year": 2026,
                          "category": "OBC"}, headers=h)
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], str)


def test_profile_completes_after_all_steps(client):
    h = headers(client)
    steps = [
        ("gate", {"gate_score": 612.5, "gate_year": 2026, "gate_air": None,
                  "category": "OBC"}),
        ("personal", {"gender": "Male", "pwd_status": False,
                      "domicile_state": "Assam"}),
        ("branches", {"priorities": ["CSE", "AI"], "any_branch": False,
                      "strict_filter": False}),
        ("location", {"preferred_region": "Any", "states_to_avoid": []}),
    ]
    for name, body in steps:
        assert client.post(f"{API}/profile/{name}", json=body,
                           headers=h).status_code == 200, name
    cons = {"risk_appetite": "Moderate", "mtech_goal": "Industry",
            "fee_budget": 150000, "hostel_needed": True, "has_backlogs": False}
    r = client.post(f"{API}/profile/constraints", json=cons, headers=h)
    assert r.status_code == 200 and r.json()["profile_complete"] is True
    assert client.post(f"{API}/profile/constraints",
                       json={**cons, "risk_appetite": "YOLO"},
                       headers=h).status_code == 422
    assert client.post(f"{API}/profile/constraints",
                       json={**cons, "fee_budget": -5},
                       headers=h).status_code == 422


def test_too_many_branches_rejected(client):
    h = headers(client)
    r = client.post(f"{API}/profile/branches", json={"priorities": ["x"] * 20},
                    headers=h)
    assert r.status_code == 400


def test_cors_allows_dev_origin_only(client):
    ok = client.options(f"{API}/profile", headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "GET",
        "Access-Control-Request-Headers": "authorization"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    bad = client.options(f"{API}/profile", headers={
        "Origin": "http://evil.com", "Access-Control-Request-Method": "GET"})
    assert bad.headers.get("access-control-allow-origin") is None


def test_every_state_with_an_nit_gets_a_home_nit(client):
    h = headers(client)
    for state, nit in [("Jammu and Kashmir", "NIT Srinagar"),
                       ("Puducherry", "NIT Puducherry"),
                       ("Arunachal Pradesh", "NIT Arunachal Pradesh"),
                       ("Assam", "NIT Silchar")]:
        r = client.post(f"{API}/profile/personal", json={
            "gender": "Male", "pwd_status": False, "domicile_state": state},
            headers=h)
        assert r.status_code == 200
        assert r.json()["home_state_advantage"].endswith(nit), state
