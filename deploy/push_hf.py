"""Deploy the search API to a free Hugging Face Docker Space, with Qdrant Cloud + Neon PostgreSQL behind it.
   pip install huggingface_hub && python deploy/push_hf.py [--code-only]
Needs the HF login (huggingface-cli login) and, in the environment or .env: IMGSEARCH_QDRANT_URL,
IMGSEARCH_QDRANT_API_KEY (Qdrant Cloud), IMGSEARCH_PG_DSN (Neon, with sslmode=require), IMGSEARCH_SUPABASE_URL and
IMGSEARCH_SUPABASE_ANON_KEY (Supabase Auth); optional IMGSEARCH_ADMIN_EMAILS, IMGSEARCH_ALLOWED_ORIGINS (the Vercel
site, https://<name>.vercel.app), IMGSEARCH_SERVICE_TOKEN.
Data files go to a private dataset; Qdrant collections and PostgreSQL come from the export in _migrate/.
"""
import os, subprocess, sys, tempfile
from pathlib import Path

from huggingface_hub import HfApi, get_token

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "db"
# what search reads at run time (same list as deploy/push_data.sh)
DATA = ["models/e5-small", "models/siglip2-base", "graph", "attributes", "current", "state", "external/wiki",
        "external/passages", "external/wikidata", "external/admin_units", "external/catholic", "external/catalogs",
        "external/openpagerank.json"]
MIGRATE = ROOT / "_migrate"  # tools/migrate_export.sh output: qdrant_<collection>.snapshot, postgres.dump


def val(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name]
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines() if (ROOT / ".env").exists() else []:
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip().strip("\"'")
    return ""


def push_qdrant(url: str, key: str) -> None:
    for f in sorted(MIGRATE.glob("qdrant_*.snapshot")):
        c = f.stem.removeprefix("qdrant_")
        r = subprocess.run(["curl", "-sS", "--fail-with-body", "-X", "POST", "-H", f"api-key: {key}",
                            f"{url.rstrip('/')}/collections/{c}/snapshots/upload?priority=snapshot&wait=true",
                            "-F", f"snapshot=@{f}"], capture_output=True, text=True)
        print(f"  qdrant {c} ({f.stat().st_size >> 20} MB):", r.stdout.strip()[:200] or r.stderr.strip()[:200])
        if r.returncode:
            sys.exit(1)


def push_postgres(dsn: str) -> None:
    """dsn: the direct (unpooled) string; pg_restore needs session state PgBouncer does not keep."""
    # pg_restore from the postgres image, talking to Neon; the DSN goes in by environment, not on a command line
    with (MIGRATE / "postgres.dump").open("rb") as dump:
        subprocess.run(["docker", "run", "--rm", "-i", "-e", "DSN", "postgres:16.4-alpine", "sh", "-c",
                        'pg_restore --no-owner --no-privileges --clean --if-exists -d "$DSN"'],
                       stdin=dump, env={**os.environ, "DSN": dsn}, check=False)
    print("  postgres restored (errors above about missing objects on a first run are expected)")


def main() -> None:
    api = HfApi()
    user = api.whoami()["name"]
    space, dataset = f"{user}/imgsearch", f"{user}/imgsearch-data"
    secrets = {k: val(k) for k in ("IMGSEARCH_QDRANT_URL", "IMGSEARCH_QDRANT_API_KEY", "IMGSEARCH_PG_DSN",
                                   "IMGSEARCH_SERVICE_TOKEN", "IMGSEARCH_SUPABASE_URL", "IMGSEARCH_SUPABASE_ANON_KEY",
                                   "IMGSEARCH_ADMIN_EMAILS", "IMGSEARCH_ALLOWED_ORIGINS")}
    secrets["IMGSEARCH_PG_DSN"] = secrets["IMGSEARCH_PG_DSN"] or val("DATABASE_URL")  # Neon's pooled string (neon env pull)
    secrets["IMGSEARCH_SUPABASE_URL"] = secrets["IMGSEARCH_SUPABASE_URL"] or val("SUPABASE_URL")
    secrets["IMGSEARCH_SUPABASE_ANON_KEY"] = secrets["IMGSEARCH_SUPABASE_ANON_KEY"] or val("SUPABASE_PUBLISHABLE_KEY")
    secrets["IMGSEARCH_COOKIE_SECURE"] = "1"  # the site is HTTPS only (hf.space, Vercel)
    missing = [k for k in ("IMGSEARCH_QDRANT_URL", "IMGSEARCH_QDRANT_API_KEY", "IMGSEARCH_PG_DSN",
                           "IMGSEARCH_SUPABASE_URL", "IMGSEARCH_SUPABASE_ANON_KEY") if not secrets[k]]
    if missing:
        sys.exit(f"set {', '.join(missing)} in .env first")

    if "--code-only" not in sys.argv:
        print("== data -> private dataset", dataset)
        api.create_repo(dataset, repo_type="dataset", private=True, exist_ok=True)
        for d in DATA:
            p = DB / d
            if p.is_dir():
                api.upload_folder(repo_id=dataset, repo_type="dataset", folder_path=p, path_in_repo=d)
            else:
                api.upload_file(repo_id=dataset, repo_type="dataset", path_or_fileobj=p, path_in_repo=d)
            print("  ", d)
        print("== qdrant -> Qdrant Cloud"); push_qdrant(secrets["IMGSEARCH_QDRANT_URL"], secrets["IMGSEARCH_QDRANT_API_KEY"])
        print("== postgres -> Neon"); push_postgres(val("DATABASE_URL_UNPOOLED") or secrets["IMGSEARCH_PG_DSN"])

    print("== code -> Space", space)
    api.create_repo(space, repo_type="space", space_sdk="docker", private=False, exist_ok=True)
    for k, v in {**secrets, "HF_TOKEN": get_token(), "IMGSEARCH_HF_DATA": dataset}.items():
        if v:
            api.add_space_secret(space, k, v)
    readme = "---\ntitle: imgsearch\nsdk: docker\napp_port: 8100\npinned: false\n---\n"
    with tempfile.TemporaryDirectory() as tmp:
        Path(tmp, "README.md").write_text(readme, encoding="utf-8")
        Path(tmp, "Dockerfile").write_bytes((ROOT / "deploy/hf_space.Dockerfile").read_bytes())
        api.upload_folder(repo_id=space, repo_type="space", folder_path=tmp)
    api.upload_folder(repo_id=space, repo_type="space", folder_path=ROOT / "be", path_in_repo="be",
                      allow_patterns=["requirements.txt", "src/**"], ignore_patterns=["**/__pycache__/**"])
    api.upload_folder(repo_id=space, repo_type="space", folder_path=ROOT / "fe/web", path_in_repo="fe/web")
    print(f"done: https://huggingface.co/spaces/{space} (site: https://{space.replace('/', '-')}.hf.space)")


if __name__ == "__main__":
    main()
