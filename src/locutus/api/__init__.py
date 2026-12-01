#from locutus.sessions import SessionManager
from flask import g, has_request_context

from locutus import get_code_index
from locutus.model.user import User

default_headers = [
    ("Content-Type", "application/fhir+json"),
]


# Whenever you delete a document where a collection is anchored, you must also
# delete the collection, since the document's delete doesn't actually know
# anything about the collection itself.
def delete_collection(collection, batch_size=100):
    del_count = batch_size
    total_deleted = 0
    while del_count > 0:
        del_count = 0
        docs = collection.list_documents(page_size=batch_size)
        for doc in docs:
            doc.delete()
            del_count += 1  # noqa: SIM113 - also drives the outer while loop, not just an index
            total_deleted += 1

    return total_deleted


def get_editor(body, editor):
    if body and "editor" in body:
        del body["editor"]

    if not has_request_context():
        return editor
    user = g.get("current_user")
    if user:
        if 'email' in user:
            return user['email']
        else:
            user = User.get(user['user_id'])
            if user:
                return user.email
    #return user_id


def generate_paired_string(thing_one, thing_two):
    """
    Returns the parameters as a string separated by a pipe.
    Use case: Identifying a mapping. code|mapping
    """
    return f"{thing_one}|{thing_two}"


def generate_mapping_index(thing_one, thing_two):
    """
    Returns the parameters as a string separated by a pipe.

    Ensures the mapping's identifier/index is formatted properly for db indexing

    Use case: Identifying a mapping. code|mapping
    """
    index_left = get_code_index(thing_one)
    index_right = get_code_index(thing_two)

    return generate_paired_string(index_left, index_right)
