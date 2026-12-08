"""API client.

Importing this package registers the API actions with the core registry.
"""

from stelle.api import actions as actions
from stelle.api import transfer as transfer
from stelle.api import tree_actions as tree_actions

__all__ = ["actions", "transfer", "tree_actions"]
