from fastapi import APIRouter, Depends

from auth import ensure_user_exists, validate_jwt
from authorization.abac_permission_check import ABACPermissionCheck
from extensions.core_access import is_extension_callable

_check = Depends(ABACPermissionCheck("device.read", device_path=None))


def test_only_routes_with_a_permission_check_are_callable():
    router = APIRouter()
    router.add_api_route("/checked", lambda: None, dependencies=[_check])
    router.add_api_route("/token-only", lambda: None, dependencies=[Depends(validate_jwt)])
    router.add_api_route("/provisions-user", lambda: None, dependencies=[_check, Depends(ensure_user_exists)])
    assert [is_extension_callable(route) for route in router.routes] == [True, False, False]
