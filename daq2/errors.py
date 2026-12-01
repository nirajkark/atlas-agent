"""Errors shared by the DAQ-2 modules."""


class PBeastError(Exception):
    """The requested data could not be delivered. `code` is machine-readable.

    An error is never a state: callers must report it, not turn it into "not running".
    """

    def __init__(self, code: str, detail: str, source: str | None = None):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail, self.source = code, detail, source

    def as_dict(self) -> dict:
        r = {"available": False, "reason": self.code, "detail": self.detail}
        if self.source:
            r["source"] = self.source
        return r
