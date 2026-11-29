"""Check the classifier's key without sending any financial data (L30b follow-up).

    python3 deploy/check_classifier_key.py [--dir DATA_DIR]

Sends ONE tiny request ("Reply with the word ok.", 8 tokens, no merchant names, amounts or accounts) to whichever
provider the key files select (Anthropic, or OpenCode when an opencode.key exists), through the same fixed URL, headers
and locked-down opener the classifier uses, and prints what came back: the HTTP status and, on an error, the
provider's own error type and message (for example "credit balance is too low"). The key is never printed.
Exit status 0 only when the provider accepted the request.
"""
import argparse
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tx_classifier as C

DEFAULT_DIR = Path.home() / ".local/share/planner-accounts"


def check(data_dir, out=print):
    key, source, problem = C.load_key(data_dir)
    if key is None:
        out(f"No usable key: {problem}")
        return 1
    provider = C.provider_for(data_dir)
    target = C.PROVIDERS[provider]
    model = C.model_name()
    out(f"Provider: {target['label']} ({source}) · model: {model}")
    body = json.dumps({"model": model, "max_tokens": 8,
                       "messages": [{"role": "user", "content": "Reply with the word ok."}]}).encode()
    request = urllib.request.Request(target["url"], data=body, headers=C.request_headers(provider, key), method="POST")
    if request.full_url != target["url"] or not request.full_url.startswith("https://" + target["host"] + "/"):
        out("Refused: the destination is not the fixed provider URL.")
        return 1
    try:
        with C.opener().open(request, timeout=20) as response:
            out(f"HTTP {response.status}: accepted. The key, the auth header and the account's credit work.")
            return 0
    except urllib.error.HTTPError as exc:
        try:
            detail = json.loads(exc.read(4096).decode("utf8", "replace") or "{}").get("error", {})
            kind, message = str(detail.get("type", "")), str(detail.get("message", ""))
        except Exception:
            kind, message = "", ""
        message = message.replace(key, "<key>")[:200]
        out(f"HTTP {exc.code}" + (f" | {kind}" if kind else "") + (f" | {message}" if message else ""))
        return 1
    except Exception as exc:
        out(f"Request failed ({type(exc).__name__}); is the network reachable?")
        return 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    return check(parser.parse_args(argv).dir)


if __name__ == "__main__":
    sys.exit(main())
