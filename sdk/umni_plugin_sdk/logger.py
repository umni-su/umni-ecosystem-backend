from enum import StrEnum


class LoggerType(StrEnum):
    """Совместимость со старым API: тип логгера игнорируется воркером."""

    ALL = "all"
    PLUGINS = "plugins"


_client = None


def set_client(client) -> None:
    global _client
    _client = client


class Logger:
    @staticmethod
    def _log(level: str, msg, *_args, **_kwargs) -> None:
        text = str(msg)
        if _client is not None:
            try:
                _client.log(level, text)
                return
            except Exception:
                pass
        print(f"[{level.upper()}] {text}")

    @staticmethod
    def info(msg, *args, **kwargs):
        Logger._log("info", msg)

    @staticmethod
    def warn(msg, *args, **kwargs):
        Logger._log("warning", msg)

    @staticmethod
    def err(msg, *args, **kwargs):
        Logger._log("error", msg)

    @staticmethod
    def debug(msg, *args, **kwargs):
        Logger._log("debug", msg)
