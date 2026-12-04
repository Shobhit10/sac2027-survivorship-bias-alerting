"""Run the unmodified Alerta 9.1.0 API server (pip alerta-server) under waitress on 127.0.0.1:19122."""
import os
import sys
from pathlib import Path

os.environ["ALERTA_SVR_CONF_FILE"] = str(Path(__file__).resolve().parent / "alerta_settings.py")

from waitress import serve  # noqa: E402

from alerta.app import create_app  # noqa: E402

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 19122
    serve(create_app(), host="127.0.0.1", port=port, threads=8, ident="alerta-9.1.0")
