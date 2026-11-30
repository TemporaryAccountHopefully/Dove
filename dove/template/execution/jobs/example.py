from dove import Job

class ExampleJob(Job):
    def __init__(self, message):
        self.message = message

    def run(self):
        return {"message": self.message}
