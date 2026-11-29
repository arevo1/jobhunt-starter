"""Core: the plugin registry, the stage contract and the data contracts shared by every module.

Nothing in core imports from feature packages (sources, llm, resume, notify, ...). Features depend on
core, never the other way round, so new features never require editing core.
"""
