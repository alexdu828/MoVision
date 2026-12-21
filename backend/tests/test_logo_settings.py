"""系统 Logo 上传、设置持久化与公开读取接口测试。"""

import asyncio
import base64
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.datastructures import Headers

from app.database import Base
from app.models.models import AuditLog, SystemSetting
from app.routers.settings import core as settings_router

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


@pytest.fixture()
def db():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def _attach(conn, _):
        cur = conn.cursor()
        cur.execute("ATTACH DATABASE ':memory:' AS public")
        cur.close()

    Base.metadata.create_all(engine, tables=[AuditLog.__table__, SystemSetting.__table__])
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _upload(raw: bytes, mime: str = "image/png"):
    return asyncio.run(settings_router.upload_logo(
        file=UploadFile(
            filename="logo",
            file=BytesIO(raw),
            headers=Headers({"content-type": mime}),
        ),
        user=SimpleNamespace(sub="admin"),
        _r=None,
    ))


def test_upload_logo_validates_and_returns_data_url_without_persisting(db):
    res = _upload(PNG)
    assert res["logo_url"] == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert db.query(SystemSetting).filter_by(key="logo_url").first() is None

    with pytest.raises(HTTPException) as exc:
        _upload(b"not a png")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        _upload(PNG, "image/jpeg")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        _upload(b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>", "image/svg+xml")
    assert exc.value.status_code == 400

    with pytest.raises(HTTPException) as exc:
        _upload(PNG + b"\x00" * (200 * 1024), "image/png")
    assert exc.value.status_code == 400


def test_logo_roundtrip_via_settings_and_public_endpoints(db):
    user = SimpleNamespace(sub="admin")
    data_url = _upload(PNG)["logo_url"]
    asyncio.run(settings_router.update_settings({"logo_url": data_url}, db=db, user=user, _r=None))

    got = asyncio.run(settings_router.get_settings(db=db, user=user))
    public_url = got["logo_url"]
    assert public_url.startswith("/api/v1/settings/logo?v=")

    branding = asyncio.run(settings_router.get_branding(db=db))
    assert branding["logo_url"] == public_url

    resp = asyncio.run(settings_router.get_logo(db=db))
    assert isinstance(resp, Response)
    assert resp.body == PNG
    assert resp.media_type == "image/png"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'none'" in resp.headers["content-security-policy"]

    # 保存其他设置时前端回传公开地址，不得覆盖数据库中的 data URL
    asyncio.run(settings_router.update_settings(
        {"logo_url": public_url, "system_title": "巡检平台"}, db=db, user=user, _r=None,
    ))
    row = db.query(SystemSetting).filter_by(key="logo_url").first()
    assert row is not None and row.value.startswith("data:image/png;base64,")

    with pytest.raises(HTTPException) as exc:
        asyncio.run(settings_router.update_settings(
            {"logo_url": "javascript:alert(1)"}, db=db, user=user, _r=None,
        ))
    assert exc.value.status_code == 400

    asyncio.run(settings_router.update_settings({"logo_url": ""}, db=db, user=user, _r=None))
    assert asyncio.run(settings_router.get_branding(db=db))["logo_url"] == ""
    with pytest.raises(HTTPException) as exc:
        asyncio.run(settings_router.get_logo(db=db))
    assert exc.value.status_code == 404
