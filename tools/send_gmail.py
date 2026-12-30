"""Send a rendered issue through Gmail to NEWSLETTER_TO. Sends only with --send.

Usage: python tools/send_gmail.py <issue_dir> [--send]

Uses credentials.json and token.json in the project root, with permission to
send only. Writes sent.json, which blocks sending the same issue twice.
"""
import argparse
import base64
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from pathlib import Path

from common import ROOT, ToolError, load_brand, read_json, require_env, run_cli, write_json

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]


def build_message(issue_dir, recipient):
    if parseaddr(recipient)[1] != recipient or recipient.count("@") != 1:
        raise ToolError("NEWSLETTER_TO must be a single plain email address")
    email = read_json(issue_dir / "email.json")
    built = (issue_dir / "email.json").stat().st_mtime
    sources = [issue_dir / "content.json", issue_dir / "research.json"]
    sources += [issue_dir / "images" / f"{i['cid']}.png" for i in email["images"] if i["cid"] != "logo"]
    for path in sources:
        if not path.exists() or path.stat().st_mtime > built:
            raise ToolError(f"{path.name} changed after the preview was built. "
                            "Render again and review the new preview.")
    message = EmailMessage()
    message["To"] = recipient
    # Gmail replaces the address with the signed-in account if they differ.
    message["From"] = formataddr((load_brand()["name"], recipient))
    message["Subject"] = email["subject"]
    message.set_content((issue_dir / "newsletter.txt").read_text(encoding="utf-8"))
    message.add_alternative((issue_dir / "newsletter.html").read_text(encoding="utf-8"),
                            subtype="html")
    html_part = message.get_payload()[1]
    for image in email["images"]:
        html_part.add_related((issue_dir / image["file"]).read_bytes(), "image", "jpeg",
                              cid=f"<{image['cid']}>", filename=f"{image['cid']}.jpg",
                              disposition="inline")
    return message


def gmail_service():
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    token_file = ROOT / "token.json"
    creds = None
    if token_file.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
            if not creds.valid:
                creds.refresh(Request())
        except (RefreshError, ValueError):
            creds = None  # expired or revoked: sign in again
    if creds is None:
        client = ROOT / "credentials.json"
        if not client.exists():
            raise ToolError("credentials.json is missing. Create a Desktop app OAuth client in "
                            "Google Cloud and save it in the project root.")
        print("Opening your browser to approve Gmail sending...")
        creds = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES).run_local_server(
            port=0, timeout_seconds=300)
    token_file.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def send(issue_dir, do_send=False):
    issue_dir = Path(issue_dir)
    marker = issue_dir / "sent.json"
    if marker.exists():
        raise ToolError(f"This issue already has {marker.name} "
                        f"({read_json(marker).get('state')}). Not sending it again.")
    recipient = require_env("NEWSLETTER_TO")
    message = build_message(issue_dir, recipient)
    raw = message.as_bytes()
    print(f"To: {recipient}\nFrom name: {load_brand()['name']}\nSubject: {message['Subject']}\n"
          f"Size: {len(raw) / 1024:.0f} KB")
    if not do_send:
        print("DRY RUN, nothing sent. Add --send once the preview is approved.")
        return None
    from googleapiclient.errors import HttpError

    service = gmail_service()
    # Written first: if the connection drops mid-send, a rerun can't send a duplicate.
    write_json(marker, {"state": "unconfirmed"})
    body = {"raw": base64.urlsafe_b64encode(raw).decode()}
    try:
        result = service.users().messages().send(userId="me", body=body).execute()
    except HttpError as e:
        if e.resp.status < 500:
            marker.unlink()  # Gmail refused it, so nothing went out
            raise ToolError(f"Gmail refused the message: {e}") from e
        raise ToolError(f"Gmail error: {e}. Check your inbox; delete sent.json only if the "
                        "newsletter did not arrive.") from e
    except Exception as e:
        raise ToolError(f"Lost contact while sending: {e}. Check your inbox; delete sent.json "
                        "only if the newsletter did not arrive.") from e
    write_json(marker, {"state": "sent", "id": result["id"],
                        "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    print(f"Sent. Gmail message id: {result['id']}")
    return result["id"]


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("issue_dir")
    p.add_argument("--send", action="store_true", help="really send the email")
    a = p.parse_args()
    send(a.issue_dir, a.send)


if __name__ == "__main__":
    run_cli(main)
