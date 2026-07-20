"""L3 integration tests against live Qencode QA.

Auto-skipped unless ``L3_INTEGRATION=1`` is set in the environment and every
required ``L3_*`` env var (see ``_support/env.py``) is populated. Without
those, this package collects but every test reports as skipped.
"""
