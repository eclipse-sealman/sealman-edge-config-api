import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from db.models.deployment import (
    Deployment,
    DeploymentDispatchJob,
    DeploymentExecution,
    DeploymentRun,
    DeploymentRunDevice,
    DeploymentTargetRule,
    DeploymentTargetRuleVersion,
    DeploymentVersion,
    DeviceDeployment,
)
from db.models.device import Device
from db.models.device_type import DeviceType


@pytest.fixture
async def maintenance_rollout_fixture(db_session):
    device_type = DeviceType(
        type_id=f"maintenance-test-{uuid4()}",
        label=f"Maintenance test {uuid4()}",
        fields={},
    )
    deployment = Deployment(
        name=f"Maintenance rollout {uuid4()}",
        deployment_type="IOTEDGE",
    )
    rule = DeploymentTargetRule(name=f"Maintenance target {uuid4()}")
    db_session.add_all([device_type, deployment, rule])
    await db_session.flush()

    version = DeploymentVersion(
        deployment_id=deployment.id,
        version=1,
        content_hash="sha256:maintenance-test",
        definition="{}",
        change_note="Test version",
    )
    rule_version = DeploymentTargetRuleVersion(
        rule_id=rule.id,
        version=1,
        expression={
            "expression": [
                {"key": "device.region", "values": ["EU"], "operator": "AND"}
            ],
            "excluded_device_ids": [],
        },
    )
    eligible = Device(
        device_id=f"maintenance-eligible-{uuid4()}",
        type_id=device_type.type_id,
        device_data={"region": "EU"},
    )
    maintenance = Device(
        device_id=f"maintenance-skipped-{uuid4()}",
        type_id=device_type.type_id,
        device_data={"region": "EU"},
        maintenance_mode=True,
        maintenance_mode_started_at=datetime.now(timezone.utc),
        maintenance_mode_baseline_hash=version.content_hash,
    )
    db_session.add_all([version, rule_version, eligible, maintenance])
    await db_session.flush()
    return version, rule, eligible, maintenance


async def add_maintenance_execution(
    db_session, device, triggered_at=None, state="APPLIED"
):
    deployment = Deployment(
        name=f"Maintenance test copy {uuid4()}",
        deployment_type="IOTEDGE",
        maintenance_device_id=device.device_id,
    )
    db_session.add(deployment)
    await db_session.flush()
    version = DeploymentVersion(
        deployment_id=deployment.id,
        version=1,
        content_hash="sha256:maintenance-execution-test",
        definition="{}",
        change_note="Maintenance test",
    )
    rule = DeploymentTargetRule(name=f"Maintenance execution rule {uuid4()}")
    db_session.add_all([version, rule])
    await db_session.flush()
    maintenance_rule_version = DeploymentTargetRuleVersion(
        rule_id=rule.id,
        version=1,
        expression={"expression": [], "excluded_device_ids": []},
    )
    db_session.add(maintenance_rule_version)
    await db_session.flush()
    run = DeploymentRun(
        deployment_id=deployment.id,
        deployment_version_id=version.id,
        rule_version_id=maintenance_rule_version.id,
        total_devices=1,
    )
    assignment = DeviceDeployment(
        device_id=device.device_id,
        deployment_id=deployment.id,
        desired_version_id=version.id,
        desired_state="DEPLOYED",
        source="MAINTENANCE",
        rule_version_id=maintenance_rule_version.id,
    )
    db_session.add_all([run, assignment])
    await db_session.flush()
    execution = DeploymentExecution(
        run_id=run.id,
        device_deployment_id=assignment.id,
        deployment_version_id=version.id,
        rule_version_id=maintenance_rule_version.id,
        generation=1,
        content_hash=version.content_hash,
        state=state,
        trigger_source="MAINTENANCE",
    )
    if triggered_at is not None:
        execution.triggered_at = triggered_at
    db_session.add(execution)
    await db_session.flush()
    return execution


async def add_original_automatic_execution(db_session, version, rule, device):
    rule_version = await db_session.scalar(
        select(DeploymentTargetRuleVersion).where(
            DeploymentTargetRuleVersion.rule_id == rule.id
        )
    )
    run = DeploymentRun(
        deployment_id=version.deployment_id,
        deployment_version_id=version.id,
        rule_version_id=rule_version.id,
        total_devices=1,
    )
    db_session.add(run)
    await db_session.flush()
    assignment = DeviceDeployment(
        device_id=device.device_id,
        deployment_id=version.deployment_id,
        desired_version_id=version.id,
        desired_state="DEPLOYED",
        source="TARGET_RULE",
        rule_version_id=rule_version.id,
    )
    db_session.add(assignment)
    await db_session.flush()
    db_session.add(
        DeploymentExecution(
            run_id=run.id,
            device_deployment_id=assignment.id,
            deployment_version_id=version.id,
            rule_version_id=rule_version.id,
            generation=1,
            content_hash=version.content_hash,
            state="SUCCEEDED",
            trigger_source="TARGET_RULE",
        )
    )
    await db_session.flush()
    return rule_version


@pytest.mark.integration
async def test_device_maintenance_mode_can_be_read_updated_and_listed(
    client, maintenance_rollout_fixture
):
    _version, _rule, eligible, maintenance = maintenance_rollout_fixture

    read = await client.get(f"/devices/{maintenance.device_id}/maintenance-mode")
    assert read.status_code == 200, read.text
    assert read.json() == {
        "device_id": maintenance.device_id,
        "maintenance_mode": True,
    }

    updated = await client.patch(
        f"/devices/{eligible.device_id}/maintenance-mode",
        json={"maintenance_mode": True},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["maintenance_mode"] is True

    listing = await client.get("/devices/maintenance-mode")
    assert listing.status_code == 200, listing.text
    listed_by_id = {row["device_id"]: row for row in listing.json()}
    assert listed_by_id[eligible.device_id]["maintenance_mode"] is True
    assert listed_by_id[maintenance.device_id]["maintenance_mode"] is True


@pytest.mark.integration
async def test_turning_maintenance_mode_off_schedules_original_automatic_deployment(
    client, db_session, maintenance_rollout_fixture
):
    version, rule, _eligible, maintenance = maintenance_rollout_fixture
    await add_maintenance_execution(db_session, maintenance)
    await add_original_automatic_execution(db_session, version, rule, maintenance)

    response = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["maintenance_mode"] is False

    device_execution = await db_session.scalar(
        select(DeploymentExecution)
        .join(
            DeviceDeployment,
            DeploymentExecution.device_deployment_id == DeviceDeployment.id,
        )
        .where(
            DeviceDeployment.device_id == maintenance.device_id,
            DeploymentExecution.trigger_source == "DEVICE",
        )
    )
    assert device_execution is not None
    assert device_execution.deployment_version_id == version.id

    queued_device = await db_session.scalar(
        select(DeploymentRunDevice).where(
            DeploymentRunDevice.run_id == device_execution.run_id,
            DeploymentRunDevice.device_id == maintenance.device_id,
        )
    )
    assert queued_device is not None
    dispatch_job = await db_session.scalar(
        select(DeploymentDispatchJob).where(
            DeploymentDispatchJob.execution_id == device_execution.id
        )
    )
    assert dispatch_job is not None


@pytest.mark.integration
async def test_turning_maintenance_mode_off_without_original_schedules_cleanup_after_execution(
    client, db_session, maintenance_rollout_fixture
):
    _version, _rule, _eligible, maintenance = maintenance_rollout_fixture
    await add_maintenance_execution(db_session, maintenance)
    response = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["maintenance_mode"] is False

    mode = await client.get(
        f"/devices/{maintenance.device_id}/maintenance-mode"
    )
    assert mode.status_code == 200, mode.text
    assert mode.json()["maintenance_mode"] is False

    cleanup_execution = await db_session.scalar(
        select(DeploymentExecution)
        .join(
            DeviceDeployment,
            DeploymentExecution.device_deployment_id == DeviceDeployment.id,
        )
        .where(
            DeviceDeployment.device_id == maintenance.device_id,
            DeploymentExecution.trigger_source == "DEVICE",
        )
    )
    assert cleanup_execution is not None
    cleanup_deployment = await db_session.scalar(
        select(Deployment)
        .join(DeploymentVersion, DeploymentVersion.deployment_id == Deployment.id)
        .where(DeploymentVersion.id == cleanup_execution.deployment_version_id)
    )
    assert cleanup_deployment is not None
    assert cleanup_deployment.maintenance_device_id == maintenance.device_id
    cleanup_version = await db_session.get(
        DeploymentVersion, cleanup_execution.deployment_version_id
    )
    assert cleanup_version is not None
    definition = json.loads(cleanup_version.definition)
    assert definition["modules"] == []
    assert definition["runtime"]["edge_agent"]["image"]
    assert definition["runtime"]["edge_hub"]["image"]
    dispatch_job = await db_session.scalar(
        select(DeploymentDispatchJob).where(
            DeploymentDispatchJob.execution_id == cleanup_execution.id
        )
    )
    assert dispatch_job is not None


@pytest.mark.integration
async def test_turning_maintenance_mode_off_without_maintenance_execution_does_not_dispatch(
    client, db_session, maintenance_rollout_fixture
):
    version, rule, _eligible, maintenance = maintenance_rollout_fixture
    await add_maintenance_execution(
        db_session,
        maintenance,
        triggered_at=maintenance.maintenance_mode_started_at - timedelta(seconds=1),
    )
    await add_original_automatic_execution(db_session, version, rule, maintenance)

    response = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["maintenance_mode"] is False
    await db_session.refresh(maintenance)
    assert maintenance.maintenance_mode_started_at is None

    device_executions = (
        await db_session.scalars(
            select(DeploymentExecution)
            .join(
                DeviceDeployment,
                DeploymentExecution.device_deployment_id == DeviceDeployment.id,
            )
            .where(
                DeviceDeployment.device_id == maintenance.device_id,
                DeploymentExecution.trigger_source == "DEVICE",
            )
        )
    ).all()
    assert device_executions == []
    dispatch_jobs = (
        await db_session.scalars(select(DeploymentDispatchJob))
    ).all()
    assert dispatch_jobs == []


@pytest.mark.integration
async def test_turning_maintenance_mode_off_before_manual_deployment_is_applied_does_not_dispatch(
    client, db_session, maintenance_rollout_fixture
):
    version, rule, _eligible, maintenance = maintenance_rollout_fixture
    await add_maintenance_execution(db_session, maintenance, state="SUBMITTED")
    await add_original_automatic_execution(db_session, version, rule, maintenance)

    response = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["maintenance_mode"] is False

    dispatched = await db_session.scalar(
        select(DeploymentExecution.id)
        .join(
            DeviceDeployment,
            DeploymentExecution.device_deployment_id == DeviceDeployment.id,
        )
        .where(
            DeviceDeployment.device_id == maintenance.device_id,
            DeploymentExecution.trigger_source == "DEVICE",
        )
    )
    assert dispatched is None


@pytest.mark.integration
async def test_enabling_maintenance_mode_resets_existing_copy_from_original(
    client, db_session, maintenance_rollout_fixture
):
    original_version, rule, _eligible, maintenance = maintenance_rollout_fixture
    prior_session_started_at = maintenance.maintenance_mode_started_at
    await add_original_automatic_execution(
        db_session, original_version, rule, maintenance
    )
    edited_copy = Deployment(
        name=f"Edited maintenance copy {uuid4()}",
        deployment_type="IOTEDGE",
        maintenance_device_id=maintenance.device_id,
    )
    db_session.add(edited_copy)
    await db_session.flush()
    edited_version = DeploymentVersion(
        deployment_id=edited_copy.id,
        version=1,
        content_hash="sha256:edited",
        definition='{"modules":[{"name":"old-manual-module"}]}',
        change_note="Edited maintenance version",
    )
    db_session.add(edited_version)
    await db_session.flush()

    turned_off = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": False},
    )
    assert turned_off.status_code == 200, turned_off.text
    assert turned_off.json()["maintenance_mode"] is False

    turned_on = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-mode",
        json={"maintenance_mode": True},
    )
    assert turned_on.status_code == 200, turned_on.text
    assert turned_on.json()["maintenance_mode"] is True
    await db_session.refresh(maintenance)
    assert maintenance.maintenance_mode_started_at > prior_session_started_at

    refreshed_version = await db_session.scalar(
        select(DeploymentVersion).where(
            DeploymentVersion.deployment_id == edited_copy.id
        )
    )
    assert refreshed_version is not None
    assert refreshed_version.id == edited_version.id
    assert refreshed_version.definition == original_version.definition
    assert refreshed_version.content_hash == original_version.content_hash


@pytest.mark.integration
async def test_maintenance_deployment_tracks_applied_hash_for_current_session(
    client, db_session, maintenance_rollout_fixture
):
    original_version, rule, _eligible, maintenance = maintenance_rollout_fixture
    await add_original_automatic_execution(
        db_session, original_version, rule, maintenance
    )

    copied = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-deployment"
    )
    assert copied.status_code == 201, copied.text
    assert copied.json()["last_applied_execution"] is None
    assert copied.json()["modified_deployment_applied"] is False
    assert copied.json()["current_changes_not_applied"] is False

    updated = await client.put(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-deployment",
        json={
            "change_note": "Modified maintenance deployment",
            "definition": {
                "runtime": {"routes": {"toCloud": "FROM /messages/* INTO $upstream"}},
                "modules": [],
            },
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["current_changes_not_applied"] is True

    created = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-executions",
        json={
            "deployment_version_id": updated.json()["version"]["id"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text
    execution = await db_session.scalar(
        select(DeploymentExecution).where(
            DeploymentExecution.run_id == UUID(created.json()["id"])
        )
    )
    assert execution is not None
    assert execution.content_hash == updated.json()["version"]["content_hash"]
    execution.state = "APPLIED"
    await db_session.commit()

    applied = await client.post(
        f"/deployment-management/devices/{maintenance.device_id}/maintenance-deployment"
    )
    assert applied.status_code == 201, applied.text
    applied_execution = applied.json()["last_applied_execution"]
    assert applied_execution["run_id"] == created.json()["id"]
    assert applied_execution["content_hash"] == updated.json()["version"]["content_hash"]
    assert applied.json()["modified_deployment_applied"] is True
    assert applied.json()["current_changes_not_applied"] is False


@pytest.mark.integration
async def test_preview_includes_but_execution_skips_maintenance_devices(
    client, db_session, maintenance_rollout_fixture
):
    version, rule, eligible, maintenance = maintenance_rollout_fixture
    preview = await client.post(
        "/deployment-management/executions/preview",
        json={"deployment_version_id": version.id, "rule_id": rule.id},
    )
    assert preview.status_code == 200, preview.text
    preview_devices = {
        row["device_id"]: row
        for row in preview.json()["matching_devices"]
    }
    assert preview_devices[eligible.device_id]["maintenance_mode"] is False
    assert preview_devices[maintenance.device_id]["maintenance_mode"] is True

    created = await client.post(
        "/deployment-management/executions",
        json={
            "deployment_version_id": version.id,
            "rule_version_id": preview.json()["rule_version_id"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["total_devices"] == 1

    run_devices = (
        await db_session.scalars(
            select(DeploymentRunDevice).where(
                DeploymentRunDevice.run_id == created.json()["id"]
            )
        )
    ).all()
    assert [row.device_id for row in run_devices] == [eligible.device_id]
    assert all(row.device_id != maintenance.device_id for row in run_devices)
