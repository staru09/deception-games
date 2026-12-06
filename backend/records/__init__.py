"""Records of every game in Supabase (REST only). A no-op without SUPABASE_URL and SUPABASE_SERVICE_KEY."""
import os

from records.writer import Records

_instance = None


def records():
    global _instance
    if _instance is None:
        _instance = Records(os.environ.get("SUPABASE_URL"), os.environ.get("SUPABASE_SERVICE_KEY"))
    return _instance


def reset():
    """Forget the instance; the next records() reads the environment again (for tests)."""
    global _instance
    _instance = None
