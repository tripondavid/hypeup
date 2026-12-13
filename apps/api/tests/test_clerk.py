"""Clerk sign-in (fork). A locally generated RSA key stands in for Clerk's signing key: no network call is made."""
import base64
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from hypeup_api import clerk

from .test_m1 import EVENT, auth, make

HOST = "fancy-lion-12.clerk.accounts.dev"
PK = "pk_test_" + base64.b64encode(f"{HOST}$".encode()).decode().rstrip("=")
WEB = "https://hypeup-woad.vercel.app"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwks:
    def __init__(self, *_, **__):
        pass

    def get_signing_key_from_jwt(self, token):
        return type("Key", (), {"key": KEY.public_key()})()


@pytest.fixture()
def clerk_app(tmp_path, monkeypatch):
    monkeypatch.setattr(clerk.jwt, "PyJWKClient", FakeJwks)
    clerk._jwks.cache_clear()
    return make(tmp_path, clerk_publishable_key=PK, cors_origins=[WEB], demo_login=False)


def token(sub="user_2abcCLERK", iss=f"https://{HOST}", azp=WEB, exp_in=60, key=KEY):
    now = int(time.time())
    claims = {"sub": sub, "iss": iss, "iat": now, "nbf": now, "exp": now + exp_in, "sid": "sess_1"}
    if azp:
        claims["azp"] = azp
    return {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256", headers={"kid": "ins_1"})}


def test_issuer_from_publishable_key():
    assert clerk.issuer(PK) == f"https://{HOST}"
    assert clerk.issuer("") is None and clerk.issuer("pk_test_!!!") is None


def test_new_clerk_user_must_choose_a_role_then_can_work(clerk_app):
    client, _ = clerk_app
    first = client.get("/me", headers=token())
    assert first.status_code == 409 and first.json()["error"]["code"] == "ONBOARDING_REQUIRED"
    made = client.post("/auth/onboard", headers=token(), json={"role": "BRAND", "displayName": "Acme Drinks"})
    assert made.status_code == 201 and made.json()["user"] == {"id": "user_2abcCLERK", "role": "BRAND", "displayName": "Acme Drinks"}
    assert client.get("/me", headers=token()).json()["user"]["role"] == "BRAND"
    assert client.get("/campaigns?mine=true", headers=token()).json() == []
    again = client.post("/auth/onboard", headers=token(), json={"role": "INFLUENCER", "displayName": "x"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "ALREADY_ONBOARDED"  # role can't change


def test_influencer_starts_with_an_empty_profile(clerk_app):
    client, _ = clerk_app
    made = client.post("/auth/onboard", headers=token("user_inf"), json={"role": "INFLUENCER", "displayName": "Mara Ionescu"}).json()
    profile = made["influencer"]
    assert profile["tags"] == [] and profile["followers"] == 0 and profile["handle"].startswith("@maraionescu.")
    assert client.get("/campaigns", headers=token("user_inf")).status_code == 200
    assert client.get("/oauth/tiktok/status", headers=token("user_inf")).json()["connected"] is False


@pytest.mark.parametrize("bad", [
    {"exp_in": -120},                                   # expired
    {"iss": "https://evil.clerk.accounts.dev"},         # another Clerk instance
    {"azp": "https://evil.example"},                    # issued for another website
    {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},  # not signed by Clerk
])
def test_bad_clerk_tokens_are_refused(clerk_app, bad):
    client, _ = clerk_app
    response = client.get("/me", headers=token(**bad))
    assert response.status_code == 401 and response.json()["error"]["code"] == "UNAUTHORIZED"


def test_demo_login_is_off_on_a_public_deployment(clerk_app, tmp_path):
    client, app = clerk_app
    refused = client.post("/auth/login", json={"userId": "usr_brand_volt"})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "DEMO_LOGIN_DISABLED"
    from hypeup_api.auth import make_token
    forged = {"Authorization": "Bearer " + make_token("usr_brand_volt", app.state.settings.token_secret)}
    assert client.get("/me", headers=forged).status_code == 401  # old demo tokens stop working too
    assert client.get("/auth/config").json() == {"clerk": True, "demoLogin": False, "syntheticDemo": False}


def test_demo_login_still_works_locally(tmp_path):
    client, _ = make(tmp_path)  # defaults: no Clerk, demo login on
    assert client.get("/me", headers=auth(client, "usr_brand_volt")).json()["user"]["id"] == "usr_brand_volt"
    assert client.get("/auth/config").json() == {"clerk": False, "demoLogin": True, "syntheticDemo": False}


def test_clerk_brand_owns_only_its_events(clerk_app):
    client, _ = clerk_app
    client.post("/auth/onboard", headers=token(), json={"role": "BRAND", "displayName": "Acme"})
    assert client.get(f"/campaigns/{EVENT}/ledger", headers=token()).status_code == 403  # the seeded VOLT event
