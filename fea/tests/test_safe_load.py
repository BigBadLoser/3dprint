"""The parts cache in a project folder is read without letting it run code."""
import io
import os
import pickle

import numpy as np
import pytest

from tfea.cad import _unpickle


class Evil:
    def __reduce__(self):
        return (os.system, ("echo pwned",))


def test_parts_index_round_trips():
    meta = [{"id": 0, "name": "duct", "path": ["a"], "n_solids": 1, "volume": 12.5, "com": np.zeros(3),
             "inertia": np.eye(3), "bbox": np.zeros((2, 3)), "verts": np.ones((4, 3), np.float32),
             "tris": np.zeros((2, 3), np.int32)}]
    back = _unpickle(io.BytesIO(pickle.dumps(meta)))
    assert back[0]["name"] == "duct" and back[0]["verts"].dtype == np.float32


@pytest.mark.parametrize("payload", [[Evil()], [{"id": 0, "x": Evil()}]])
def test_code_in_the_cache_is_refused(payload):
    with pytest.raises(pickle.UnpicklingError):
        _unpickle(io.BytesIO(pickle.dumps(payload)))


def test_unexpected_fields_are_refused():
    with pytest.raises(ValueError):
        _unpickle(io.BytesIO(pickle.dumps([{"id": 0, "shape": 1}])))
