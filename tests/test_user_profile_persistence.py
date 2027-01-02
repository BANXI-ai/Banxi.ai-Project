import base64

import pytest

from banxi.user_profile import (
    MAX_PROFILE_AVATAR_BYTES,
    load_persisted_profile,
    save_user_profile,
    validate_profile_avatar,
)


PNG = b"\x89PNG\r\n\x1a\n" + b"demo-image"


class FakeProfileStore:
    def __init__(self, row=None, error=None):
        self.row = row
        self.error = error
        self.saved = []

    def get_user_profile(self, user_id):
        if self.error:
            raise self.error
        return self.row

    def upsert_user_profile(self, profile):
        if self.error:
            raise self.error
        self.saved.append(dict(profile))
        self.row = dict(profile)
        return self.row


def test_avatar_validation_accepts_supported_signatures_and_rejects_bad_or_large_files():
    assert validate_profile_avatar(PNG, "image/png") == (PNG, "image/png")
    assert validate_profile_avatar(b"\xff\xd8\xffphoto", "image/jpeg")[1] == "image/jpeg"
    assert validate_profile_avatar(b"RIFF1234WEBPimage", "image/webp")[1] == "image/webp"

    with pytest.raises(ValueError, match="PNG, JPG o WEBP"):
        validate_profile_avatar(b"not-an-image", "image/png")
    with pytest.raises(ValueError, match="no puede superar 1 MiB"):
        validate_profile_avatar(b"\x89PNG\r\n\x1a\n" + b"x" * MAX_PROFILE_AVATAR_BYTES, "image/png")
    with pytest.raises(ValueError, match="no coincide"):
        validate_profile_avatar(PNG, "image/jpeg")


def test_profile_load_and_save_round_trip_by_authenticated_license_id():
    store = FakeProfileStore()
    saved = save_user_profile(
        store,
        "license-123",
        "  Ana   Pérez ",
        avatar_bytes=PNG,
        avatar_mime_type="image/png",
        email="ANA@example.com",
    )

    assert saved["persisted"] is True
    assert saved["name"] == "Ana Pérez"
    assert store.saved[0]["license_id"] == "license-123"
    assert store.saved[0]["email"] == "ana@example.com"
    assert store.saved[0]["avatar_data"] == base64.b64encode(PNG).decode("ascii")
    loaded = load_persisted_profile(store, "license-123")
    assert loaded["name"] == "Ana Pérez"
    assert loaded["avatar_bytes"] == PNG
    assert loaded["avatar_mime_type"] == "image/png"


def test_profile_uses_safe_session_fallback_when_no_user_row_or_store_is_unavailable():
    fallback = {"name": "Nombre local", "avatar_bytes": PNG, "avatar_mime_type": "image/png"}
    assert load_persisted_profile(FakeProfileStore(), "license-missing", fallback) == fallback
    assert load_persisted_profile(None, None, fallback) == fallback
    assert load_persisted_profile(FakeProfileStore(error=RuntimeError("offline")), "license-123", fallback) == fallback

    local_only = save_user_profile(None, None, "Nombre local", fallback=fallback)
    assert local_only["name"] == "Nombre local"
    assert local_only["avatar_bytes"] == PNG
    assert local_only["persisted"] is False


def test_invalid_avatar_does_not_replace_existing_session_profile():
    with pytest.raises(ValueError):
        save_user_profile(
            FakeProfileStore(), "license-123", "Ana",
            avatar_bytes=b"bad", fallback={"avatar_bytes": PNG, "avatar_mime_type": "image/png"},
        )
