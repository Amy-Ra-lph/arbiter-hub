"""Shared SlowAPI limiter instance.

Route modules decorated with ``@limiter.limit`` must use this exact instance:
SlowAPI keys route limits per endpoint function on the limiter that applied the
decorator, and the app wires the same object into ``app.state.limiter``. Having
several module-local limiters meant the app-level wiring and the decorators
never agreed on storage or registration.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address)
