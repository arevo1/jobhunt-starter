"""Resume engine: deterministic tailoring of a frozen, truthful resume bank to one posting. Zero LLM calls.

Flow (engine.tailor):
    bank + vocabulary + TailorRequest
      → matching   (JD keywords → weighted canonicals)
      → selection  (organisation → project → bullet picks, must-have coverage)
      → doc        (renderer-agnostic ResumeDoc, built through the configured transforms)
      → validate   (configured validators: frozen text, bank text, numbers)
      → render/fit (configured renderers; configured drop steps until the page budget holds)
      → report     (selection, drops, coverage, substitutions, gaps)

Extension points are plugins (see jobhunt.core.registry) chosen in config/resume.yaml:
    transform, validator, drop_step, renderer.
"""
