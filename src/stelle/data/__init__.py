"""Data workbench.

Importing this package registers the data actions with the core registry,
the notebook and chart template actions among them.
"""

from stelle.data import actions as actions
from stelle.data.charts import actions as chart_actions
from stelle.data.notebooks import actions as notebook_actions

__all__ = ["actions", "chart_actions", "notebook_actions"]
