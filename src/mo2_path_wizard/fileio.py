"""파일을 통째로 바꿔 쓰기. 도중에 실패하면 원래 파일이 그대로 남는다."""

from __future__ import annotations

import itertools
import os
import shutil
import tempfile
from datetime import datetime
from pathlib import Path


def _in_use(path: Path, error: PermissionError) -> PermissionError:
    return PermissionError(error.errno, "읽기 전용이거나 다른 프로그램이 열고 있는 파일입니다", str(path))


def write_file(path: Path, data: bytes) -> None:
    """같은 폴더의 임시 파일에 다 쓴 뒤 path와 바꾼다. 실패하면 OSError를 내고 path는 건드리지 않는다."""
    # 심볼릭 링크면 링크가 아니라 링크가 가리키는 파일을 바꾼다.
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    exists = target.exists()
    if exists:
        # POSIX의 replace는 읽기 전용 파일도 바꾸므로, 쓸 수 있는 파일인지 먼저 확인한다.
        try:
            target.open("r+b").close()
        except PermissionError as e:
            raise _in_use(path, e) from e

    fd, tmp_name = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if exists:
            shutil.copymode(target, tmp_name)
        try:
            os.replace(tmp_name, target)
        except PermissionError as e:  # Windows에서는 다른 프로그램이 열어 둔 파일을 바꿀 수 없다
            raise _in_use(path, e) from e
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_backup(path: Path, data: bytes) -> Path:
    """path 옆에 백업을 만들고 그 경로를 돌려준다. 이미 있거나 동시에 만드는 백업은 덮어쓰지 않는다."""
    stamp = f".bak.{datetime.now():%Y%m%d-%H%M%S}"
    for suffix in itertools.chain((".bak", stamp), (f"{stamp}-{n}" for n in itertools.count(2))):
        backup = path.with_name(path.name + suffix)
        try:
            backup.open("xb").close()  # 이름부터 차지한다
        except FileExistsError:
            continue
        break
    try:
        write_file(backup, data)
    except BaseException:
        try:
            backup.unlink()  # 방금 만든 빈 파일이다
        except OSError:
            pass
        raise
    return backup
