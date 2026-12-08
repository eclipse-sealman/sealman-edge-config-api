import logging
from datetime import datetime, timezone

from db.repos.device_config_state import DeviceConfigStateRepository
from db.session import AsyncSessionLocal, get_repository

from .service import reconcile

logger = logging.getLogger("EdgeConfigAPI")


async def process_pending_config_applies():
    """Finish the activations of devices which applied (or failed to apply) their configuration on their own,
    i.e. at the scheduled poll, without anybody looking at the UI."""
    async with AsyncSessionLocal() as session:
        repo = get_repository(DeviceConfigStateRepository)(session)
        device_ids = await repo.list_applying_device_ids(datetime.now(timezone.utc))
        if device_ids:
            logger.info(f"Checking {len(device_ids)} devices waiting to apply their configuration")
        for device_id in device_ids:
            await reconcile(device_id, repo)
