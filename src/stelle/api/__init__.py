"""API client.

Importing this package registers the API actions with the core registry.
"""

from stelle.api import actions as actions
from stelle.api import transfer as transfer

__all__ = ["actions", "transfer"]
