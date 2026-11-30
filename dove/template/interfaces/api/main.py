from fastapi import HTTPException
from pydantic import BaseModel

from app import app
from execution.jobs.example import ExampleJob


class ExampleRequest(BaseModel):
    message: str


@app.api.get("/health")
def health():
    return {"status": "ok"}


@app.api.post("/example", status_code=202)
def example(request: ExampleRequest):
    return app.submit(ExampleJob(request.message))


@app.api.get("/example/{job_id}")
def example_status(job_id: str):
    record = app.status(job_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return record
