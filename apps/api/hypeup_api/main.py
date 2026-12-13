"""HYPEUP api (SWE 2), port 8000. Routes follow contracts/api.md. Start with apps/api/run.sh (uvicorn --factory)."""
from __future__ import annotations

import mimetypes
from typing import Optional

from fastapi import Depends, FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from contracts.schemas import TAGS, Campaign, Influencer, User

from . import accounts, audit, clips, events, export, oauth, offers, payouts, prices, publish, results, submissions, suggestions, youtube_oauth
from .auth import current_user, get_store, make_token
from .config import Settings
from .errors import ApiError, install, not_found
from .seed import seed
from .store import Store


class LoginRequest(BaseModel):
    userId: str


class LoginResponse(BaseModel):
    token: str
    user: User


class MeResponse(BaseModel):
    user: User
    influencer: Optional[Influencer] = None
    platformFeePct: float = 10.0


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = Store(settings.database_path)
    seed(store)
    if settings.synthetic_demo:  # fictional brands, creators and videos for the jury demo (ids start with "syn")
        from . import synthetic
        synthetic.load(store, settings)
    store.sweepers.append(lambda: payouts.expire_waiting(store, settings))
    store.before_close.append(lambda campaign_id: payouts.final_checks(store, settings, campaign_id))
    audit.resume_unfinished(store, settings)
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)

    docs = settings.public_docs  # hidden on a public deployment (demo login off) unless PUBLIC_DOCS=true
    app = FastAPI(title="HYPEUP api", version="0.1.0", docs_url="/docs" if docs else None,
                  redoc_url="/redoc" if docs else None, openapi_url="/openapi.json" if docs else None)
    app.state.settings, app.state.store = settings, store
    install(app)
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                       allow_headers=["*"], expose_headers=["Accept-Ranges", "Content-Range", "Content-Length"])
    mimetypes.add_type("image/webp", ".webp")  # Windows doesn't know it
    app.mount("/media", StaticFiles(directory=settings.uploads_dir), name="media")

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "service": "api", "platformFeePct": float(settings.platform_fee_pct)}

    # ---- accounts
    @app.post("/auth/login", response_model=LoginResponse)
    def login(body: LoginRequest, store: Store = Depends(get_store)) -> LoginResponse:
        if not settings.demo_login:
            raise ApiError(403, "DEMO_LOGIN_DISABLED", "Demo accounts are only available locally. Sign in with your account.")
        user = store.get_user(body.userId)
        if user is None:
            raise ApiError(400, "UNKNOWN_USER", "No seeded account with this id (see contracts/fixtures/users.json)")
        return LoginResponse(token=make_token(user.id, settings.token_secret), user=user)

    @app.get("/me", response_model=MeResponse, response_model_exclude_none=True)
    def me(user: User = Depends(current_user), store: Store = Depends(get_store)) -> MeResponse:
        profiles = store.influencers_of_user(user.id) if user.role == "INFLUENCER" else []
        return MeResponse(user=user, influencer=profiles[0] if profiles else None,
                          platformFeePct=float(settings.platform_fee_pct))

    @app.get("/tags")
    def tags(_: User = Depends(current_user)) -> list[str]:
        return list(TAGS)

    app.include_router(events.router)
    app.include_router(submissions.router)
    app.include_router(offers.router)
    app.include_router(suggestions.router)
    app.include_router(prices.router)
    app.include_router(clips.router)
    app.include_router(oauth.router)
    app.include_router(youtube_oauth.router)
    app.include_router(publish.router)
    app.include_router(accounts.router)
    app.include_router(results.router)
    app.include_router(export.router)

    # ---- events: list and read (create, edit, close in events.py)
    @app.get("/campaigns", response_model=list[Campaign], response_model_exclude_none=True)
    def list_campaigns(mine: bool = False, user: User = Depends(current_user),
                       store: Store = Depends(get_store)) -> list[Campaign]:
        if mine:
            store.close_expired()
            if user.role != "BRAND":
                raise ApiError(400, "BAD_REQUEST", "mine=true is for brand accounts")
            return store.list_campaigns(brand_id=user.id)
        store.close_expired()
        return store.list_campaigns(status="OPEN") if user.role == "INFLUENCER" else store.list_campaigns()

    @app.get("/campaigns/{campaign_id}", response_model=Campaign, response_model_exclude_none=True)
    def get_campaign(campaign_id: str, _: User = Depends(current_user), store: Store = Depends(get_store)) -> Campaign:
        store.close_expired()
        return store.get_campaign(campaign_id) or _raise(not_found("Event"))

    # ---- influencers
    @app.get("/influencers", response_model=list[Influencer])
    def list_influencers(tag: Optional[str] = Query(default=None), zone: Optional[str] = Query(default=None),
                         _: User = Depends(current_user), store: Store = Depends(get_store)) -> list[Influencer]:
        return store.list_influencers(tag=tag, zone=zone)

    @app.get("/influencers/{influencer_id}", response_model=Influencer)
    def get_influencer(influencer_id: str, _: User = Depends(current_user),
                       store: Store = Depends(get_store)) -> Influencer:
        return store.get_influencer(influencer_id) or _raise(not_found("Influencer"))

    return app


def _raise(error: Exception):
    raise error

