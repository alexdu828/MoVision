"""M7：Zabbix SSL 校验安全默认值与 CA bundle 解析单元测试。"""

from app.config import settings
from app.routers.settings.core import DEFAULT_SETTINGS
from app.zabbix.client import ZabbixClient


def test_db_defaults_secure():
    """DB 兜底默认必须安全合规：校验开启；不内置 Zabbix 出厂 Admin（最小权限）。"""
    assert DEFAULT_SETTINGS["zabbix_verify_ssl"] == "true"
    assert DEFAULT_SETTINGS["zabbix_username"] == ""


def test_env_default_verify_true():
    """env 默认值必须为开启（安全默认，防回退）。"""
    assert settings.ZABBIX_VERIFY_SSL is True


def test_client_verify_resolution(monkeypatch):
    """verify 终值：开启+无 bundle→True；开启+bundle→证书路径；关闭→False（不查 bundle）。"""
    monkeypatch.setattr(settings, "ZABBIX_CA_BUNDLE", "")
    assert ZabbixClient(verify=True).verify is True
    monkeypatch.setattr(settings, "ZABBIX_CA_BUNDLE", "/certs/ca.pem")
    assert ZabbixClient(verify=True).verify == "/certs/ca.pem"
    # 校验关闭 → bundle 不生效
    assert ZabbixClient(verify=False).verify is False
    # verify=None 回退 env（env 默认开启、无 bundle → True）
    monkeypatch.setattr(settings, "ZABBIX_CA_BUNDLE", "")
    assert ZabbixClient().verify is True