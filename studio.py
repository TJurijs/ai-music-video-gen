"""Start the CLI or stdio server with this checkout's backend environment."""
import os
from pathlib import Path
import subprocess
import sys


def run():
    backend = Path(__file__).resolve().parent / "backend"
    venv = backend / ".venv"
    if Path(sys.prefix).resolve() != venv.resolve():
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not python.is_file():
            raise SystemExit("Studio environment missing. Run start.bat or ./start.sh first.")
        return subprocess.call([str(python), str(Path(__file__).resolve()), *sys.argv[1:]])
    sys.path.insert(0, str(backend))
    from studio.cli import main
    return main()


if __name__ == "__main__":
    raise SystemExit(run())
