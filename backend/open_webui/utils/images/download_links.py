"""Short-lived capabilities for a single generated image, never login tokens."""

import hashlib
import hmac
import time
from urllib.parse import urlencode

from open_webui.env import WEBUI_SECRET_KEY
from open_webui.models.config import Config

IMAGE_DOWNLOAD_TTL = 3600


def image_download_signature(file_id: str, owner_id: str, expires: int) -> str:
    message = f'image-download:v1\n{file_id}\n{owner_id}\n{expires}'
    return hmac.new(WEBUI_SECRET_KEY.encode(), message.encode(), hashlib.sha256).hexdigest()


def verify_image_download(file_id: str, owner_id: str, expires: int, signature: str) -> bool:
    now = int(time.time())
    return now < expires <= now + IMAGE_DOWNLOAD_TTL and hmac.compare_digest(
        image_download_signature(file_id, owner_id, expires), signature
    )


async def create_image_download_link(request, file_id: str, owner_id: str) -> dict:
    base = str(await Config.get('webui.url') or request.base_url).rstrip('/')
    expires = int(time.time()) + IMAGE_DOWNLOAD_TTL
    path = str(request.app.url_path_for('download_image_with_signature', id=file_id))
    query = urlencode({'expires': expires, 'signature': image_download_signature(file_id, owner_id, expires)})
    return {'download_url': f'{base}{path}?{query}', 'download_url_expires_at': expires}
