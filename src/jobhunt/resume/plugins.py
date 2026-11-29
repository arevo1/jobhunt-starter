"""Import every built-in resume plugin so it registers. New plugin module → add one import here."""
from . import (  # noqa: F401
    fit,
    render,
    transforms,
    validate,
)
