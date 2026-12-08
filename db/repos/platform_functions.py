from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class PlatformFunctionSettings:
    network_scan_enabled: bool = True
    azure_iot_edge_enabled: bool = True
    # Whether new devices may be provisioned via DPS (TPM); otherwise only SAS. Only relevant with IoT Edge enabled.
    azure_dps_enabled: bool = True


class PlatformFunctionsRepository(ABC):
    @abstractmethod
    async def get_functions(self) -> PlatformFunctionSettings:
        """Returns the saved settings, or the defaults if none were saved yet."""
        ...

    @abstractmethod
    async def save_functions(self, settings: PlatformFunctionSettings) -> PlatformFunctionSettings:
        ...
