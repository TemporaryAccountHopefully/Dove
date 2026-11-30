from abc import ABC, abstractmethod


class Job(ABC):
    max_retries = 0

    @property
    def name(self):
        return type(self).__name__

    @property
    def databases(self):
        return self.context["databases"]

    def database(self, name):
        return self.databases[name]

    def collection(self, database, collection):
        return self.database(database)[collection]

    @abstractmethod
    def run(self):
        """Execute this job."""
