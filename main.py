"""
AstrBot 插件：成员黑名单
====================

禁止指定 QQ 号触发 AI。黑名单成员的普通消息正常放行（不拦截、不提示），
只有当其触发 AI 时（@机器人、@全体、唤醒词等）才拦截 LLM 请求，
并向对方发送一条自定义提示。

管理功能通过内嵌于 AstrBot 管理面板的 WebUI 页面提供：
管理面板 -> 插件页 -> 进入本插件详情 -> 打开 Page “黑名单管理”。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.message_components import Plain
from astrbot.api.provider import ProviderRequest
from astrbot.api.star import Context, Star, StarTools
from astrbot.api.web import error_response, json_response, request

# 插件唯一识别名（需与 metadata.yaml 中的 name 一致）
PLUGIN_NAME = "astrbot_plugin_member_blacklist"
# 黑名单数据文件名（位于 data/plugin_data/<插件名>/ 下）
DATA_FILENAME = "blacklist.json"


class MemberBlacklistPlugin(Star):
    """仅在黑名单成员触发 AI 时拦截，并提供 WebUI 管理页面。"""

    def __init__(self, context: Context, config: dict = None):
        super().__init__(context)

        # 插件配置。若插件目录存在 _conf_schema.json，框架会注入 AstrBotConfig（继承自 dict）
        self.config: dict = config if isinstance(config, dict) else {}

        # 插件数据目录：data/plugin_data/astrbot_plugin_member_blacklist/
        self._data_dir = StarTools.get_data_dir(PLUGIN_NAME)
        self._data_file = self._data_dir / DATA_FILENAME

        # 黑名单内存镜像：{ qq号(str): {"time": "加入时间", "remark": "备注"} }
        self._blacklist: dict[str, dict[str, str]] = {}
        # 保护黑名单内存与文件写入的锁
        self._lock = asyncio.Lock()

        self._load_blacklist()
        self._register_web_apis()

    # ------------------------------------------------------------------
    # 数据持久化
    # ------------------------------------------------------------------

    def _load_blacklist(self) -> None:
        """从磁盘加载黑名单到内存。"""
        try:
            if self._data_file.exists():
                raw = json.loads(self._data_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._blacklist = {
                        str(qq): {
                            "time": str(info.get("time", "")) if isinstance(info, dict) else "",
                            "remark": str(info.get("remark", "")) if isinstance(info, dict) else "",
                        }
                        for qq, info in raw.items()
                    }
                    return
            logger.info(f"[{PLUGIN_NAME}] 未找到黑名单数据，将创建新的空名单。")
        except Exception as e:
            logger.error(f"[{PLUGIN_NAME}] 加载黑名单失败: {e}")
        self._blacklist = {}

    def _save_blacklist(self) -> None:
        """将内存黑名单写入磁盘。文件很小且写入频率极低，采用同步写入。"""
        try:
            self._data_file.write_text(
                json.dumps(self._blacklist, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as e:
            logger.error(f"[{PLUGIN_NAME}] 保存黑名单失败: {e}")

    # ------------------------------------------------------------------
    # 核心拦截逻辑
    # ------------------------------------------------------------------

    @filter.on_llm_request(priority=1000)
    async def on_llm_request(self, event: AstrMessageEvent, req: ProviderRequest):
        """仅在黑名单成员触发 AI 时拦截 LLM 请求。

        priority=1000 确保先于其它 on_llm_request 处理器执行（AstrBot 中
        priority 数值越大越先执行）。黑名单成员的普通消息会放行（不进入
        此回调），只有真正要调用 LLM 的消息才会走到这里。命中黑名单时：
        停止 LLM 请求，并根据配置向对方发送一条自定义提示。
        """
        if not self.config.get("enabled", True):
            return
        sender_id = str(event.get_sender_id() or "")
        if not sender_id or sender_id not in self._blacklist:
            return

        # 命中黑名单：先发送提示（若开启），再停止 LLM 请求。
        # on_llm_request 阶段无法 yield 消息，因此用 send_message 主动发送。
        if self.config.get("reply_on_block", True):
            message = str(self.config.get("block_message", "") or "").strip()
            if message:
                try:
                    await self.context.send_message(
                        event.unified_msg_origin,
                        MessageChain([Plain(message)]),
                    )
                except Exception as e:  # noqa: BLE001
                    logger.error(f"[{PLUGIN_NAME}] 发送拦截提示失败: {e}")
        event.stop_event()

    # ------------------------------------------------------------------
    # WebUI 后端 API（Plugin Pages）
    # ------------------------------------------------------------------

    def _register_web_apis(self) -> None:
        """注册供 Plugin Pages 前端调用的后端 API。"""
        register = self.context.register_web_api
        register(f"/{PLUGIN_NAME}/overview", self.api_get_overview, ["GET"], "获取黑名单与设置")
        register(f"/{PLUGIN_NAME}/add", self.api_add, ["POST"], "添加黑名单成员")
        register(f"/{PLUGIN_NAME}/remove", self.api_remove, ["POST"], "移除黑名单成员")
        register(f"/{PLUGIN_NAME}/clear", self.api_clear, ["POST"], "清空黑名单")
        register(f"/{PLUGIN_NAME}/save_config", self.api_save_config, ["POST"], "保存设置")

    async def api_get_overview(self) -> Any:
        """返回黑名单列表与当前设置，供页面初始化渲染。"""
        items = [
            {"qq": qq, "time": info.get("time", ""), "remark": info.get("remark", "")}
            for qq, info in self._blacklist.items()
        ]
        # 新加入的排在前面
        items.sort(key=lambda x: x["time"], reverse=True)
        return json_response(
            {
                "enabled": bool(self.config.get("enabled", True)),
                "reply_on_block": bool(self.config.get("reply_on_block", True)),
                "block_message": str(self.config.get("block_message", "") or ""),
                "items": items,
                "total": len(items),
            }
        )

    async def api_add(self) -> Any:
        """添加（或更新备注）一个黑名单成员。"""
        payload = await request.json(default={})
        if not isinstance(payload, dict):
            payload = {}
        qq = str(payload.get("qq", "") or "").strip()
        if not qq:
            return error_response("QQ 号不能为空")
        if not qq.isdigit():
            return error_response("QQ 号必须是纯数字")
        remark = str(payload.get("remark", "") or "").strip()

        async with self._lock:
            existed = qq in self._blacklist
            self._blacklist[qq] = {
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "remark": remark,
            }
            await asyncio.to_thread(self._save_blacklist)

        return json_response({"saved": True, "existed": existed, "qq": qq})

    async def api_remove(self) -> Any:
        """从黑名单中移除一个成员。"""
        payload = await request.json(default={})
        if not isinstance(payload, dict):
            payload = {}
        qq = str(payload.get("qq", "") or "").strip()
        if not qq:
            return error_response("QQ 号不能为空")

        async with self._lock:
            removed = qq in self._blacklist
            self._blacklist.pop(qq, None)
            await asyncio.to_thread(self._save_blacklist)

        return json_response({"removed": removed, "qq": qq})

    async def api_clear(self) -> Any:
        """清空整个黑名单。"""
        async with self._lock:
            count = len(self._blacklist)
            self._blacklist.clear()
            await asyncio.to_thread(self._save_blacklist)
        return json_response({"cleared": True, "count": count})

    async def api_save_config(self) -> Any:
        """保存页面上的功能设置。"""
        payload = await request.json(default={})
        if not isinstance(payload, dict):
            payload = {}
        if "enabled" in payload:
            self.config["enabled"] = bool(payload["enabled"])
        if "reply_on_block" in payload:
            self.config["reply_on_block"] = bool(payload["reply_on_block"])
        if "block_message" in payload:
            self.config["block_message"] = str(payload["block_message"] or "").strip()

        save = getattr(self.config, "save_config", None)
        if callable(save):
            try:
                save()
            except Exception as e:
                logger.error(f"[{PLUGIN_NAME}] 保存配置失败: {e}")
                return error_response(f"保存配置失败: {e}")

        return json_response({"saved": True})

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    async def terminate(self):
        """插件卸载 / 停用时确保黑名单数据落盘。"""
        try:
            self._save_blacklist()
        except Exception:
            pass
