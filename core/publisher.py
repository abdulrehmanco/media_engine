import sys
from pathlib import Path
from typing import Optional

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload


class SocialPublisher:
    """Uploads finished vertical renders to YouTube as Shorts via OAuth."""

    SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
    API_NAME = "youtube"
    API_VERSION = "v3"

    TITLE_MAX_LEN = 100
    SHORTS_TAG = "#shorts"
    DEFAULT_CATEGORY_ID = "22"

    def __init__(
        self,
        client_secrets_path: str = "client_secrets.json",
        token_path: str = "token.json",
    ) -> None:
        self.client_secrets_path = Path(client_secrets_path)
        self.token_path = Path(token_path)

    def _get_credentials(self) -> Credentials:
        creds: Optional[Credentials] = None

        if self.token_path.exists():
            try:
                creds = Credentials.from_authorized_user_file(
                    str(self.token_path), self.SCOPES
                )
            except (ValueError, OSError) as e:
                print(
                    f"[publisher] Cached token at {self.token_path} unreadable "
                    f"({e}); will re-authenticate."
                )
                creds = None

        if creds and creds.valid:
            return creds

        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                self.token_path.write_text(creds.to_json(), encoding="utf-8")
                print("[publisher] Refreshed cached token silently.")
                return creds
            except Exception as e:
                print(f"[publisher] Token refresh failed ({e}); re-authenticating.")

        if not self.client_secrets_path.exists():
            raise RuntimeError(
                f"client_secrets.json not found at {self.client_secrets_path}. "
                "Download an OAuth Desktop client JSON from the Google Cloud "
                "Console and place it in the project root."
            )

        flow = InstalledAppFlow.from_client_secrets_file(
            str(self.client_secrets_path), self.SCOPES
        )
        print("[publisher] Launching browser for one-time OAuth consent...")
        creds = flow.run_local_server(port=0)
        self.token_path.write_text(creds.to_json(), encoding="utf-8")
        print(f"[publisher] Credentials cached -> {self.token_path}")
        return creds

    def _compose_description(self, description: str, add_shorts_tag: bool = True) -> str:
        body = (description or "").strip()
        if not add_shorts_tag:
            return body
        if self.SHORTS_TAG.lower() in body.lower():
            return body
        return f"{body}\n\n{self.SHORTS_TAG}".strip()

    @staticmethod
    def _clean_tags(tags: Optional[list]) -> list:
        """Normalize hashtags/keywords into YouTube tags (<=500 chars total, deduped)."""
        if not tags:
            return []
        seen = set()
        cleaned = []
        total = 0
        for t in tags:
            tag = str(t).lstrip("#").replace('"', "").strip()
            key = tag.lower()
            if not tag or key in seen:
                continue
            # YouTube counts a quoted length; keep well under the 500-char cap.
            if total + len(tag) + 1 > 480:
                break
            seen.add(key)
            cleaned.append(tag)
            total += len(tag) + 1
        return cleaned

    def upload_to_youtube_shorts(
        self,
        video_path: str,
        title: str,
        description: str,
        privacy_status: str = "public",
        tags: Optional[list] = None,
        add_shorts_tag: bool = True,
    ) -> dict:
        if privacy_status not in ("public", "unlisted", "private"):
            raise ValueError(
                f"privacy_status must be one of public/unlisted/private, "
                f"got '{privacy_status}'."
            )

        video_file = Path(video_path)
        if not video_file.is_file():
            raise FileNotFoundError(f"Video file not found at {video_file}")

        creds = self._get_credentials()
        youtube = build(
            self.API_NAME, self.API_VERSION, credentials=creds, cache_discovery=False
        )

        safe_title = (title or "Untitled")[: self.TITLE_MAX_LEN]
        safe_description = self._compose_description(description, add_shorts_tag)
        safe_tags = self._clean_tags(tags)

        snippet = {
            "title": safe_title,
            "description": safe_description,
            "categoryId": self.DEFAULT_CATEGORY_ID,
        }
        if safe_tags:
            snippet["tags"] = safe_tags

        body = {
            "snippet": snippet,
            "status": {
                "privacyStatus": privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }

        media = MediaFileUpload(
            str(video_file),
            chunksize=-1,
            resumable=True,
            mimetype="video/mp4",
        )

        print(
            f"[publisher] Uploading '{safe_title}' "
            f"({video_file.stat().st_size / 1024 / 1024:.2f} MB) as '{privacy_status}'..."
        )

        request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response = None
        try:
            while response is None:
                status, response = request.next_chunk()
                if status:
                    pct = int(status.progress() * 100)
                    print(f"[publisher] Upload progress: {pct}%")
        except HttpError as e:
            raise RuntimeError(f"YouTube upload failed: {e}") from e

        video_id = response.get("id")
        if video_id:
            print(f"[publisher] Upload complete. Video ID: {video_id}")
            print(f"[publisher] URL: https://www.youtube.com/shorts/{video_id}")

        return response


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(
            "Usage: python core/publisher.py <video_path> <title> <description> "
            "[privacy_status]"
        )

    video_path = sys.argv[1]
    title = sys.argv[2]
    description = sys.argv[3]
    privacy_status = sys.argv[4] if len(sys.argv) > 4 else "unlisted"

    publisher = SocialPublisher()
    try:
        result = publisher.upload_to_youtube_shorts(
            video_path=video_path,
            title=title,
            description=description,
            privacy_status=privacy_status,
        )
    except Exception as e:
        sys.exit(f"[ERROR] {e}")

    print("=" * 64)
    print(f"Video ID  : {result.get('id')}")
    print(f"Privacy   : {privacy_status}")
    print("=" * 64)
