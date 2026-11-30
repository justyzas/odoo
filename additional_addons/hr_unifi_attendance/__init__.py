from . import models
from . import wizard


def post_init_hook(env):
    """Create Lithuanian public holidays for the current and the next year."""
    env["resource.calendar.leaves"]._unifi_create_lt_public_holidays()
