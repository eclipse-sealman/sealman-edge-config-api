import logging
from uuid import UUID

from fastapi import Depends, HTTPException, Query

from auth import require_admin, validate_jwt
from authorization.abac_permission_check import ABACPermissionCheck, evaluate_permission
from authorization.permission_types import RESOURCE_TYPES, Device, Platform
from db.repos.action import ActionRepository
from db.repos.device import DeviceRepository
from db.repos.scope import ScopeRepository
from db.repos.team import TeamRepository
from db.repos.user import UserRepository
from exceptions import UserNotFound
from routers.auth.routes import action, role, scope, team, user as user_routes
from db.repos.role import RoleRepository
from db.session import get_repository
from routers.auth.schemas import (
    ActionResponse,
    CurrentUserResponse,
    DeviceManagementPermissionsResponse,
    RoleCreateRequest,
    RoleDetailsResponse,
    RoleResponse,
    RoleUpdateRequest,
    ScopeCreateRequest,
    ScopeDetailsResponse,
    ScopeListResponse,
    ScopeResponse,
    ScopeUpdateRequest,
    TeamAddUserRequest,
    TeamCreateRequest,
    TeamDetailsResponse,
    TeamListResponse,
    TeamUpdateRequest,
    UserListResponse,
    UserPermissions,
    UserTeamAssignmentsResponse,
    UserAdminUpdateRequest,
    UserWithTeamsResponse,
)
from routers.base_api_router import BaseAPIRouter


auth = BaseAPIRouter(
    prefix="/auth",
    tags=["Authorization"]
)

@auth.get("/roles", response_model=list[RoleResponse])
async def get_roles(_ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)), 
                    role_repo: RoleRepository = Depends(get_repository(RoleRepository))):
    return await role.get_roles(role_repo)


@auth.get("/roles/{role_id}", response_model=RoleDetailsResponse)
async def get_role_by_id(
    role_id: UUID,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
):
    return await role.get_role_by_id(role_id, role_repo)


@auth.get("/actions", response_model=list[ActionResponse])
async def get_actions(_ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
                     action_repo: ActionRepository = Depends(get_repository(ActionRepository))):
    return await action.get_actions(action_repo)


@auth.post("/roles", response_model=RoleResponse)
async def post_role(
    body: RoleCreateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
    action_repo: ActionRepository = Depends(get_repository(ActionRepository)),
):
    return await role.post_role(body, role_repo, action_repo)


@auth.put("/roles/{role_id}", response_model=RoleResponse)
async def put_role_by_id(
    role_id: UUID,
    body: RoleUpdateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
    action_repo: ActionRepository = Depends(get_repository(ActionRepository)),
):
    return await role.put_role_by_id(role_id, body, role_repo, action_repo)


@auth.delete("/roles/{role_id}", response_model=None, status_code=204)
async def delete_role(
    role_id: UUID,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
):
    return await role.delete_role(role_id, role_repo)


@auth.get("/teams", response_model=TeamListResponse)
async def get_teams(_ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
                   team_repo: TeamRepository = Depends(get_repository(TeamRepository))):
    return await team.get_teams(team_repo)


@auth.get("/teams/{team_id}", response_model=TeamDetailsResponse)
async def get_team_by_id(team_id: UUID,
                        _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
                        team_repo: TeamRepository = Depends(get_repository(TeamRepository))):
    return await team.get_team_by_id(team_id, team_repo)


@auth.post("/teams", response_model=TeamDetailsResponse)
async def create_team(
    request: TeamCreateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    team_repo: TeamRepository = Depends(get_repository(TeamRepository)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
):
    return await team.create_team(request, team_repo, scope_repo, role_repo)


@auth.put("/teams/{team_id}", response_model=TeamDetailsResponse)
async def update_team(
    team_id: UUID,
    request: TeamUpdateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    team_repo: TeamRepository = Depends(get_repository(TeamRepository)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
    role_repo: RoleRepository = Depends(get_repository(RoleRepository)),
):
    return await team.update_team(team_id, request, team_repo, scope_repo, role_repo)


@auth.post("/teams/{team_id}/users", response_model=TeamDetailsResponse)
async def add_user_to_team(
    team_id: UUID,
    request: TeamAddUserRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    team_repo: TeamRepository = Depends(get_repository(TeamRepository)),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    return await team.add_user_to_team(team_id, request, team_repo, user_repo)


@auth.delete("/teams/{team_id}/users/{user_id}", response_model=None, status_code=204)
async def remove_user_from_team(
    team_id: UUID,
    user_id: str,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    team_repo: TeamRepository = Depends(get_repository(TeamRepository)),
):
    return await team.remove_user_from_team(team_id, user_id, team_repo)


@auth.delete("/teams/{team_id}", response_model=None, status_code=204)
async def delete_team(
    team_id: UUID,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    team_repo: TeamRepository = Depends(get_repository(TeamRepository)),
):
    return await team.delete_team(team_id, team_repo)


@auth.get("/users", response_model=UserListResponse)
async def get_users(
    is_new: bool | None = Query(default=None),
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    return await user_repo.list(is_new=is_new)


@auth.put("/users/{user_id}/admin", response_model=UserWithTeamsResponse)
async def put_user_admin(
    user_id: str,
    body: UserAdminUpdateRequest,
    auth_context: dict = Depends(require_admin),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    acting_user_id = auth_context.get("oid") or auth_context.get("sub")
    return await user_routes.set_user_admin(user_id, body, acting_user_id, user_repo)


@auth.get("/scopes", response_model=ScopeListResponse)
async def get_scopes(_ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
                    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository))):
    return await scope.get_scopes(scope_repo)


@auth.get("/scopes/{scope_id}", response_model=ScopeDetailsResponse)
async def get_scope_details(
    scope_id: UUID,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
):
    return await scope.get_scope_details(scope_id, scope_repo)


@auth.post("/scopes", response_model=ScopeResponse)
async def create_scope(
    request: ScopeCreateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
):
    return await scope.create_scope(request, scope_repo)


@auth.put("/scopes/{scope_id}", response_model=ScopeResponse)
async def update_scope(
    scope_id: UUID,
    request: ScopeUpdateRequest,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
):
    return await scope.update_scope(scope_id, request, scope_repo)


@auth.delete("/scopes/{scope_id}", response_model=None, status_code=204)
async def delete_scope(
    scope_id: UUID,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_WRITE)),
    scope_repo: ScopeRepository = Depends(get_repository(ScopeRepository)),
):
    return await scope.delete_scope(scope_id, scope_repo)


@auth.get("/user", response_model=CurrentUserResponse)
async def get_current_user(
    auth_context: dict = Depends(validate_jwt),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    user_id = auth_context.get("oid") or auth_context.get("sub")
    if not user_id:
        raise HTTPException(status_code=403, detail="User identifier missing from token")

    user = await user_repo.get(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    return CurrentUserResponse(
        id=user["id"],
        preferred_username=user["preferred_username"],
        is_admin=user["is_admin"],
        is_new=user["is_new"],
    )


@auth.get("/user/teams", response_model=UserTeamAssignmentsResponse)
async def get_current_user_teams(
    auth_context: dict = Depends(validate_jwt),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    user_id = auth_context.get("oid") or auth_context.get("sub")
    if not user_id:
        raise HTTPException(status_code=403, detail="User identifier missing from token")

    teams = await user_repo.get_user_team_assignments(user_id)
    if teams is None:
        raise HTTPException(status_code=404, detail="User not found")

    return UserTeamAssignmentsResponse.model_validate({"user_id": user_id, "teams": teams})


@auth.get("/users/{user_id}/teams", response_model=UserTeamAssignmentsResponse)
async def get_user_teams(
    user_id: str,
    _ = Depends(ABACPermissionCheck(Platform.AUTHORIZATION_READ)),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    teams = await user_repo.get_user_team_assignments(user_id)
    if teams is None:
        raise HTTPException(status_code=404, detail="User not found")

    return UserTeamAssignmentsResponse.model_validate({"user_id": user_id, "teams": teams})


@auth.get("/permissions/platform", response_model=UserPermissions)
async def get_platform_permissions(
    auth_context: dict = Depends(validate_jwt),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
):
    user_id = auth_context.get("oid") or auth_context.get("sub")
    if not user_id:
        raise HTTPException(status_code=403, detail="User identifier missing from token")

    user_data = await user_repo.get_teams_with_roles_and_scopes(user_id)
    if user_data is None:
        raise HTTPException(status_code=403, detail="User not found")

    # Every globally-scoped resource type (not just Platform) belongs here.
    # Device is deliberately excluded, its permissions are only ever meaningful per-device.
    global_permissions = [
        permission
        for resource_type in RESOURCE_TYPES
        if getattr(resource_type, "_is_global", False)
        for permission in resource_type.ReadPermissions + resource_type.EditPermissions
    ]
    permissions = [
        permission
        for permission in global_permissions
        if evaluate_permission(permission, user_data)
    ]

    return UserPermissions(
        permissions=permissions,
    )


@auth.get("/permissions/device-management", response_model=DeviceManagementPermissionsResponse)
async def get_device_management_permissions(
    auth_context: dict = Depends(validate_jwt),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
    device_repo: DeviceRepository = Depends(get_repository(DeviceRepository)),
):
    user_id = auth_context.get("oid") or auth_context.get("sub")
    if not user_id:
        raise HTTPException(status_code=403, detail="User identifier missing from token")

    user_data = await user_repo.get_teams_with_roles_and_scopes(user_id)
    if user_data is None:
        raise HTTPException(status_code=403, detail="User not found")

    can_create = evaluate_permission(Device.CREATE, user_data)
    deletable_device_ids = []
    if evaluate_permission(Device.READ, user_data) and evaluate_permission(Device.DELETE, user_data):
        devices = await device_repo.get_devices_metadata()
        raw_devices = await device_repo.get_all_devices_raw()
        raw_metadata_by_id = {device["device_id"]: device["device_data"] for device in raw_devices}
        deletable_device_ids = [
            device["device_id"]
            for device in devices
            if device["device_id"] in raw_metadata_by_id
            and evaluate_permission(
                Device.READ, user_data,
                {key: entry.get("value") for key, entry in (device.get("device_metadata") or {}).items()},
            )
            and evaluate_permission(Device.DELETE, user_data, raw_metadata_by_id[device["device_id"]])
        ]

    return DeviceManagementPermissionsResponse(
        can_create=can_create, deletable_device_ids=deletable_device_ids
    )


@auth.get("/permissions/device", response_model=UserPermissions)
async def get_device_permissions(
    device_id: str,
    auth_context: dict = Depends(validate_jwt),
    user_repo: UserRepository = Depends(get_repository(UserRepository)),
    device_repo: DeviceRepository = Depends(get_repository(DeviceRepository)),
):
    user_id = auth_context.get("oid") or auth_context.get("sub")
    if not user_id:
        raise HTTPException(status_code=403, detail="User identifier missing from token")

    user_data = await user_repo.get_teams_with_roles_and_scopes(user_id)
    if user_data is None:
        raise HTTPException(status_code=403, detail="User not found")

    device_meta = await device_repo.get_device_meta_raw(device_id)
    if device_meta is None:
        raise HTTPException(status_code=404, detail=f"Device '{device_id}' not found")

    permissions = [
        permission
        for permission in Device.ReadPermissions + Device.EditPermissions
        if evaluate_permission(permission, user_data, device_meta)
    ]

    return UserPermissions(
        permissions=permissions,
    )

