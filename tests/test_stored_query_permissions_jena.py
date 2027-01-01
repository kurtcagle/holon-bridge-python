"""Every test of ``test_stored_query_permissions`` again, on a real Jena Fuseki (``pytest -m jena``).

Set up as for ``test_rule_validation_jena``, whose fixtures it uses. No test here needs
``/shacl``, so any scratch server will do.
"""

from __future__ import annotations

import pytest

from .test_jena_acl_lane import jena_server  # noqa: F401
from .test_stored_query_permissions import *  # noqa: F403
from .test_rule_validation_jena import make_world, world  # noqa: F401

pytestmark = pytest.mark.jena
