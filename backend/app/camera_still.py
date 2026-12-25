import httpx

from app.config import get_settings


def extract_jpeg(body: bytes) -> bytes | None:
    start = body.find(b"\xff\xd8")
    if start == -1:
        return None
    jpeg = body[start:]
    end = jpeg.rfind(b"\xff\xd9")
    if end == -1:
        return jpeg
    return jpeg[: end + 2]


def download_camera_still(host: str) -> bytes | None:
    settings = get_settings()
    if not host or not settings.anpr_camera_user:
        return None
    try:
        response = httpx.get(
            f"http://{host}/cgi-bin/snapshot.cgi",
            auth=httpx.DigestAuth(settings.anpr_camera_user, settings.anpr_camera_password),
            timeout=8,
        )
    except httpx.HTTPError:
        return None
    if response.status_code >= 300:
        return None
    return extract_jpeg(response.content)
