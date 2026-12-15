import os,sys,sqlite3,subprocess
from pathlib import Path
url=os.getenv("DATABASE_URL",""); source=Path(sys.argv[1]) if len(sys.argv)>1 else None
if not url or not source or not source.exists(): raise SystemExit("Usage: DATABASE_URL=... CONFIRM_RESTORE=YES python scripts/db_restore.py <backup-file>")
if os.getenv("CONFIRM_RESTORE")!="YES": raise SystemExit("Destructive restore blocked. Set CONFIRM_RESTORE=YES after making a fresh backup.")
if url.startswith("sqlite+") or url.startswith("sqlite:"):
    target=Path(url.split("///",1)[-1]); target.parent.mkdir(parents=True,exist_ok=True)
    src=sqlite3.connect(str(source)); dst=sqlite3.connect(str(target))
    try: src.backup(dst)
    finally: dst.close(); src.close()
    print(f"Restored SQLite backup into {target}")
elif url.startswith("postgresql"):
    subprocess.run(["pg_restore","--clean","--if-exists","--dbname",url,str(source)],check=True)
    print("PostgreSQL restore completed")
else: raise SystemExit("Only SQLite and PostgreSQL URLs are supported")
