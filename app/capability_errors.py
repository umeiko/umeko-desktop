"""Structured errors and user-facing messages for local capability operations."""

FILE_IN_USE = '文件正在被当前任务使用，结束后可删除。'
CLEANUP_PENDING = '组件已移除，部分被占用的旧文件将在稍后自动清理。'


class NativeCapabilityError(ValueError):
    """A capability operation failure with a stable machine-readable code.

    Keeping ``code`` and ``message`` on the exception lets Qt/controller code
    preserve the native operation's distinction between an active lock and a
    permission or validation error.
    """

    def __init__(self, code: str, message: str | None = None):
        self.code = str(code or 'error')
        self.message = FILE_IN_USE if self.code == 'in_use' else (message or self.code)
        super().__init__(self.message)

    @property
    def error(self) -> str:
        return self.message

