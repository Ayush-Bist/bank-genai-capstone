import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SERVICE_NAME", "ai-assistant-service-tests")
os.environ.setdefault("AUDIT_DB_PATH", str(Path(__file__).resolve().parent / ".tmp" / "audit.db"))
