"""Publish completed directory outputs; never reuse nonempty destinations."""
from contextlib import contextmanager
from pathlib import Path
import shutil
import tempfile
import os
from .validation import fail


def atomic_write_text(path, text):
    """Replace one complete file using a same-directory temporary file.

    A caught error before os.replace preserves the old bytes. This contract
    assumes one writer and does not assert power-loss durability.
    """
    target=Path(path)
    if target.is_symlink():fail('out','symlink destination is prohibited')
    target.parent.mkdir(parents=True,exist_ok=True)
    fd,name=tempfile.mkstemp(prefix='.'+target.name+'-',dir=target.parent)
    temporary=Path(name)
    try:
        with os.fdopen(fd,'w',encoding='utf-8',newline='') as stream:
            stream.write(text)
            stream.flush()
        if target.is_symlink():fail('out','symlink destination is prohibited')
        os.replace(temporary,target)
    finally:
        if temporary.exists():temporary.unlink()


def require_empty_destination(out):
    root=Path(out)
    if root.is_symlink() or (root.exists() and (not root.is_dir() or any(root.iterdir()))):
        fail('out','must be a new or empty real directory; previous outputs are not overwritten')
    return root


@contextmanager
def atomic_directory(out):
    """A same-parent rename publishes a complete set after successful work.

    This is a local single-writer output contract, not power-loss durability or
    a concurrent job scheduler. A killed process can leave a hidden staging
    directory; it never labels that directory as a completed target.
    """
    root=require_empty_destination(out)
    root.parent.mkdir(parents=True,exist_ok=True)
    staging=Path(tempfile.mkdtemp(prefix='.'+root.name+'-',dir=root.parent))
    try:
        yield staging
        require_empty_destination(root)
        if root.exists():root.rmdir()
        staging.rename(root)
    finally:
        if staging.exists():shutil.rmtree(staging)
