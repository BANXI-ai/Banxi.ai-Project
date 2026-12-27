from banxi.access import (
    AUTH_SESSION_KEY,
    ACCESS_LOCKED_UNTIL_KEY,
    GEMINI_LAST_REQUEST_KEY,
    SESSION_DATA_KEYS,
    access_lock_remaining,
    authenticate_session,
    close_session,
    configured_access_codes,
    is_authenticated,
    mark_session_request,
    parse_access_codes,
    session_cooldown_remaining,
)


def test_parses_access_codes_from_text_or_sequence():
    assert parse_access_codes(" alpha, beta;gamma\nalpha ") == ("alpha", "beta", "gamma")
    assert parse_access_codes(["one", " two "]) == ("one", "two")


def test_environment_access_codes_take_precedence_over_secrets(monkeypatch):
    monkeypatch.setenv("BANXI_ACCESS_CODES", "env-one;env-two")
    assert configured_access_codes({"BANXI_ACCESS_CODES": "secret-code"}) == ("env-one", "env-two")


def test_access_codes_fall_back_to_streamlit_secrets_mapping(monkeypatch):
    monkeypatch.delenv("BANXI_ACCESS_CODES", raising=False)
    assert configured_access_codes({"BANXI_ACCESS_CODES": "member-a,member-b"}) == ("member-a", "member-b")


def test_session_requires_valid_code_and_sets_authenticated_state():
    session = {}
    assert not authenticate_session(session, "wrong", ("valid-code",))
    assert not is_authenticated(session)
    assert authenticate_session(session, " valid-code ", ("valid-code",))
    assert session[AUTH_SESSION_KEY] is True
    assert is_authenticated(session)


def test_logout_clears_authentication_and_uploaded_financial_data():
    session = {AUTH_SESSION_KEY: True, **{key: "sensitive test data" for key in SESSION_DATA_KEYS}}
    close_session(session)
    assert not is_authenticated(session)
    assert all(key not in session for key in SESSION_DATA_KEYS)


def test_fifth_failed_attempt_starts_temporary_lock_and_valid_code_is_rejected_during_lock():
    session = {}
    for attempt in range(4):
        assert not authenticate_session(session, "wrong", ("valid-code",), now=100 + attempt)
    assert not authenticate_session(session, "wrong", ("valid-code",), now=104)
    assert ACCESS_LOCKED_UNTIL_KEY in session
    assert access_lock_remaining(session, now=104) == 30
    assert not authenticate_session(session, "valid-code", ("valid-code",), now=110)
    assert authenticate_session(session, "valid-code", ("valid-code",), now=134)


def test_codes_can_be_rotated_without_changing_authentication_logic():
    session = {}
    assert not authenticate_session(session, "old-code", ("new-code",), now=1)
    assert authenticate_session(session, "new-code", ("new-code",), now=2)


def test_session_request_cooldown_expires_without_sleeping():
    session = {}
    mark_session_request(session, key=GEMINI_LAST_REQUEST_KEY, now=20)
    assert session_cooldown_remaining(session, key=GEMINI_LAST_REQUEST_KEY, seconds=10, now=25) == 5
    assert session_cooldown_remaining(session, key=GEMINI_LAST_REQUEST_KEY, seconds=10, now=30) == 0
