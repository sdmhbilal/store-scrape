from pathlib import Path

from app.core.config import Settings
from app.scraping.errors import LiveScrapingDisabled


def ensure_live_scraping_allowed(settings: Settings) -> None:
    """Raise unless the switch is on and a permission record exists."""
    if not settings.topdawg_live_scraping:
        raise LiveScrapingDisabled("TOPDAWG_LIVE_SCRAPING is false")
    path = Path(settings.topdawg_permission_file)
    if not path.is_file() or not path.read_text().strip():
        raise LiveScrapingDisabled(f"No permission record at {path}")
