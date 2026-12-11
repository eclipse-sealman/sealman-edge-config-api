"""Where a caller's grants come from: the database for a user, the manifest for an extension."""
from fnmatch import fnmatchcase
from typing import List, Optional

import constants
from authorization.permission_types import get_all_permissions
from db.repos.user import UserRepository


def grantable_core_permissions() -> List[dict]:
    """The core permissions (name, description) that an extension may hold: those in the
    permission catalog that match an entry of EXTENSIONS_GRANTABLE_PERMISSIONS. An entry is
    a name or a pattern such as `*.read`. The operator of the installation sets the limit;
    with the empty default, no extension can get a core permission.

    Every route that checks a grantable permission becomes callable with an internal key.
    """
    entries = [entry.strip() for entry in constants.EXTENSIONS_GRANTABLE_PERMISSIONS.split(",") if entry.strip()]
    return [
        {"name": permission["name"], "description": permission["description"]}
        for permission in get_all_permissions()
        if any(fnmatchcase(permission["name"], entry) for entry in entries)
    ]


def grantable_core_permission_names() -> frozenset:
    return frozenset(permission["name"] for permission in grantable_core_permissions())


class ExtensionCaller(dict):
    """Auth context of an extension that authenticated with its internal key.

    Recognized by type only: a decoded JWT is always a plain dict, so no token claim
    can produce one.
    """


def extension_caller_context(name: str, core_permissions: List[str]) -> ExtensionCaller:
    principal = f"extension:{name}"
    return ExtensionCaller(sub=principal, name=principal, core_permissions=list(core_permissions))


async def load_grants(auth_context: dict, user_repo: UserRepository) -> Optional[dict]:
    """The caller's grants in the shape of `UserRepository.get_teams_with_roles_and_scopes`.

    An extension is never an administrator and has no device scope.
    """
    if isinstance(auth_context, ExtensionCaller):
        return {
            "is_admin": False,
            "teams": [{"scope": None, "roles": [{"allowed_actions": list(auth_context["core_permissions"])}]}],
        }
    return await user_repo.get_teams_with_roles_and_scopes(auth_context.get("oid") or auth_context.get("sub"))
