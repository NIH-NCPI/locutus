"""
End-to-end regression coverage for who a change is attributed to: the
signed-in user's email, whatever "editor" the request body claims, through
both credential paths (browser session and API token). A bug once stored
the user's id instead of the email; user testing caught it before any of
these existed.
"""

import json

import pytest

from locutus.model.user_input import MappingConversation, MappingVote

from . import _Owner, client
from .test_terminology import ftd_concept_relationships, sample_terminology

CLAIMED_EDITOR = "someone-else@example.com"
OWNER_EMAIL = "attributed-owner@example.com"


def _headers(owner, via):
    # token_headers() also drops the session cookie, so the token path
    # really is token-only.
    return owner.token_headers() if via == "token" else {}


def _assert_no_user_id(owner, payload):
    """The specific failure this file guards against -- the user id stored
    where the email belongs."""
    assert owner.user.id not in json.dumps(payload)


@pytest.mark.parametrize("via", ["session", "token"])
def test_vote_is_attributed_to_signed_in_email(client, sample_terminology, via):
    owner = _Owner(client, email=OWNER_EMAIL)
    url = (
        f"/api/Terminology/{sample_terminology.id}"
        "/user_input/C1/mapping/M1/mapping_votes"
    )
    try:
        owner.own(sample_terminology)
        headers = _headers(owner, via)

        response = client.put(
            url, json={"editor": CLAIMED_EDITOR, "vote": "up"}, headers=headers
        )
        assert response.status_code == 200

        stored = client.get(url, headers=headers).json["mapping_votes"]
        assert list(stored) == [OWNER_EMAIL]
        assert stored[OWNER_EMAIL]["vote"] == "up"
        _assert_no_user_id(owner, stored)
    finally:
        vote = MappingVote.get(
            terminology_id=sample_terminology.id,
            source_code="C1",
            mapped_code="M1",
            return_instance=True,
        )
        if vote is not None:
            vote.delete(hard_delete=True)
        owner.cleanup()


@pytest.mark.parametrize("via", ["session", "token"])
def test_conversation_is_attributed_to_signed_in_email(client, sample_terminology, via):
    owner = _Owner(client, email=OWNER_EMAIL)
    url = (
        f"/api/Terminology/{sample_terminology.id}"
        "/user_input/C1/mapping/M1/mapping_conversations"
    )
    try:
        owner.own(sample_terminology)
        headers = _headers(owner, via)

        response = client.put(
            url, json={"editor": CLAIMED_EDITOR, "note": "a comment"}, headers=headers
        )
        assert response.status_code == 200

        [note] = client.get(url, headers=headers).json["mapping_conversations"]
        assert note["user_id"] == OWNER_EMAIL
        assert note["note"] == "a comment"
        _assert_no_user_id(owner, note)
    finally:
        conversation = MappingConversation.get(
            terminology_id=sample_terminology.id,
            source_code="C1",
            mapped_code="M1",
            return_instance=True,
        )
        if conversation is not None:
            conversation.delete(hard_delete=True)
        owner.cleanup()


@pytest.mark.parametrize("via", ["session", "token"])
def test_mapping_provenance_is_attributed_to_signed_in_email(
    client, ftd_concept_relationships, sample_terminology, via
):
    owner = _Owner(client, email=OWNER_EMAIL)
    try:
        owner.own(sample_terminology)
        headers = _headers(owner, via)

        response = client.put(
            f"/api/Terminology/{sample_terminology.id}/mapping/C1",
            json={
                "editor": CLAIMED_EDITOR,
                "mappings": [
                    {
                        "code": "HP:0001250",
                        "display": "Seizure",
                        "system": "http://purl.obolibrary.org/obo/hp.owl",
                    }
                ],
            },
            headers=headers,
        )
        assert response.status_code == 201

        response = client.get(
            f"/api/Provenance/Terminology/{sample_terminology.id}/code/C1",
            headers=headers,
        )
        changes = response.json["provenance"]["C1"]["changes"]
        assert changes
        assert {change["editor"] for change in changes} == {OWNER_EMAIL}
        _assert_no_user_id(owner, changes)
    finally:
        owner.cleanup()
