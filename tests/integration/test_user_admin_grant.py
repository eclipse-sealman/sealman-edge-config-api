"""Granting and revoking administrator status through the users API."""

import pytest

from db.sqlalchemy.user import SQLAlchemyUserRepository

OTHER_OID = "promotable-user-oid"
ADMIN_OID = "test-admin-oid"


async def _create_user(db_session):
    await SQLAlchemyUserRepository(db_session).create(OTHER_OID, "other@test.com")


async def test_admin_can_grant_and_revoke_admin(client, db_session):
    await _create_user(db_session)

    response = await client.put(f"/auth/users/{OTHER_OID}/admin", json={"is_admin": True})
    assert response.status_code == 200, response.text
    assert response.json()["is_admin"] is True
    assert response.json()["admin_granted"] is True

    # A later login of the promoted user must not reset the flag from a role-less token.
    await SQLAlchemyUserRepository(db_session).ensure_exists(OTHER_OID, "other@test.com", is_admin=False)
    assert (await SQLAlchemyUserRepository(db_session).get(OTHER_OID))["is_admin"] is True

    response = await client.put(f"/auth/users/{OTHER_OID}/admin", json={"is_admin": False})
    assert response.status_code == 200, response.text
    assert response.json()["is_admin"] is False


async def test_admin_cannot_revoke_own_admin(client):
    # Provision the calling admin row via the auth dependency.
    assert (await client.get("/auth/user")).status_code == 200
    response = await client.put(f"/auth/users/{ADMIN_OID}/admin", json={"is_admin": False})
    assert response.status_code == 400


async def test_grant_unknown_user_returns_404(client):
    response = await client.put("/auth/users/missing-oid/admin", json={"is_admin": True})
    assert response.status_code == 404


@pytest.mark.parametrize("fake_jwt_user", [
    {"oid": "plain-oid", "sub": "plain-oid", "preferred_username": "plain@test.com", "roles": []},
])
async def test_non_admin_cannot_grant_admin(client, db_session, fake_jwt_user):
    await _create_user(db_session)
    response = await client.put(f"/auth/users/{OTHER_OID}/admin", json={"is_admin": True})
    assert response.status_code == 403
