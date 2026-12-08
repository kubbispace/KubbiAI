from kubbiai.models import ErrorCode


class ToolError(Exception):
    def __init__(self, code: ErrorCode):
        self.code = code
        super().__init__(code)


def reason(error: BaseException) -> str:
    """Diagnostic label for logs: exception type plus safe detail, never a message or credential."""
    name = type(error).__name__
    if isinstance(error, ToolError):
        return f"{name}:{error.code}"
    # httpx raises RuntimeError (not AttributeError) when an error has no request or response.
    try:
        response = getattr(error, "response", None)
    except RuntimeError:
        response = None
    try:
        request = getattr(error, "request", None)
    except RuntimeError:
        request = None
    if response is not None and request is not None:
        return f"{name}:status={response.status_code} {request.method} {request.url.path}"
    if request is not None:
        return f"{name}:{request.method} {request.url.host}{request.url.path}"
    return name
