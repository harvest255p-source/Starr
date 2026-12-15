import os,sys,sqlite3,subprocess
from pathlib import Path
from datetime import datetime,timezone
url=os.getenv("DATABASE_URL","")
if not url: raise SystemExit("DATABASE_URL is required; load .env first")
out=Path(os.getenv("BACKUP_DIR","backups")); out.mkdir(parents=True,exist_ok=True)
stamp=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
if url.startswith("sqlite+") or url.startswith("sqlite:"):
    path=url.split("///",1)[-1]
    if not Path(path).exists(): raise SystemExit(f"Database file does not exist: {path}")
    dest=out/f"bekbuilder-{stamp}.sqlite3"
    src=sqlite3.connect(path); dst=sqlite3.connect(dest)
    try: src.backup(dst)
    finally: dst.close(); src.close()
    print(dest)
elif url.startswith("postgresql"):
    dest=out/f"bekbuilder-{stamp}.dump"
    subprocess.run(["pg_dump","--format=custom","--file",str(dest),url],check=True)
    print(dest)
else: raise SystemExit("Only SQLite and PostgreSQL URLs are supported")
