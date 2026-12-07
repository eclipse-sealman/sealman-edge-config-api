from uuid import uuid4

import pytest

from authorization.permission_types import Device
from db.models.deployment import (
    Deployment,
    DeploymentTargetRule,
    DeploymentTargetRuleVersion,
    DeploymentVersion,
    DeviceDeployment,
)
from tests.integration.test_abac_authorization import AbacFixtures

USER_OID = "device-deployment-permissions-oid"


@pytest.fixture
def fake_jwt_user():
    return {
        "oid": USER_OID,
        "sub": USER_OID,
        "preferred_username": "service-user@example.test",
        "name": "Service User",
        "roles": [],
    }


async def _setup(db_session, actions):
    await AbacFixtures(db_session).setup(
        users={"tester": USER_OID},
        scopes={"eu": {"attr": {"region": "EU"}, "access_rule": "ALL"}},
        roles={"r": list(actions)},
        teams={"t": {"scope": "eu", "roles": ["r"], "users": ["tester"]}},
        devices={"eu-dev": {"region": "EU"}, "us-dev": {"region": "US"}},
    )
    deployment = Deployment(name=f"Perm test {uuid4()}", deployment_type="IOTEDGE")
    rule = DeploymentTargetRule(name=f"Perm rule {uuid4()}")
    db_session.add_all([deployment, rule])
    await db_session.flush()
    version = DeploymentVersion(
        deployment_id=deployment.id,
        version=1,
        content_hash="sha256:perm",
        definition="{}",
        change_note="v1",
    )
    rule_version = DeploymentTargetRuleVersion(rule_id=rule.id, version=1, expression={})
    db_session.add_all([version, rule_version])
    await db_session.flush()
    db_session.add_all(
        DeviceDeployment(
            device_id=device_id,
            deployment_id=deployment.id,
            desired_version_id=version.id,
            desired_state="DEPLOYED",
            source="TARGET_RULE",
            rule_version_id=rule_version.id,
        )
        for device_id in ("eu-dev", "us-dev")
    )
    await db_session.flush()
    return version


def _deploy(client, device_id, version):
    return client.post(
        f"/deployment-management/devices/{device_id}/executions",
        json={"deployment_version_id": version.id, "idempotency_key": str(uuid4())},
    )


@pytest.mark.integration
async def test_device_scoped_user_can_deploy_only_to_own_device(client, db_session):
    version = await _setup(db_session, [Device.READ, Device.DEPLOYMENT_WRITE])

    listed = await client.get("/deployment-management/devices/eu-dev/deployments")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1
    assert (await _deploy(client, "eu-dev", version)).status_code == 201
    assert (await _deploy(client, "us-dev", version)).status_code == 403
    assert (
        await client.get("/deployment-management/devices/us-dev/deployments")
    ).status_code == 403


@pytest.mark.integration
async def test_device_scoped_user_cannot_use_fleet_wide_deployment_endpoints(
    client, db_session
):
    version = await _setup(db_session, [Device.READ, Device.DEPLOYMENT_WRITE])

    fleet_run = await client.post(
        "/deployment-management/executions",
        json={
            "deployment_version_id": version.id,
            "rule_version_id": 1,
            "idempotency_key": str(uuid4()),
        },
    )
    assert fleet_run.status_code == 403, fleet_run.text
    new_definition = await client.post(
        "/deployment-management/definitions",
        json={"name": "fleet", "deployment_type": "IOTEDGE"},
    )
    assert new_definition.status_code == 403, new_definition.text
    assert (await client.get("/deployment-management/target-rules")).status_code == 403


@pytest.mark.integration
async def test_read_only_user_cannot_deploy(client, db_session):
    version = await _setup(db_session, [Device.READ])

    assert (
        await client.get("/deployment-management/devices/eu-dev/deployments")
    ).status_code == 200
    assert (await _deploy(client, "eu-dev", version)).status_code == 403
