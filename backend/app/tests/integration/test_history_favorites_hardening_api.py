"""Integration tests for history filtering/pagination, favorites CRUD, rate limits, cache isolation, and hardening."""

from datetime import date, datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.cache import AppCache
from app.dependencies import get_app_settings
from app.models.recognition import Recognition, RecognitionMatch
from app.models.song import Song
from app.models.user import User

AUTH_PREFIX = "/api/v1/auth"
HISTORY_PREFIX = "/api/v1/history"
FAVORITES_PREFIX = "/api/v1/favorites"
SONGS_PREFIX = "/api/v1/songs"
REC_PREFIX = "/api/v1/recognitions"


def _register_user(client: TestClient, db_session: Session, label: str = "hist") -> tuple[dict[str, str], User]:
    email = f"{label}.{uuid.uuid4().hex[:8]}@example.com"
    resp = client.post(
        f"{AUTH_PREFIX}/register",
        json={"full_name": f"User {label}", "email": email, "password": "HardPass123!"},
    )
    assert resp.status_code == 201
    token = resp.json()["tokens"]["access_token"]
    user_id = uuid.UUID(resp.json()["user"]["id"])
    user = db_session.get(User, user_id)
    assert user is not None
    return {"Authorization": f"Bearer {token}"}, user


def test_history_pagination_sorting_search_date_filter_and_ownership(
    client: TestClient,
    db_session: Session,
) -> None:
    """History endpoints support pagination, newest/oldest sort, status, search, date bounds, and deletion."""
    assert client.get(HISTORY_PREFIX).status_code == 401

    headers_a, user_a = _register_user(client, db_session, "hista")
    headers_b, user_b = _register_user(client, db_session, "histb")

    song1 = Song(title="Bohemian Sunset", artist="Aqua Band", isrc=f"UST1{uuid.uuid4().hex[:8].upper()}")
    song2 = Song(title="Night Drive", artist="Pulse Trio", isrc=f"UST2{uuid.uuid4().hex[:8].upper()}")
    db_session.add_all([song1, song2])
    db_session.flush()

    now = datetime.now(timezone.utc)
    rec_old = Recognition(
        user_id=user_a.id,
        input_type="upload",
        original_filename="old.wav",
        status="matched",
        provider="audd",
        created_at=now - timedelta(days=5),
        recognized_at=now - timedelta(days=5),
    )
    rec_mid = Recognition(
        user_id=user_a.id,
        input_type="upload",
        original_filename="mid.wav",
        status="no_match",
        provider="audd",
        created_at=now - timedelta(days=2),
        recognized_at=now - timedelta(days=2),
    )
    rec_new = Recognition(
        user_id=user_a.id,
        input_type="upload",
        original_filename="new.wav",
        status="matched",
        provider="acrcloud",
        created_at=now,
        recognized_at=now,
    )
    rec_other_user = Recognition(
        user_id=user_b.id,
        input_type="upload",
        original_filename="secret_b.wav",
        status="matched",
        provider="audd",
    )
    db_session.add_all([rec_old, rec_mid, rec_new, rec_other_user])
    db_session.flush()

    db_session.add_all(
        [
            RecognitionMatch(recognition_id=rec_old.id, song_id=song1.id, start_time=0.0, end_time=12.0, provider="audd"),
            RecognitionMatch(recognition_id=rec_new.id, song_id=song1.id, start_time=2.0, end_time=14.0, provider="acrcloud"),
            RecognitionMatch(recognition_id=rec_new.id, song_id=song2.id, start_time=15.0, end_time=28.0, provider="acrcloud"),
            RecognitionMatch(recognition_id=rec_other_user.id, song_id=song2.id, start_time=0.0, end_time=10.0, provider="audd"),
        ]
    )
    db_session.commit()

    # Paginated newest first
    p1 = client.get(f"{HISTORY_PREFIX}?limit=2&offset=0&sort_order=newest", headers=headers_a)
    assert p1.status_code == 200
    d1 = p1.json()
    assert d1["total"] == 3
    assert d1["page"] == 1
    assert d1["total_pages"] == 2
    assert d1["has_more"] is True
    assert [item["id"] for item in d1["items"]] == [str(rec_new.id), str(rec_mid.id)]
    # Multi-song match timestamps preserved without N+1 failures
    assert len(d1["items"][0]["matches"]) == 2
    assert d1["items"][0]["matches"][1]["start_time"] == 15.0

    # Oldest first page 2
    p2 = client.get(f"{HISTORY_PREFIX}?limit=2&offset=2&sort_order=oldest", headers=headers_a)
    assert p2.status_code == 200
    d2 = p2.json()
    assert d2["has_more"] is False
    assert [item["id"] for item in d2["items"]] == [str(rec_new.id)]

    # Status filter
    no_match = client.get(f"{HISTORY_PREFIX}?status=no_match", headers=headers_a)
    assert no_match.status_code == 200
    assert [item["id"] for item in no_match.json()["items"]] == [str(rec_mid.id)]

    # Search by title or artist (only user_a records, never user_b)
    by_artist = client.get(f"{HISTORY_PREFIX}?search=Pulse%20Trio", headers=headers_a)
    assert by_artist.status_code == 200
    assert [item["id"] for item in by_artist.json()["items"]] == [str(rec_new.id)]

    # Date filter (UTC date matching rec_new only)
    today_iso = now.date().isoformat()
    by_date = client.get(f"{HISTORY_PREFIX}?date_from={today_iso}&date_to={today_iso}", headers=headers_a)
    assert by_date.status_code == 200
    assert [item["id"] for item in by_date.json()["items"]] == [str(rec_new.id)]

    # Cross-user single-item access & delete denied
    assert client.get(f"{HISTORY_PREFIX}/{rec_other_user.id}", headers=headers_a).status_code == 403
    assert client.delete(f"{HISTORY_PREFIX}/{rec_other_user.id}", headers=headers_a).status_code == 403

    # Cache hit on GET /history/{id}, then delete invalidates both detail and list cache
    assert client.get(f"{HISTORY_PREFIX}/{rec_mid.id}", headers=headers_a).status_code == 200
    del_resp = client.delete(f"{HISTORY_PREFIX}/{rec_mid.id}", headers=headers_a)
    assert del_resp.status_code == 200
    assert client.get(f"{HISTORY_PREFIX}/{rec_mid.id}", headers=headers_a).status_code == 404

    after_del = client.get(HISTORY_PREFIX, headers=headers_a)
    assert after_del.json()["total"] == 2


def test_favorites_crud_duplicates_ownership_and_deleted_song_graceful_handling(
    client: TestClient,
    db_session: Session,
) -> None:
    """Favorites CRUD enforces references, uniqueness, ownership, sorting, cache invalidation, and deleted songs."""
    assert client.get(FAVORITES_PREFIX).status_code == 401
    assert client.post(FAVORITES_PREFIX, json={"song_id": str(uuid.uuid4())}).status_code == 401

    headers_a, user_a = _register_user(client, db_session, "fava")
    headers_b, user_b = _register_user(client, db_session, "favb")

    song1 = Song(title="Fav Song One", artist="Fav Artist 1")
    song2 = Song(title="Fav Song Two", artist="Fav Artist 2")
    db_session.add_all([song1, song2])
    db_session.flush()

    rec_a = Recognition(user_id=user_a.id, input_type="upload", status="matched")
    rec_b = Recognition(user_id=user_b.id, input_type="upload", status="matched")
    db_session.add_all([rec_a, rec_b])
    db_session.commit()

    # Nonexistent song or cross-user recognition rejected
    assert client.post(FAVORITES_PREFIX, headers=headers_a, json={"song_id": str(uuid.uuid4())}).status_code == 404
    assert client.post(
        FAVORITES_PREFIX,
        headers=headers_a,
        json={"song_id": str(song1.id), "recognition_id": str(rec_b.id)},
    ).status_code == 403

    # Create two favorites for User A
    f1_resp = client.post(
        FAVORITES_PREFIX,
        headers=headers_a,
        json={"song_id": str(song1.id), "recognition_id": str(rec_a.id), "notes": "Great intro"},
    )
    assert f1_resp.status_code == 201
    fav1 = f1_resp.json()
    assert fav1["song_available"] is True
    assert fav1["song"]["title"] == "Fav Song One"
    assert fav1["recognition_id"] == str(rec_a.id)

    # Duplicate favorite rejected (409)
    dup_resp = client.post(
        FAVORITES_PREFIX,
        headers=headers_a,
        json={"song_id": str(song1.id)},
    )
    assert dup_resp.status_code == 409

    f2_resp = client.post(FAVORITES_PREFIX, headers=headers_a, json={"song_id": str(song2.id)})
    assert f2_resp.status_code == 201
    fav2_id = f2_resp.json()["id"]

    # Pagination & sorting (and User B sees empty list -> complete user isolation)
    list_a = client.get(f"{FAVORITES_PREFIX}?limit=1&offset=0&sort_order=newest", headers=headers_a)
    assert list_a.status_code == 200
    assert list_a.json()["total"] == 2
    assert list_a.json()["has_more"] is True
    assert len(list_a.json()["items"]) == 1

    list_b = client.get(FAVORITES_PREFIX, headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    # Simulate deleting song2 -> GET /favorites still succeeds gracefully with song_available=False + snapshot!
    db_session.delete(song2)
    db_session.commit()

    # Delete fav1 via API (also verifies cache invalidation on list after mutation)
    assert client.delete(f"{FAVORITES_PREFIX}/{fav1['id']}", headers=headers_b).status_code == 403
    assert client.delete(f"{FAVORITES_PREFIX}/{fav1['id']}", headers=headers_a).status_code == 200

    after_del = client.get(FAVORITES_PREFIX, headers=headers_a)
    assert after_del.status_code == 200
    assert after_del.json()["total"] == 1
    surviving = after_del.json()["items"][0]
    assert surviving["id"] == fav2_id
    assert surviving["song_available"] is False
    assert surviving["song"] is None
    assert surviving["song_snapshot"]["title"] == "Fav Song Two"


def test_rate_limit_enforcement_security_headers_and_cache_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    """Verify security headers, no-store on auth, HTTP 429 + Retry-After, spoofing protection, and user cache isolation."""
    # Override settings with tight login limit=2 and empty trusted_proxy_ips
    base_settings: Settings = client.app.dependency_overrides[get_app_settings]()  # type: ignore[union-attr]
    tight_settings = base_settings.model_copy(
        update={
            "rate_limit_enabled": True,
            "rate_limit_auth_login_limit": 2,
            "rate_limit_window_seconds": 60,
            "trusted_proxy_ips": [],
        }
    )
    client.app.dependency_overrides[get_app_settings] = lambda: tight_settings  # type: ignore[union-attr]

    # Security headers & no-store on /auth/login
    r1 = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": "nobody@example.com", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "1.1.1.1"},
    )
    assert r1.status_code == 401
    assert r1.headers["X-Content-Type-Options"] == "nosniff"
    assert r1.headers["X-Frame-Options"] == "DENY"
    assert r1.headers["Referrer-Policy"] == "no-referrer"
    assert "no-store" in r1.headers["Cache-Control"]

    # Attempt bypass with spoofed X-Forwarded-For -> ignored because trusted_proxy_ips=[]
    r2 = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": "nobody@example.com", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "2.2.2.2"},
    )
    assert r2.status_code == 401

    r3 = client.post(
        f"{AUTH_PREFIX}/login",
        json={"email": "nobody@example.com", "password": "WrongPassword1"},
        headers={"X-Forwarded-For": "3.3.3.3"},
    )
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"

    # Cross-user recognition cache key isolation
    headers_a, user_a = _register_user(client, db_session, "cachea")
    headers_b, _ = _register_user(client, db_session, "cacheb")
    rec_a = Recognition(user_id=user_a.id, input_type="upload", status="no_match")
    db_session.add(rec_a)
    db_session.commit()

    # Populate User A's cached recognition entry
    assert client.get(f"{HISTORY_PREFIX}/{rec_a.id}", headers=headers_a).status_code == 200
    # User B requesting the same recognition_id is still denied 403 and cannot hit User A's cache!
    assert client.get(f"{HISTORY_PREFIX}/{rec_a.id}", headers=headers_b).status_code == 403
    assert client.get(f"{REC_PREFIX}/{rec_a.id}", headers=headers_b).status_code == 403
