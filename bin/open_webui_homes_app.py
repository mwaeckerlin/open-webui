"""The application uvicorn serves when OPEN_WEBUI_HOMES is set (start.py).

Upstream's storage is replaced by the homes of open_webui_homes before
open_webui.main imports the routers, which take the storage when they load;
then every module with a function the homes wrap is loaded, and the guard
joins the middleware of upstream's application.
"""
import importlib
import os
import sys

import open_webui_homes
from open_webui.config import UPLOAD_DIR

upstream = open_webui_homes.install(os.environ, str(UPLOAD_DIR))

from open_webui.main import app  # noqa: E402

for module in sorted({module for module, _, _ in open_webui_homes.DEMOTED} | set(open_webui_homes.GUARDED_MODULES)):
    importlib.import_module(module)
open_webui_homes.guard(app, upstream, dict(sys.modules))
