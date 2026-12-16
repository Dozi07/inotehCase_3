import os
from uuid import UUID
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI()
service = os.environ["SERVICE"]


class Input(BaseModel):
    run_id: UUID
    service: str
    groups: dict[str, int]
    simulate: bool = False


@app.get("/health")
def health():
    return {"service": service}


@app.post("/calculate")
def calculate(data: Input):
    if data.service != service:
        raise HTTPException(422, "Wrong service")
    print(service, data.run_id, "demo" if data.simulate else "calculate", flush=True)
    if data.simulate:
        raise HTTPException(503, "Demo failure")
    result = {"largest_group": max(data.groups.values(), default=0)} if service == "limits-service" else {
        "group_count": len(data.groups)}
    return {"run_id": str(data.run_id), "service": service, "demo": True,
            "rows": sum(data.groups.values()), **result,
            "reason": "Имитация выполнена. Финансовые показатели не рассчитывались."}
