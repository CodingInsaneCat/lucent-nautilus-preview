"""Shared, process-lifetime XDG cache for the GLib/GIO test suite."""
import os
import tempfile

# GLib caches XDG paths process-wide. Never replace this directory during
# unittest discovery; all thumbnail fixtures must use the same root.
cache = tempfile.TemporaryDirectory(prefix="lucent-tests-")
os.environ["XDG_CACHE_HOME"] = cache.name
