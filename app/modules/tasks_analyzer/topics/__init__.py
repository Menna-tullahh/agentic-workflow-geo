"""Topic packs: summary presets, default breakdown dimension and answer guidance per topic."""
from . import overdue_stale, status_progress

TOPIC_PACKS = {
    "status_progress": status_progress,
    "overdue_stale": overdue_stale,
}
