"""
copy module
"""

import copy
from typing import Any, Optional


class DeepCopyError(Exception):
    """
    Custom exception raised when an object cannot be deep-copied.
    """

    pass


def is_boto3_client(obj):
    """
    Function for understanding if the script is using boto3 or not
    """
    import sys

    boto3_module = sys.modules.get("boto3")

    if boto3_module:
        try:
            from botocore.client import BaseClient

            return isinstance(obj, BaseClient)
        except (AttributeError, ImportError):
            return False
    return False


def safe_deepcopy(obj: Any, memo: Optional[dict] = None) -> Any:
    """
    Safely create a deep copy of an object, handling special cases.

    Mutable containers and object graphs are copied recursively while
    preserving shared/circular references via ``memo`` (keyed by ``id``),
    the same way :func:`copy.deepcopy` does.

    Args:
        obj: Object to copy
        memo: Internal id->copy map used to preserve identity across
            shared or circular references. Callers normally omit this.

    Returns:
        Deep copy of the object

    Raises:
        DeepCopyError: If object cannot be deep copied
    """
    if memo is None:
        memo = {}

    obj_id = id(obj)
    if obj_id in memo:
        return memo[obj_id]

    try:
        # Handle immutable simple types first (no aliasing concerns)
        if obj is None or isinstance(obj, (str, int, float, bool, bytes, complex)):
            return obj

        if is_boto3_client(obj):
            return obj

        if isinstance(obj, list):
            new_obj = []
            memo[obj_id] = new_obj
            new_obj.extend(safe_deepcopy(v, memo) for v in obj)
            return new_obj

        if isinstance(obj, dict):
            new_obj = {}
            memo[obj_id] = new_obj
            for k, v in obj.items():
                new_obj[safe_deepcopy(k, memo)] = safe_deepcopy(v, memo)
            return new_obj

        if isinstance(obj, tuple):
            new_obj = tuple(safe_deepcopy(v, memo) for v in obj)
            memo[obj_id] = new_obj
            return new_obj

        if isinstance(obj, frozenset):
            new_obj = frozenset(safe_deepcopy(v, memo) for v in obj)
            memo[obj_id] = new_obj
            return new_obj

        if isinstance(obj, set):
            new_obj = set()
            memo[obj_id] = new_obj
            for v in obj:
                new_obj.add(safe_deepcopy(v, memo))
            return new_obj

        has_custom_deepcopy = getattr(type(obj), "__deepcopy__", None) is not None
        if has_custom_deepcopy:
            try:
                new_obj = obj.__deepcopy__(memo)
                memo[obj_id] = new_obj
                return new_obj
            except Exception:
                # Fall back to a shallow copy (honors a custom __copy__,
                # e.g. objects that intentionally can't be deep copied).
                try:
                    new_obj = copy.copy(obj)
                    memo[obj_id] = new_obj
                    return new_obj
                except Exception as e:
                    raise DeepCopyError(
                        f"Cannot deep copy object of type {type(obj)}"
                    ) from e

        # No custom __deepcopy__: do a genuine recursive copy of the
        # object's own state so nested mutable attributes aren't shared
        # with the original (unlike a plain shallow copy.copy()).
        if hasattr(obj, "__dict__"):
            new_obj = object.__new__(type(obj))
            memo[obj_id] = new_obj
            for k, v in obj.__dict__.items():
                object.__setattr__(new_obj, k, safe_deepcopy(v, memo))
            return new_obj

        slots = getattr(type(obj), "__slots__", None)
        if slots:
            new_obj = object.__new__(type(obj))
            memo[obj_id] = new_obj
            for slot in slots:
                if hasattr(obj, slot):
                    object.__setattr__(
                        new_obj, slot, safe_deepcopy(getattr(obj, slot), memo)
                    )
            return new_obj

        new_obj = copy.copy(obj)
        memo[obj_id] = new_obj
        return new_obj

    except DeepCopyError:
        raise
    except Exception as e:
        raise DeepCopyError(f"Cannot deep copy object of type {type(obj)}") from e
