"""
Confirm get_editor returns expected response (email address) from session.
"""

import pytest
from flask import g, has_request_context

from locutus.api import get_editor

from . import _Owner, client
from .test_terminology import ftd_concept_relationships, sample_terminology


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
    test_owner = _Owner(client)
    try:
        with client.application.test_request_context():
            g.current_user = {
                "user_id": test_owner.user.id,
                "institutionIds": [],
                "role": "user",
            }
            assert (
                get_editor(example_body, "ignored@email.com")
                == "test-owner@example.com"
            )
            assert "editor" not in example_body
    finally:
        test_owner.cleanup()


def test_get_editor_token_ignores_body_editor(client, sample_terminology):
    test_owner = _Owner(client)

    try:
        test_owner.own(sample_terminology)
        headers = test_owner.token_headers()
        headers["Content-Type"] = "application/json"
        response = client.put(
            "/api/Terminology/ontology-one/mapping/C1",
            json={
                "editor": "ignored",
                "mappings": [
                    {
                        "code": "HP:0001250",
                        "display": "Mapped Display",
                        "system": "http://purl.obolibrary.org/obo/hp.owl",
                    }
                ],
            },
            headers=headers,
        )

        assert get_editor(response.json, editor=None) == "test-owner@example.com"

    finally:
        test_owner.cleanup()


def test_get_editor_token_no_body_editor(client, sample_terminology):
    test_owner = _Owner(client)

    try:
        test_owner.own(sample_terminology)
        headers = test_owner.token_headers()
        headers["Content-Type"] = "application/json"
        response = client.put(
            "/api/Terminology/ontology-one/mapping/C1",
            json={
                "mappings": [
                    {
                        "code": "HP:0001250",
                        "display": "Mapped Display",
                        "system": "http://purl.obolibrary.org/obo/hp.owl",
                    }
                ]
            },
            headers=headers,
        )

        assert get_editor(response.json, editor=None) == "test-owner@example.com"

    finally:
        test_owner.cleanup()


def test_get_editor_outside_request_uses_passed_editor(example_body):
    assert get_editor(example_body, "explicit@example.com") == "explicit@example.com"
