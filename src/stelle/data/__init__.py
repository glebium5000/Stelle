"""Data workbench.

Importing this package registers the data actions with the core registry,
the notebook actions among them.
"""

from stelle.data import actions as actions
from stelle.data.notebooks import actions as notebook_actions

__all__ = ["actions", "notebook_actions"]
