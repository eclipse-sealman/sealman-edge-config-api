from uuid import uuid4

import pytest
from sqlalchemy import select

from db.models.deployment import DeploymentExecution, DeploymentVersion, DeviceDeployment
from tests.integration.test_deployment_execution_tracking import (  # noqa: F401
    deployment_rollout_fixture,
)


async def _target_device(client, version, rule_version, devices):
    created = await client.post(
        "/deployment-management/executions",
        json={
            "deployment_version_id": version.id,
            "rule_version_id": rule_version.id,
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text
    return next(d for d in devices if d.device_data["region"] == "EU")


@pytest.mark.integration
async def test_device_lists_targeted_deployments_and_deploys_a_version(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    deployment, version, _, rule_version, devices = deployment_rollout_fixture
    device = await _target_device(client, version, rule_version, devices)
    version_two = DeploymentVersion(
        deployment_id=deployment.id,
        version=2,
        content_hash="sha256:test-2",
        definition="{}",
        change_note="Second version",
    )
    db_session.add(version_two)
    await db_session.flush()

    listed = await client.get(
        f"/deployment-management/devices/{device.device_id}/deployments"
    )
    assert listed.status_code == 200, listed.text
    [item] = listed.json()
    assert item["deployment_id"] == deployment.id
    assert item["desired_version"] == 1
    assert item["source"] == "TARGET_RULE"
    assert item["last_run_id"]
    assert [v["version"] for v in item["versions"]] == [2, 1]

    created = await client.post(
        f"/deployment-management/devices/{device.device_id}/executions",
        json={"deployment_version_id": version_two.id, "idempotency_key": str(uuid4())},
    )
    assert created.status_code == 201, created.text
    assert created.json()["total_devices"] == 1

    assignment = await db_session.scalar(
        select(DeviceDeployment).where(
            DeviceDeployment.device_id == device.device_id,
            DeviceDeployment.deployment_id == deployment.id,
        )
    )
    await db_session.refresh(assignment)
    assert assignment.desired_version_id == version_two.id
    assert assignment.source == "DEVICE"
    executions = (
        await db_session.scalars(
            select(DeploymentExecution).where(
                DeploymentExecution.device_deployment_id == assignment.id
            )
        )
    ).all()
    assert len(executions) == 2


@pytest.mark.integration
async def test_device_deploy_rejects_untargeted_deployment(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    _, version, _, _, devices = deployment_rollout_fixture
    device = next(d for d in devices if d.device_data["region"] == "US")

    response = await client.post(
        f"/deployment-management/devices/{device.device_id}/executions",
        json={"deployment_version_id": version.id, "idempotency_key": str(uuid4())},
    )
    assert response.status_code == 422, response.text
