"""
End-to-end: anything a user creates is editable by everyone in the
creator's institutions, at the default visibility. Regression coverage for
a colleague at the same institution getting 403 when voting on a newly
created table, or mapping one of its enum values.
"""

import pytest

from locutus.model.table import Table
from locutus.model.user_input import MappingVote

from . import _Owner, client

INSTITUTION = "shared-institution"


@pytest.fixture
def colleagues_table(client):
    """A table with one enum variable (and one code in that enum's
    terminology), created through the API by one user. Yields
    (table_id, enum_terminology_id), with nobody logged in yet."""
    creator = _Owner(client, email="creator@example.com", institution_ids=[INSTITUTION])
    table = enum_terminology = None
    try:
        response = client.post(
            "/api/Table",
            json={
                "name": "Colleague's Table",
                "url": "http://ftd.unit.tests/institution_access/table",
                "description": "Created by a colleague",
            },
        )
        assert response.status_code == 201
        table_id = response.json["id"]

        response = client.put(
            f"/api/Table/{table_id}/variable/status",
            json={"data_type": "ENUMERATION", "description": "An enum"},
        )
        assert response.status_code == 201

        table = Table.get(table_id)
        assert table is not None
        variable = table.get_variable("status")
        assert variable is not None
        enum_terminology = variable.get_terminology()
        assert enum_terminology is not None

        response = client.put(
            f"/api/Terminology/{enum_terminology.id}/code/active",
            json={"code": "active", "display": "Active"},
        )
        assert response.status_code == 201

        yield table_id, enum_terminology.id
    finally:
        if table is not None:
            vote = MappingVote.get(
                terminology_id=table.terminology.reference_id(),
                source_code="status",
                mapped_code="M1",
                return_instance=True,
            )
            if vote:
                vote.delete(hard_delete=True)
            shadow = table.terminology.dereference()
            table.delete(hard_delete=True)
            shadow.delete(hard_delete=True)
        if enum_terminology is not None:
            enum_terminology.delete(hard_delete=True)
        creator.cleanup()


def _vote(client, table_id):
    return client.put(
        f"/api/Table/{table_id}/user_input/status/mapping/M1/mapping_votes",
        json={"vote": "up"},
    )


def _map_enum(client, terminology_id):
    return client.put(
        f"/api/Terminology/{terminology_id}/mapping/active",
        json={
            "mappings": [
                {
                    "code": "HP:0001250",
                    "display": "Seizure",
                    "system": "http://purl.obolibrary.org/obo/hp.owl",
                }
            ]
        },
    )


@pytest.mark.parametrize(
    "institution_ids", [[INSTITUTION], ["other-institution", INSTITUTION]]
)
def test_same_institution_colleague_can_vote_and_map(
    client, colleagues_table, institution_ids
):
    table_id, enum_terminology_id = colleagues_table
    colleague = _Owner(
        client, email="colleague@example.com", institution_ids=institution_ids
    )
    try:
        assert _vote(client, table_id).status_code == 200
        assert _map_enum(client, enum_terminology_id).status_code == 201
    finally:
        colleague.cleanup()


def test_other_institution_can_view_but_not_edit(client, colleagues_table):
    table_id, enum_terminology_id = colleagues_table
    outsider = _Owner(
        client, email="outsider@example.com", institution_ids=["other-institution"]
    )
    try:
        assert client.get(f"/api/Table/{table_id}").status_code == 200
        assert _vote(client, table_id).status_code == 403
        assert _map_enum(client, enum_terminology_id).status_code == 403
    finally:
        outsider.cleanup()
