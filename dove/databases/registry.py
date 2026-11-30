from .mongodb import create_client


class Databases:
    def __init__(self):
        self.enabled = True
        self._clients = {}
        self._databases = {}

    def register_mongodb(self, name, uri, database_name):
        if name in self._databases:
            raise ValueError(f"Database already registered: {name}")
        if uri not in self._clients:
            self._clients[uri] = create_client(uri)
        database = self._clients[uri][database_name]
        self._databases[name] = database
        return database

    def __getitem__(self, name):
        if not self.enabled:
            raise RuntimeError("MongoDB is disabled; enable it in dove.toml to access databases.")
        return self._databases[name]

    def close(self):
        for client in self._clients.values():
            client.close()
        self._clients.clear()
        self._databases.clear()
