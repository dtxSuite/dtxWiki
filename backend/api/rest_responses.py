from backend.schemas.common import RESTErrorBody

REST_ERROR_RESPONSES = {
    401: {"model": RESTErrorBody},
    403: {"model": RESTErrorBody},
    404: {"model": RESTErrorBody},
    409: {"model": RESTErrorBody},
    422: {"model": RESTErrorBody},
}


def upsert_rest_responses(model: type, reuse_description: str) -> dict:
    """OpenAPI responses for create-or-reuse POST routes.

    The decorator-level ``status_code=201`` documents the creation path;
    the explicit 200 entry documents the reuse path so clients can rely on
    201 to detect that a new resource was created.
    """
    return {
        200: {"model": model, "description": reuse_description},
        **REST_ERROR_RESPONSES,
    }
