"""Notebooks: Markdown files of prose, SQL cells, Python cells and charts.

`document.py` reads and writes the file without loss, `graph.py` works out
which cell reads which, `runtime.py` runs cells and keeps their state, and
`kernel.py` holds the Python process each notebook gets. Importing
`stelle.data` registers the notebook actions.
"""
