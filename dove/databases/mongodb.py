from pymongo import MongoClient
from pymongo.errors import PyMongoError


def create_client(uri):
    client = MongoClient(uri, serverSelectionTimeoutMS=3000)
    try:
        client.admin.command("ping")
    except PyMongoError as error:
        client.close()
        raise RuntimeError(
            f"Cannot connect to configured MongoDB: {error}. Check the URI and "
            "ensure MongoDB is running, or remove the database from dove.toml."
        ) from error
    return client
