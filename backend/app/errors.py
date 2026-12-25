from fastapi import HTTPException


class AppError(Exception):
    def __init__(self, message: str, status_code: int = 422, errors: dict | None = None) -> None:
        self.message = message
        self.status_code = status_code
        self.errors = errors
        super().__init__(message)


def http_error(
    message: str, status_code: int = 422, errors: dict | None = None, headers: dict[str, str] | None = None
) -> HTTPException:
    payload: dict = {"message": message}
    if errors:
        payload["errors"] = errors
    return HTTPException(status_code=status_code, detail=payload, headers=headers)
