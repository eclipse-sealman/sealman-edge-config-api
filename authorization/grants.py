"""Where a caller's grants come from: the database for a user, the manifest for an extension."""
from typing import List, Optional

from authorization.permission_types import Device
from db.repos.user import UserRepository

# The permissions a manifest may declare in `core_permissions`. Every route that checks
# one of these becomes callable by extensions, so add to this list with care.
EXTENSION_GRANTABLE_PERMISSIONS = frozenset({Device.READ, Device.ENDPOINT_READ})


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
