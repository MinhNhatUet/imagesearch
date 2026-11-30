"""Ask the API inside the container to reload its data (run as: docker compose exec -T api python - < reload_api.py)."""
import os
import urllib.request

req = urllib.request.Request("http://127.0.0.1:8100/admin/reload", method="POST",
                             headers={"X-Imgsearch-Token": os.environ["IMGSEARCH_SERVICE_TOKEN"]})
print("reload:", urllib.request.urlopen(req, timeout=180).status)
