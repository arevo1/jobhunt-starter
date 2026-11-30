"""Import every built-in plugin module so it registers (registration happens on import).
New plugin module (source, stage, notifier, ...) → add one import here, then list it in config."""
from jobhunt.notify import email, file  # noqa: F401  (notifier)
from jobhunt.resume import plugins as _resume_plugins  # noqa: F401  (transform, validator, drop_step, renderer)
from jobhunt.sources import himalayas, jobspy, remoteok, remotive  # noqa: F401  (source)
from jobhunt.stages import digest, draft, filter, rank, score, scrape, tailor  # noqa: F401  (stage)
