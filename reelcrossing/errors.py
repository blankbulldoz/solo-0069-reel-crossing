class Rejected(Exception):
    def __init__(self, code, message, status=400, evidence=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.evidence = evidence
