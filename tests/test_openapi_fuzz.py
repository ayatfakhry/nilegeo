"""Property-based API tests: Schemathesis generates requests from the OpenAPI schema; every response must conform
to the schema and the server must never return a 5xx."""
import os

import pytest

schemathesis = pytest.importorskip("schemathesis")
from hypothesis import HealthCheck, given, settings  # noqa: E402

from schemathesis.specs.openapi.checks import positive_data_acceptance  # noqa: E402

from nilegeo.api import create_app  # noqa: E402


def _fuzz(root, dsn, examples):
    schema = schemathesis.openapi.from_asgi("/openapi.json", create_app(root, dsn=dsn))
    ops = [r.ok() for r in schema.get_all_operations()]
    assert len(ops) >= 6
    for op in ops:
        @given(op.as_strategy())
        @settings(max_examples=examples, deadline=None, suppress_health_check=list(HealthCheck), database=None)
        def run(case):
            # Collection ids and bbox values are valid strings in the schema but must also exist / be ordered,
            # so a 404 or 400 for generated ids and boxes is correct. Every other check stays on.
            case.call_and_validate(excluded_checks=[positive_data_acceptance])
        run()


def test_openapi_conforms_duckdb(built):
    _fuzz(built[0], None, 40)


@pytest.mark.skipif(not os.environ.get("NILEGEO_TEST_DSN"), reason="NILEGEO_TEST_DSN not set")
def test_openapi_conforms_postgis(built):
    from nilegeo.postgis import load
    dsn = os.environ["NILEGEO_TEST_DSN"]
    load(built[0], dsn)
    _fuzz(built[0], dsn, 25)
