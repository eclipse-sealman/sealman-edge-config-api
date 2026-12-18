from uuid import uuid4

import pytest
from sqlalchemy import select

from db.models.deployment import (
    DeploymentExecution,
    DeploymentTargetRule,
    DeploymentVersion,
    DeviceDeployment,
)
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


@pytest.mark.integration
async def test_maintenance_deploy_runs_an_untargeted_iotedge_version(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    deployment, version, _, rule_version, devices = deployment_rollout_fixture
    device = await _target_device(client, version, rule_version, devices)
    device.maintenance_mode = True
    await db_session.flush()

    copied = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-deployment"
    )
    assert copied.status_code == 201, copied.text
    maintenance = copied.json()
    assert maintenance["deployment_name"].startswith(deployment.name)
    assert maintenance["version"]["version"] == 1
    assert maintenance["version"]["definition"] == {}

    definitions = await client.get("/deployment-management/definitions")
    assert definitions.status_code == 200, definitions.text
    assert maintenance["deployment_id"] not in {
        row["id"] for row in definitions.json()
    }

    created = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-executions",
        json={
            "deployment_version_id": maintenance["version"]["id"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text
    response = created.json()
    assert response["deployment_id"] == maintenance["deployment_id"]
    assert response["total_devices"] == 1

    assignment = await db_session.scalar(
        select(DeviceDeployment).where(
            DeviceDeployment.device_id == device.device_id,
            DeviceDeployment.deployment_id == maintenance["deployment_id"],
        )
    )
    assert assignment.source == "MAINTENANCE"
    rule = await db_session.get(DeploymentTargetRule, response["rule_id"])
    assert rule.deleted_at is not None


@pytest.mark.integration
async def test_maintenance_deployment_edits_its_only_version(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    _, version, _, rule_version, devices = deployment_rollout_fixture
    device = await _target_device(client, version, rule_version, devices)
    device.maintenance_mode = True
    await db_session.flush()
    copied = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-deployment"
    )
    assert copied.status_code == 201, copied.text
    maintenance = copied.json()
    version_id = maintenance["version"]["id"]
    updated = await client.put(
        f"/deployment-management/devices/{device.device_id}/maintenance-deployment",
        json={
            "change_note": "Updated module list",
            "definition": {"runtime": {"routes": {"toCloud": "FROM /messages/* INTO $upstream"}}, "modules": []},
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["version"]["id"] == version_id
    assert updated.json()["version"]["version"] == 1
    assert updated.json()["version"]["change_note"] == "Updated module list"
    versions = await client.get(
        f"/deployment-management/definitions/{maintenance['deployment_id']}/versions"
    )
    assert versions.status_code == 404


@pytest.mark.integration
async def test_maintenance_deploy_preserves_original_automatic_deployment(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    deployment, version, _, rule_version, devices = deployment_rollout_fixture
    device = await _target_device(client, version, rule_version, devices)
    device.maintenance_mode = True
    await db_session.flush()

    before = await client.get(
        f"/deployment-management/devices/{device.device_id}/deployments"
    )
    original_run_id = before.json()[0]["last_run_id"]

    copied = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-deployment"
    )
    assert copied.status_code == 201, copied.text
    created = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-executions",
        json={
            "deployment_version_id": copied.json()["version"]["id"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text

    after = await client.get(
        f"/deployment-management/devices/{device.device_id}/deployments"
    )
    item = next(
        row for row in after.json() if row["deployment_id"] == deployment.id
    )
    assert item["source"] == "TARGET_RULE"
    assert item["latest_trigger_source"] == "MAINTENANCE"
    assert item["original_automatic_deployment"]["deployment_name"] == deployment.name
    assert item["original_automatic_deployment"]["last_run_id"] == original_run_id
    maintenance_item = next(
        row
        for row in after.json()
        if row["deployment_id"] == copied.json()["deployment_id"]
    )
    assert maintenance_item["last_run_id"] == created.json()["id"]


@pytest.mark.integration
async def test_maintenance_deploy_requires_maintenance_mode(
    client, deployment_rollout_fixture  # noqa: F811
):
    _, version, _, _, devices = deployment_rollout_fixture
    device = next(d for d in devices if d.device_data["region"] == "US")

    response = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-executions",
        json={"deployment_version_id": version.id, "idempotency_key": str(uuid4())},
    )
    assert response.status_code == 422, response.text


@pytest.mark.integration
async def test_maintenance_deploy_rejects_original_definition(
    client, db_session, deployment_rollout_fixture  # noqa: F811
):
    _, version, _, _, devices = deployment_rollout_fixture
    device = next(d for d in devices if d.device_data["region"] == "US")
    device.maintenance_mode = True
    await db_session.flush()

    response = await client.post(
        f"/deployment-management/devices/{device.device_id}/maintenance-executions",
        json={"deployment_version_id": version.id, "idempotency_key": str(uuid4())},
    )
    assert response.status_code == 422, response.text
