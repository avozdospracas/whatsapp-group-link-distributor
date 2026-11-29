import fcntl
from pathlib import Path
from contextlib import contextmanager

BASE = Path(__file__).resolve().parent

@contextmanager
def controle_envios():
    arquivo = BASE / "data/envios.lock"
    with arquivo.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
