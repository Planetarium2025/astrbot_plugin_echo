# -*- coding: utf-8 -*-
"""
astrbot_plugin_echo 复读机。

- duplicate 模式：时间窗内达到指定人数发了相同的话，原样复读；
- keyword 模式：命中关键词时复读；
- 复读通过 context.send_message 直发，不经过文风与分段处理。

无依赖，可独立运行。
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Callable, Dict, List, Optional

from astrbot.api import logger
from astrbot.api.event import filter, AstrMessageEvent, MessageChain
from astrbot.api.star import Context, Star

PLUGIN_NAME = "astrbot_plugin_echo"

ECHO_DEFAULTS = {
    "echo_enabled": False,               # 总开关
    "echo_mode": "duplicate",            # keyword | duplicate | both
    "echo_keywords": [],                 # keyword 模式触发的关键词（子串匹配）
    "echo_duplicate_threshold": 3,       # duplicate 模式：相同消息达到几个不同人触发
    "echo_window_seconds": 20,           # duplicate 模式的统计时间窗（秒）
    "echo_repeat_count": 1,              # 复读次数（一次触发连续发几条）
    "echo_cooldown_seconds": 60,         # 同一会话两次复读的最小间隔（秒）
    "echo_send_delay_seconds": 0.6,      # 多条复读之间的发送间隔（秒）
    "echo_ignore_command_messages": True,  # 忽略以 / 开头的指令消息
    "echo_only_group": True,             # 仅群聊触发（私聊不触发）
    "echo_block_llm": False,             # 触发复读后是否阻止后续 LLM 处理
}

def _norm_qq(value: Any) -> str:
    """把任意形态的 QQ 号归一化为纯数字字符串。"""
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0"):
        text = text[:-2]
    return text

def _uid_of(event: AstrMessageEvent) -> str:
    """提取发送者 id，官方接口优先；拿不到时返回空字符串，不做猜测。"""
    # 1) 官方接口
    try:
        getter = getattr(event, "get_sender_id", None)
        if callable(getter):
            uid = getter()
            if uid not in (None, ""):
                return _norm_qq(uid)
    except Exception:
        pass

    # 2) 官方消息对象 sender
    try:
        sender = getattr(getattr(event, "message_obj", None), "sender", None)
        if sender is not None:
            if isinstance(sender, dict):
                for key in ("user_id", "qq", "userId", "uid"):
                    text = _norm_qq(sender.get(key, ""))
                    if text:
                        return text
            else:
                for attr in ("user_id", "qq", "userId", "uid"):
                    try:
                        text = _norm_qq(getattr(sender, attr, ""))
                        if text:
                            return text
                    except Exception:
                        continue
    except Exception:
        pass

    return ""

def _self_id_of(event: AstrMessageEvent) -> str:
    """提取机器人自身 id（官方接口优先）。"""
    try:
        getter = getattr(event, "get_self_id", None)
        if callable(getter):
            value = getter()
            if value not in (None, ""):
                return _norm_qq(value)
    except Exception:
        pass
    try:
        return _norm_qq(getattr(getattr(event, "message_obj", None), "self_id", ""))
    except Exception:
        return ""

def _group_id_of(event: AstrMessageEvent) -> str:
    """提取群号（私聊为空）——仅用于日志/区分场景，绝不作为发送者身份。"""
    try:
        getter = getattr(event, "get_group_id", None)
        if callable(getter):
            value = getter()
            if value not in (None, ""):
                return _norm_qq(value)
    except Exception:
        pass
    try:
        return _norm_qq(getattr(getattr(event, "message_obj", None), "group_id", ""))
    except Exception:
        return ""


class EchoPlugin(Star):
    """复读机插件。"""

    def __init__(self, context: Context, config: Any = None) -> None:
        super().__init__(context)
        self.config = config
        # 复读机运行时状态
        self._echo_buf: Dict[str, List[tuple]] = {}      # umo -> [(uid, text, ts)]
        self._echo_last_ts: Dict[str, float] = {}        # umo -> 上次复读时间
        self._echo_last_text: Dict[str, str] = {}        # umo -> 上次复读内容
        global _ACTIVE_PLUGIN
        _ACTIVE_PLUGIN = self
        logger.info(f"[{PLUGIN_NAME}] 复读机插件已加载。")

    # ---------------- 配置读取（兼容不同注入方式） ----------------
    def _conf(self, key: str, default: Any) -> Any:
        cfg = self.config
        if cfg is None:
            return default
        for getter in (lambda: cfg.get(key), lambda: cfg[key], lambda: getattr(cfg, key)):
            try:
                value = getter()
                if value is not None:
                    return value
            except Exception:  # noqa: BLE001
                continue
        return default

    def _echo_conf(self, key: str):
        return self._conf(key, ECHO_DEFAULTS[key])

    def _echo_should_trigger(self, event: AstrMessageEvent) -> bool:
        """判断当前消息是否应该触发复读。"""
        text = str(getattr(event, "message_str", "") or "").strip()
        if not text:
            return False
        umo = getattr(event, "unified_msg_origin", "") or ""
        uid = _uid_of(event)
        # 无法识别发送者的消息不参与复读（避免把自己的复读当成别人发言而自循环）
        if not uid:
            return False
        # 机器人自己的消息不参与（防止自循环）
        self_id = _self_id_of(event)
        if self_id and self_id == uid:
            return False
        # 仅群聊
        if self._echo_conf("echo_only_group") and not _group_id_of(event):
            return False
        # 指令消息忽略
        if self._echo_conf("echo_ignore_command_messages") and text.startswith("/"):
            return False
        mode = str(self._echo_conf("echo_mode")).lower()
        keywords = list(self._echo_conf("echo_keywords") or [])
        now = time.time()

        # 冷却判定
        cooldown = max(0, float(self._echo_conf("echo_cooldown_seconds")))
        if umo in self._echo_last_ts and (now - self._echo_last_ts[umo]) < cooldown:
            return False

        # keyword 模式：子串匹配
        if mode in ("keyword", "both") and keywords:
            if any(kw and kw in text for kw in keywords):
                return True

        # duplicate 模式：时间窗内 >= threshold 个不同人发送了相同消息
        if mode in ("duplicate", "both"):
            threshold = max(2, int(self._echo_conf("echo_duplicate_threshold")))
            window = max(1.0, float(self._echo_conf("echo_window_seconds")))
            buf = self._echo_buf.setdefault(umo, [])
            buf.append((uid, text, now))
            # 清理过期与超长
            buf[:] = [
                (u, t, ts)
                for (u, t, ts) in buf
                if now - ts <= window and t == text
            ]
            if len(buf) > 300:
                del buf[: len(buf) - 300]
            distinct = {u for (u, _t, _ts) in buf if u != uid}
            distinct.add(uid)
            if len(distinct) >= threshold:
                return True
        return False

    async def _echo_reply(self, event: AstrMessageEvent) -> None:
        text = str(getattr(event, "message_str", "") or "").strip()
        umo = getattr(event, "unified_msg_origin", "") or ""
        count = max(1, int(self._echo_conf("echo_repeat_count")))
        delay = max(0.0, float(self._echo_conf("echo_send_delay_seconds")))
        self._echo_last_ts[umo] = time.time()
        self._echo_last_text[umo] = text
        for i in range(count):
            try:
                chain = MessageChain().message(text)
                await self.context.send_message(umo, chain)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"[{PLUGIN_NAME}] 复读发送失败：{exc}")
                return
            if i < count - 1 and delay > 0:
                await asyncio.sleep(delay)

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def _echo_listener(self, event: AstrMessageEvent):
        """复读机事件监听：检测到特定消息后按配置复读。"""
        if not self._echo_conf("echo_enabled"):
            return
        try:
            if self._echo_should_trigger(event):
                await self._echo_reply(event)
                if self._echo_conf("echo_block_llm"):
                    event.stop_event()
        except Exception as exc:  # noqa: BLE001
            logger.error(f"[{PLUGIN_NAME}] 复读机异常：{exc}")

    async def terminate(self):
        global _ACTIVE_PLUGIN
        if _ACTIVE_PLUGIN is self:
            _ACTIVE_PLUGIN = None
        logger.info(f"[{PLUGIN_NAME}] 复读机插件已卸载。")


# ---------------------------------------------------------------------------
# 模块级访问点
# ---------------------------------------------------------------------------
_ACTIVE_PLUGIN: Optional["EchoPlugin"] = None


def get_echo_plugin() -> Optional["EchoPlugin"]:
    return _ACTIVE_PLUGIN

