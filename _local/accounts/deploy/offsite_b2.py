#!/usr/bin/env python3
"""Copy new encrypted backup archives to Backblaze B2 (offsite copy). Stdlib only. Runbook section 4b.

Uploads every accounts-*.sqlite3.gpg in ACCOUNTS_BACKUP_DIR not yet recorded in the state file.
Each file is uploaded with a 30-day COMPLIANCE lock. Never lists, reads or deletes anything in the bucket (the key is upload-only, bucket accounts-pi).
Key: ~/.config/planner-accounts/b2.env (B2_KEY_ID, B2_APP_KEY; 0600; never printed).
State: ~/.local/state/planner-accounts/offsite-b2.tsv (name, sha1, fileId, uploaded UTC).
Exit 1 on any failure (the unit then shows as failed and pi_health alerts); pi_health also alerts when the
newest upload in the state file is older than 36 h.
Usage: offsite_b2.py [--check]   (--check = authorize + get an upload URL, upload nothing)
"""
import base64, hashlib, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

HOME = os.path.expanduser("~")
KEY_FILE = os.path.join(HOME, ".config/planner-accounts/b2.env")
BACKUP_ENV = os.path.join(HOME, ".config/planner-accounts/backup.env")
STATE = os.path.join(HOME, ".local/state/planner-accounts/offsite-b2.tsv")
LOCK_DAYS = 30
NAME_RE = re.compile(r"^accounts-\d{8}T\d{6}Z-[0-9a-f]{8}\.sqlite3\.gpg$")


def read_env(path):
    out = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def call(url, headers, body=None, timeout=60):
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("code", "")
        except Exception:
            msg = ""
        raise RuntimeError(f"B2 HTTP {e.code} {msg}".strip()) from None


def authorize(key):
    if os.stat(KEY_FILE).st_mode & 0o077:
        raise RuntimeError("b2.env must be 0600")
    tok = base64.b64encode(f"{key['B2_KEY_ID']}:{key['B2_APP_KEY']}".encode()).decode()
    r = call("https://api.backblazeb2.com/b2api/v3/b2_authorize_account", {"Authorization": "Basic " + tok})
    s = r["apiInfo"]["storageApi"]
    if not s.get("bucketId"):
        raise RuntimeError("key is not limited to one bucket; refusing (use the upload-only key)")
    if "deleteBuckets" in s.get("capabilities", []) or "writeKeys" in s.get("capabilities", []):
        raise RuntimeError("key has admin rights; refusing (use the upload-only key)")
    return s["apiUrl"], r["authorizationToken"], s["bucketId"], s.get("bucketName")


def upload_url(api, token, bucket_id):
    r = call(f"{api}/b2api/v3/b2_get_upload_url", {"Authorization": token, "Content-Type": "application/json"},
             json.dumps({"bucketId": bucket_id}).encode())
    return r["uploadUrl"], r["authorizationToken"]


def main():
    check = "--check" in sys.argv[1:]
    key = read_env(KEY_FILE)
    src = read_env(BACKUP_ENV)["ACCOUNTS_BACKUP_DIR"]
    api, token, bucket_id, bucket = authorize(key)
    up = upload_url(api, token, bucket_id)
    if check:
        print(f"Offsite check OK: upload-only key for bucket {bucket}.")
        return 0
    done = set()
    if os.path.exists(STATE):
        with open(STATE) as f:
            done = {line.split("\t", 1)[0] for line in f if line.strip()}
    todo = sorted(n for n in os.listdir(src) if NAME_RE.match(n) and n not in done)
    sent = 0
    for name in todo:
        with open(os.path.join(src, name), "rb") as stream:
            data = stream.read()
        if len(data) < 1024:
            raise RuntimeError(f"{name} is suspiciously small ({len(data)} B); not uploading")
        sha1 = hashlib.sha1(data).hexdigest()
        for attempt in range(3):
            try:
                url, utok = up
                r = call(url, {"Authorization": utok, "X-Bz-File-Name": urllib.parse.quote(name),
                               "Content-Type": "application/octet-stream", "X-Bz-Content-Sha1": sha1,
                               "Content-Length": str(len(data)),
                               # Compliance lock: nobody (not even this key, which has bypassGovernance) can
                               # delete or shorten it before the date. The web UI can't choose the mode.
                               "X-Bz-File-Retention-Mode": "compliance",
                               "X-Bz-File-Retention-Retain-Until-Timestamp": str(int((time.time() + LOCK_DAYS * 86400) * 1000))},
                         data, timeout=120)
                break
            except (RuntimeError, OSError) as e:
                if attempt == 2:
                    raise RuntimeError(f"upload of {name} failed: {e}")
                time.sleep(5 * (attempt + 1))
                up = upload_url(api, token, bucket_id)
        if r.get("contentSha1") != sha1 or int(r.get("contentLength", -1)) != len(data):
            raise RuntimeError(f"B2 reported a different checksum or size for {name}")
        with open(STATE, "a") as f:
            f.write(f"{name}\t{sha1}\t{r.get('fileId', '')}\t{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}\n")
        sent += 1
    print(f"Offsite copy OK: {sent} new archive(s) uploaded to {bucket}, {len(done) + sent} total.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(f"Offsite copy FAILED: {e}", file=sys.stderr)
        sys.exit(1)
