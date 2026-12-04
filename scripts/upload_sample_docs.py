"""Upload bank policy documents to Azure Blob Storage THROUGH document-service (ADMIN), then run ingestion.

    # upload the 5 base documents in sample-docs/ and ingest
    docker compose --profile tools run --rm tools python scripts/upload_sample_docs.py

    # demo step 13: upload ONE new document and re-ingest (only the new blob is embedded)
    docker compose --profile tools run --rm tools python scripts/upload_sample_docs.py --file sample-docs/demo-upload/golden-years-fd-scheme.pdf
"""
import argparse
import json
import mimetypes
from pathlib import Path

from bankclient import admin

BASE_DIR = Path(__file__).resolve().parents[1] / "sample-docs"
MIME = {".pdf": "application/pdf", ".txt": "text/plain",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="upload a single file instead of every file in sample-docs/")
    ap.add_argument("--no-ingest", action="store_true")
    ap.add_argument("--force", action="store_true", help="re-embed every blob even if unchanged")
    args = ap.parse_args()

    api = admin()
    files = [Path(args.file)] if args.file else sorted(p for p in BASE_DIR.iterdir() if p.suffix.lower() in MIME)
    for f in files:
        ctype = MIME.get(f.suffix.lower()) or mimetypes.guess_type(f.name)[0]
        with f.open("rb") as fh:
            r = api.post("/documents", files={"file": (f.name, fh, ctype)}, expected=201).json()
        print(f"uploaded  {r['blob_path']:<55} {r['size_bytes']:>8} bytes  replaced={r['replaced_existing']}")

    docs = api.get("/documents", expected=200).json()
    print(f"\nBlob container '{docs['container']}' now holds {docs['count']} documents")

    if not args.no_ingest:
        print("\nRunning ingestion (POST /ai/ingest) ...")
        stats = api.post("/ai/ingest", json={"force": args.force}, expected=200).json()
        print(json.dumps({k: v for k, v in stats.items() if k != "documents"}, indent=2))
        for d in stats["documents"]:
            print(f"  {d['status']:<9} {d['document']:<45} chunks={d.get('chunks')}")
        vs = api.get("/ai/vector-stats", expected=200).json()
        print(f"\nVector DB collection '{vs['collection']}': {vs['points']} chunks")


if __name__ == "__main__":
    main()
