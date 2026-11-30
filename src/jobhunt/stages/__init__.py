"""Pipeline stage plugins: one module per stage, each `@register("stage", "<name>")`, run in the order
of profile.yaml `pipeline.stages`. Stages share data only through the DB and jobhunt.core.contracts."""
