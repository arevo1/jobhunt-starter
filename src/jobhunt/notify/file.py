"""File notifier: writes the digest to <outputs>/digest_<local date>.html. What a dry run uses instead of
sending anything; it can also be listed in `digest.notifiers` to keep a copy of every digest. Attachments
stay where the tailor stage wrote them (data/outputs/<job_id>/resume.pdf); the returned line names them."""
from __future__ import annotations

from jobhunt.core.registry import register

from .base import Attachment, NotifierDeps


@register("notifier", "file")
class FileNotifier:
    name = "file"

    def __init__(self, deps: NotifierDeps):
        self.outputs = deps.outputs
        self.clock = deps.clock

    def send(self, subject: str, html: str, attachments: list[Attachment]) -> str:
        path = self.outputs / f"digest_{self.clock.now():%Y-%m-%d}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(html, encoding="utf-8")
        listed = f" (attachments not copied: {', '.join(a.filename for a in attachments)})" if attachments else ""
        return f"wrote {path}{listed}"
