"""
AstrBot 插件：成员黑名单
====================

禁止指定 QQ 号触发 AI。黑名单成员的所有消息都会被拦截（不会触发 AI，
也不会被其它插件的 Handler 处理），并可在拦截后向对方发送一条自定义提示。

管理功能通过内嵌于 AstrBot 管理面板的 WebUI 页面提供：
管理面板 -> 插件页 -> 进入本插件详情 -> 打开 Page “黑名单管理”。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.api.web import error_response, json_response, request

# 插件唯一识别名（需与 metadata.yaml 中的 name 一致）
PLUGIN_NAME = "astrbot_plugin_member_blacklist"
# 黑名单数据文件名（位于 data/plugin_data/<插件名>/ 下）
DATA_FILENAME = "blacklist.json"


class MemberBlacklistPlugin(Star):
    """禁止指定 QQ 号触发 AI，并提供 WebUI 管理页面。"""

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

    @filter.event_message_type(filter.EventMessageType.ALL, priority=1000)
    async def on_all_message(self, event: AstrMessageEvent):
        """拦截黑名单用户的所有消息。

        priority=1000 确保本监听器先于其它插件执行（默认优先级为 0，
        AstrBot 中 priority 数值越大越先执行）。命中黑名单时：
        停止事件传播（阻止 AI 请求及其它插件的后续处理），
        并根据配置向对方回复一条自定义提示。
        """
        if not self.config.get("enabled", True):
            return
        sender_id = str(event.get_sender_id() or "")
        if not sender_id or sender_id not in self._blacklist:
            return

        # 命中黑名单：先回复提示（若开启），再停止事件传播
        if self.config.get("reply_on_block", True):
            message = str(self.config.get("block_message", "") or "").strip()
            if message:
                yield event.plain_result(message)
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
