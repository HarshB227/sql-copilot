import hashlib
from pathlib import Path

from app.config import ROOT

# The test set is frozen. Changing eval/test.yaml requires a deliberate update of
# this hash and a note in the commit message saying why the test set changed.
# Line endings are normalised so the hash is the same on every checkout.
FROZEN_SHA256 = "644b96abd521e98be06883018cde1ca365b35f16b93dcd6f6196898f0222eb1b"


def test_test_set_is_frozen():
    raw = (Path(ROOT) / "eval" / "test.yaml").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == FROZEN_SHA256
