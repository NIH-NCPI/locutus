"""
Confirm get_editor returns expected response (email address) from session.
"""

import pytest

from locutus.api import get_editor
from flask import g, has_request_context
from . import _Owner, client


@pytest.fixture
def example_body():
    yield {
        "editor": "editor@test.nowhere",
        "mappings": [
            {
                "code": "data",
                "display": "Mapped Display display",
                "system": "http://purl.obolibrary.org/obo/hp.owl",
            }
        ],
    }

def test_get_editor_ignores_body_editor(client, example_body):
    with client.application.test_request_context():
        g.current_user = {"user_id": "u1", "email": "me@example.com",
                          "institutionIds": [], "role": "user"}
        assert get_editor(example_body, "ignored@email.com") == "me@example.com"
        assert "editor" not in example_body

def test_get_editor_outside_request_uses_passed_editor(example_body):
    assert get_editor(example_body, "explicit@example.com") == "explicit@example.com"
