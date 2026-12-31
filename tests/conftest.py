import os

# Tests need a real (non-placeholder) SECRET_KEY because app.config validates it at import time.
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only")
