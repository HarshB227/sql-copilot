from typing import Callable

from fastapi import FastAPI, HTTPException

from app.pipeline import Pipeline, build_pipeline
from app.schemas import AskRequest, AskResponse


def create_app(pipeline_factory: Callable[[], Pipeline] = build_pipeline) -> FastAPI:
    api = FastAPI(title="SQL Copilot")
    holder: dict[str, Pipeline] = {}

    def pipeline() -> Pipeline:
        if "p" not in holder:
            try:
                holder["p"] = pipeline_factory()
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        return holder["p"]

    @api.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @api.post("/ask", response_model=AskResponse)
    def ask(request: AskRequest) -> AskResponse:
        return pipeline().ask(request.question)

    return api


app = create_app()
