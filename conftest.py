"""
Root-level pytest configuration.
"""

import constants

constants.EXTENSIONS_HTTP_UPSTREAM_ALLOWLIST = "127.0.0.1:*,localhost:*,widgets.example:*"
# The default is empty: no core permission can be given to an extension.
constants.EXTENSIONS_GRANTABLE_PERMISSIONS = "device.read,device.endpoint.read"
