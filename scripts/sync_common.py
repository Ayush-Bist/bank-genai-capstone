"""Copy services/_shared/common.py into every service (app/common.py).

Each microservice keeps its own vendored copy so it can be built and deployed independently
(no shared runtime library). Run this after editing services/_shared/common.py:

    python scripts/sync_common.py
"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "services" / "_shared" / "common.py"

for service in sorted((ROOT / "services").iterdir()):
    target = service / "app"
    if service.name.startswith("_") or not target.is_dir():
        continue
    shutil.copyfile(SRC, target / "common.py")
    print(f"synced -> {service.name}/app/common.py")
