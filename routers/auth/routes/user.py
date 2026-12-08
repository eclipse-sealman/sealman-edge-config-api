from db.repos.user import UserRepository
from exceptions import APIError
from routers.auth.schemas import UserAdminUpdateRequest


async def set_user_admin(
    user_id: str,
    request: UserAdminUpdateRequest,
    acting_user_id: str,
    user_repo: UserRepository,
):
    if user_id == acting_user_id and not request.is_admin:
        raise APIError("You cannot revoke your own administrator status", 400)

    user = await user_repo.set_admin_granted(user_id, request.is_admin)
    if user is None:
        raise APIError(f"User '{user_id}' was not found", 404)

    return await user_repo.get(user_id)
