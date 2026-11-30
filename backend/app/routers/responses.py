from typing import Any

from app.schemas import ErrorEnvelope

API_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status_code: {"model": ErrorEnvelope, "description": "Consistent API error envelope"}
    for status_code in (403, 404, 409, 422, 500, 502, 503)
}
