"""
Confirm get_editor returns expected response (email address) from session.
"""

import pytest

from locutus.api import get_editor

from . import _Owner, client


@pytest.fixture
def example_body():
    yield {
        "editor": "editor@test.nowhere",
        "mappings": [
            {
                "code": "data",
                "display": f"Mapped Display display",
                "system": "http://purl.obolibrary.org/obo/hp.owl",
            }
        ],
    }

# The editor used to be how we tracked who to attribute these
# comments, mappings. We can keep the same function, but simply
# use the logged in user's email
def test_get_editor_valid_session_with_editor(client, example_body):
    test_owner = _Owner(client)

    with client.session_transaction() as sess:
        try:
            editor = get_editor(example_body, "ignored@email.com")
            assert editor == test_owner.user.email
        finally:
            test_owner.cleanup()

def test_get_editor_valid_session_without_editor(client, example_body):
    test_owner = _Owner(client)

    with client.session_transaction() as sess:

        try:
            editor = get_editor(example_body, editor=None)
            assert editor == test_owner.user.email
        finally:
            test_owner.cleanup()


def test_get_editor_invalid_session_with_editor(example_body):
    editor = get_editor(example_body, "ignored@email.com")
    assert editor is None

def test_get_editor_invalid_session_without_editor(example_body):
    editor = get_editor(example_body, editor=None)
    assert editor is None
