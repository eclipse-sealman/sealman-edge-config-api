from unittest.mock import AsyncMock

import pytest

from authorization.abac_permission_check import (
    ABACAnyPermissionCheck,
    ABACDeviceListFilter,
    ABACPermissionCheck,
)
from authorization.grants import extension_caller_context, load_grants
from exceptions import InsufficientPermissions

CRM = extension_caller_context("crm", ["device.read"])


async def test_extension_caller_gets_only_declared_permissions():
    user_repo = AsyncMock()
    assert await load_grants(CRM, user_repo) == {
        "is_admin": False,
        "teams": [{"scope": None, "roles": [{"allowed_actions": ["device.read"]}]}],
    }
    user_repo.get_teams_with_roles_and_scopes.assert_not_awaited()


async def test_token_claims_cannot_make_an_extension_caller():
    user_repo = AsyncMock()
    user_repo.get_teams_with_roles_and_scopes.return_value = {"is_admin": False, "teams": []}
    forged = {"sub": "u1", "name": "extension:crm", "core_permissions": ["device.read"]}
    assert await load_grants(forged, user_repo) == {"is_admin": False, "teams": []}
    user_repo.get_teams_with_roles_and_scopes.assert_awaited_once_with("u1")


async def _call(check, permission):
    if check is ABACPermissionCheck:
        return await check(permission, device_path=None)._authorize(CRM, AsyncMock(), AsyncMock(), None)
    return await check(permission)(auth_context=CRM, user_repo=AsyncMock())


@pytest.mark.parametrize("check", [ABACPermissionCheck, ABACDeviceListFilter, ABACAnyPermissionCheck])
async def test_checks_use_the_declared_permissions(check):
    assert (await _call(check, "device.read"))["user_id"] == "extension:crm"
    with pytest.raises(InsufficientPermissions):
        await _call(check, "device.endpoint.read")
