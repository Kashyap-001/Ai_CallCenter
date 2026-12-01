# -*- coding: utf-8 -*-
"""Structured logging helpers for Kashyap AI Call Center."""
import functools
import inspect
import logging
import types

_SKIP_METHODS = frozenset({
    "_register_hook",
    "_unregister_hook",
    "create",
    "write",
    "unlink",
    "read",
    "search",
    "search_read",
    "browse",
    "default_get",
    "name_get",
    "name_search",
    "mapped",
    "filtered",
    "sudo",
    "with_context",
    "exists",
    "env",
})

_LOGGED_FLAG = "_kashyap_method_logged"


def _format_args(args, kwargs):
    parts = []
    if args:
        first = args[0]
        if hasattr(first, "_name") and hasattr(first, "ids"):
            parts.append(f"recordset={first._name} ids={first.ids}")
        elif len(args) > 1:
            parts.append(f"args={args[1:3]!r}")
    if kwargs:
        safe_kwargs = {
            key: value
            for key, value in kwargs.items()
            if key not in ("password", "api_key", "token", "secret")
        }
        if safe_kwargs:
            parts.append(f"kwargs={safe_kwargs!r}")
    return " | ".join(parts)


def log_method(func):
    """Decorator: log method entry, success, and errors."""
    if getattr(func, _LOGGED_FLAG, False):
        return func

    logger = logging.getLogger(func.__module__)
    qualname = func.__qualname__

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        arg_summary = _format_args(args, kwargs)
        logger.info(
            "kashyap_ai_callcenter | %s | start%s",
            qualname,
            f" | {arg_summary}" if arg_summary else "",
        )
        try:
            result = func(*args, **kwargs)
            logger.info("kashyap_ai_callcenter | %s | done", qualname)
            return result
        except Exception:
            logger.exception("kashyap_ai_callcenter | %s | error", qualname)
            raise

    wrapper._kashyap_method_logged = True
    return wrapper


def apply_method_logging(model_cls, *, exclude=None):
    """Wrap methods declared on model_cls (import-time, registry-safe)."""
    skip = _SKIP_METHODS | set(exclude or ())
    logger = logging.getLogger(model_cls.__module__)
    model_label = getattr(model_cls, "_name", model_cls.__name__)

    for name, attr in list(model_cls.__dict__.items()):
        if name.startswith("__") or name.startswith("_compute_"):
            continue
        if name in skip:
            continue

        if isinstance(attr, staticmethod):
            wrapped = staticmethod(log_method(attr.__func__))
            setattr(model_cls, name, wrapped)
            continue

        if isinstance(attr, classmethod):
            wrapped = classmethod(log_method(attr.__func__))
            setattr(model_cls, name, wrapped)
            continue

        if inspect.isfunction(attr):
            setattr(model_cls, name, log_method(attr))
            continue

        if isinstance(attr, types.FunctionType):
            setattr(model_cls, name, log_method(attr))


def log_controller_method(func):
    """Decorator for HTTP controller methods."""
    return log_method(func)
